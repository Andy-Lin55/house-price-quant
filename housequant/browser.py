"""One dedicated browser profile, with human verification and durable page writes."""
from __future__ import annotations
import asyncio
import fcntl
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit,urljoin
from .parse import parse_page
from .store import public_url

class ProfileLock:
    def __init__(self,path):self.path=Path(path);self.fd=None
    def __enter__(self):
        self.path.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.fd=(self.path/'.collector.lock').open('a')
        try:fcntl.flock(self.fd.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:self.fd.close();raise RuntimeError('browser profile already in use')
        return self
    def __exit__(self,*args):
        fcntl.flock(self.fd.fileno(),fcntl.LOCK_UN);self.fd.close()

def scope_identity(url,dataset):
    public_url(url)
    p=urlsplit(url)
    prefix='/ershoufang/' if dataset=='listing' else '/zufang/'
    if not p.path.startswith(prefix) or p.query or p.fragment:raise ValueError('invalid public scope path')
    path=re.sub(r'pg\d+','',p.path)
    path=re.sub(r'/+','/',path).rstrip('/')
    return p.hostname,path

def target_url(scope_url,dataset,page_number):
    public_url(scope_url)
    p=urlsplit(scope_url)
    prefix='/ershoufang/' if dataset=='listing' else '/zufang/'
    if not p.path.startswith(prefix) or p.query or p.fragment:raise ValueError('scope URL must be public listing/rent path without query or fragment')
    path=re.sub(r'/pg\d+/?','/',p.path)
    if not path.endswith('/'):path+='/'
    return f'https://{p.hostname}{path}pg{page_number}/'

def save_evidence(store,rid,page_number,public_html):
    digest=hashlib.sha256(public_html.encode()).hexdigest()
    folder=store.path.parent.parent/'data'/'evidence'/rid;folder.mkdir(parents=True,exist_ok=True)
    path=folder/f'{page_number}_{digest}.html'
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8') as f:f.write(public_html);f.flush();os.fsync(f.fileno())
    tmp.replace(path)
    return digest,path

async def collect_pages(store,rid,page,*,delay=45,on_action=None):
    r=store.get_run(rid);dataset=r['dataset'];city=r['city']
    import json
    scope=json.loads(r['scope_json']);scope_url=scope['url']
    if urlsplit(scope_url).hostname!=f'{city}.lianjia.com':raise ValueError('scope city mismatch')
    if delay<0:raise ValueError('negative delay')
    if r['status'] in {'COMPLETED','CAPPED'}:return r['status']
    done=set(store.done_pages(rid));total=r['observed_total_pages'];next_url=None
    identity=scope_identity(scope_url,dataset)
    store.set_state(rid,'RUNNING')
    for p in range(r['start_page'],r['end_page']+1):
        if total is not None and p>total:break
        if p in done:continue
        if done or p>r['start_page']:await asyncio.sleep(delay)
        url=next_url or target_url(scope_url,dataset,p)
        if scope_identity(url,dataset)!=identity:
            store.set_state(rid,'PARSER_CHANGED','NEXT_LINK_SCOPE_MISMATCH');return 'PARSER_CHANGED'
        try:
            await page.goto(url,wait_until='domcontentloaded',timeout=60000)
            parsed=parse_page(await page.content(),page.url,dataset,city)
            attempts=0
            while parsed.state in {'ACTION_REQUIRED','LOGIN_REQUIRED'}:
                store.set_state(rid,parsed.state,parsed.error)
                if on_action is None or attempts>=3 or not await on_action(parsed.state,page,rid):return parsed.state
                attempts+=1
                # The handler keeps this exact window open; it never recreates the context.
                parsed=parse_page(await page.content(),page.url,dataset,city)
                if parsed.state not in {'ACTION_REQUIRED','LOGIN_REQUIRED'} and public_url(page.url)!=public_url(url):
                    await page.goto(url,wait_until='domcontentloaded',timeout=60000)
                    parsed=parse_page(await page.content(),page.url,dataset,city)
            if parsed.state not in {'LIST','EMPTY'}:
                store.set_state(rid,'PARSER_CHANGED',parsed.error);return 'PARSER_CHANGED'
            if scope_identity(page.url,dataset)!=identity:
                store.set_state(rid,'PARSER_CHANGED','FINAL_SCOPE_MISMATCH');return 'PARSER_CHANGED'
            if (parsed.current_page is not None and parsed.current_page!=p) or (parsed.current_page is None and public_url(page.url)!=public_url(url)):
                store.set_state(rid,'PARSER_CHANGED','WRONG_CURRENT_PAGE');return 'PARSER_CHANGED'
            total=p if parsed.state=='EMPTY' else parsed.total_pages
            digest,path=save_evidence(store,rid,p,parsed.public_evidence)
            store.commit_page(rid,p,parsed.records,source_url=page.url,evidence_hash=digest,evidence_path=path,empty_evidence=parsed.state=='EMPTY',observed_total_pages=total)
            store.set_state(rid,'RUNNING');done.add(p);next_url=parsed.next_url
            if parsed.state=='EMPTY' or (total is not None and p>=total):
                total=p;break
        except asyncio.CancelledError:
            store.set_state(rid,'CANCELLED','INTERRUPTED');raise
        except Exception as exc:
            store.set_state(rid,'FAILED',type(exc).__name__);raise
    if total is None:
        store.set_state(rid,'PARTIAL','UNKNOWN_PAGINATION');return 'PARTIAL'
    return store.finish(rid,capped=total>r['end_page'] or total>=100,total_pages=total)

async def run_browser(store,rid,profile,*,headless=False,delay=45,interactive=True):
    from playwright.async_api import async_playwright
    async def human(state,page,run_id):
        print(f'{state}: 请在当前窗口处理登录/验证，完成后在此输入 continue；输入 stop 保存进度退出。',flush=True)
        return (await asyncio.to_thread(input)).strip().lower()=='continue'
    with ProfileLock(profile):
        async with async_playwright() as pw:
            context=await pw.chromium.launch_persistent_context(str(Path(profile).resolve()),headless=headless,locale='zh-CN')
            try:
                page=context.pages[0] if context.pages else await context.new_page()
                return await collect_pages(store,rid,page,delay=delay,on_action=human if interactive and not headless else None)
            finally:await context.close()
