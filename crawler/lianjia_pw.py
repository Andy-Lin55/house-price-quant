#!/usr/bin/env python3
"""Compatibility entry point for the durable local browser collector.

Use `housequant crawl --city bj --max-pages 10`; login and verification are
completed manually in the same dedicated browser window. Saved page data and
progress share one transaction. No captcha solver or proxy rotation is used.
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'crawler'))
from lianjia_snapshot import CaptchaBlockedError
from housequant.parse import parse_page
from housequant.store import Store
from housequant.query import Research
from housequant.browser import run_browser

DELAY_PAGE_MIN=30.0
DELAY_PAGE_MAX=60.0

def is_captcha_url(url):
    p=urlsplit(url);return p.hostname=='hip.lianjia.com' or '/captcha' in p.path

async def fetch_page_html(page,url):
    await page.goto(url,wait_until='domcontentloaded',timeout=60000)
    if is_captcha_url(page.url):raise CaptchaBlockedError('captcha requires user action')
    html=await page.content();city='sh' if urlsplit(url).hostname=='sh.lianjia.com' else 'bj'
    parsed=parse_page(html,page.url,'listing',city)
    if parsed.state=='ACTION_REQUIRED':raise CaptchaBlockedError('captcha requires user action')
    if parsed.state not in {'LIST','EMPTY'}:raise RuntimeError(parsed.state)
    return html

async def crawl_city_pw(city,start_page,max_pages,out_dir,resume=False,headless=False,delay_range=(30,60),captcha_solver=None,run_id=None):
    if captcha_solver is not None:raise ValueError('verification must be completed by the user')
    out_dir=Path(out_dir).resolve();root=ROOT
    if resume and not run_id:raise ValueError('resume requires explicit run_id')
    store=Store(root/'db'/'house.db');scope={'url':f'https://{city}.lianjia.com/ershoufang/','sort':'site_default'};end=start_page+max_pages-1
    if run_id:store.validate_resume(run_id,dataset='listing',city=city,scope=scope,start_page=start_page,end_page=end);rid=run_id
    else:rid=store.create_run(dataset='listing',city=city,scope=scope,start_page=start_page,end_page=end)
    state=await run_browser(store,rid,root/'.profiles'/'lianjia',headless=headless,delay=sum(delay_range)/2)
    exported=Research(store.path,out_dir/city).export(dataset='listing',run_id=rid,latest=False)
    return Path(exported['path']),state,exported['row_count']

def main(argv=None):
    p=argparse.ArgumentParser(description='本地持久会话采集；恢复时使用明确的 run-id')
    p.add_argument('--city',required=True,choices=['bj','sh']);p.add_argument('--start-page',type=int,default=1);p.add_argument('--max-pages',type=int,default=10)
    p.add_argument('--headed',action='store_true');p.add_argument('--headless',action='store_true');p.add_argument('--run-id');p.add_argument('--resume',action='store_true');p.add_argument('--no-resume',action='store_true');p.add_argument('--out-dir',type=Path,default=ROOT/'data'/'raw')
    p.add_argument('--delay-min',type=float,default=30);p.add_argument('--delay-max',type=float,default=60)
    a=p.parse_args(argv)
    if a.resume and not a.run_id:p.error('resume requires --run-id; old JSON progress has no data guarantees')
    args=['--exports',str(a.out_dir.resolve()/a.city),'crawl','--city',a.city,'--start-page',str(a.start_page),'--max-pages',str(a.max_pages),'--delay',str((a.delay_min+a.delay_max)/2)]
    if a.headless:args.append('--headless')
    if a.run_id:args+=['--run-id',a.run_id]
    from housequant.cli import main as local_main
    return local_main(args)
if __name__=='__main__':sys.exit(main())
