import asyncio
import importlib.util
import pytest
from housequant.store import Store
from test_parse import LISTING

def test_session_runner_exists():
    assert importlib.util.find_spec('housequant.browser'), 'Missing persistent session runner'

class Page:
    def __init__(self,documents):self.documents=list(documents);self.url='https://bj.lianjia.com/ershoufang/';self.i=-1
    async def goto(self,url,**kwargs):self.i+=1;self.url=url;return None
    async def content(self):return self.documents[self.i]
    async def wait_for_timeout(self,ms):pass

def test_manual_intervention_continues_same_page_and_keeps_commits(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},end_page=2)
    doc2=LISTING.replace('"curPage":1','"curPage":2').replace('001','002')
    page=Page([LISTING,'<div>人机验证 Click to verify</div>',doc2])
    async def action(state,p,run_id):
        assert s.done_pages(rid)==[1]
        p.i+=1
        return True
    result=asyncio.run(collect_pages(s,rid,page,delay=0,on_action=action))
    assert result=='COMPLETED' and s.done_pages(rid)==[1,2]
    assert len(s.rows(rid))==2

def test_action_required_without_handler_preserves_progress(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},end_page=2)
    page=Page([LISTING,'<div>人机验证 Click to verify</div>'])
    assert asyncio.run(collect_pages(s,rid,page,delay=0))=='ACTION_REQUIRED'
    assert s.done_pages(rid)==[1]

def test_wrong_current_page_not_committed(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},start_page=2,end_page=2)
    assert asyncio.run(collect_pages(s,rid,Page([LISTING]),delay=0))=='PARSER_CHANGED'
    assert s.done_pages(rid)==[]

def test_no_pagination_cannot_claim_complete(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'})
    assert asyncio.run(collect_pages(s,rid,Page([LISTING.split('<div class="page-box"')[0]]),delay=0))=='PARTIAL'
    assert s.done_pages(rid)==[1]

def test_profile_lock_second_process_cannot_enter(tmp_path):
    from housequant.browser import ProfileLock
    with ProfileLock(tmp_path/'profile'):
        with pytest.raises(RuntimeError,match='already'): 
            with ProfileLock(tmp_path/'profile'):pass
    with ProfileLock(tmp_path/'profile'):pass

def test_terminal_page_does_not_invent_unvisited_pages(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},end_page=3)
    page=Page([LISTING,LISTING.replace('"curPage":1','"curPage":2')])
    assert asyncio.run(collect_pages(s,rid,page,delay=0))=='COMPLETED'
    assert s.done_pages(rid)==[1,2]

@pytest.mark.parametrize('redirect',[
    'https://sh.lianjia.com/ershoufang/chaoyang/pg1/',
    'https://bj.lianjia.com/ershoufang/haidian/pg1/',
    'https://bj.lianjia.com/zufang/chaoyang/pg1/',
])
def test_redirect_cannot_change_scope_even_if_current_page_matches(tmp_path,redirect):
    from housequant.browser import collect_pages
    class Redirect(Page):
        async def goto(self,url,**kwargs):await super().goto(url,**kwargs);self.url=redirect
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/chaoyang/'})
    assert asyncio.run(collect_pages(s,rid,Redirect([LISTING]),delay=0))=='PARSER_CHANGED'
    assert s.done_pages(rid)==[]

def test_resume_after_terminal_commit_before_finish(tmp_path):
    from housequant.browser import collect_pages
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},end_page=3)
    real_finish=s.finish
    def crash(*args,**kwargs):raise RuntimeError('simulated process exit')
    s.finish=crash
    with pytest.raises(RuntimeError,match='exit'):
        asyncio.run(collect_pages(s,rid,Page([LISTING,LISTING.replace('"curPage":1','"curPage":2')]),delay=0))
    s.finish=real_finish
    class NoNavigation:
        async def goto(self,*args,**kwargs):raise AssertionError('terminal saved page must not refetch or go to page 3')
    assert asyncio.run(collect_pages(s,rid,NoNavigation(),delay=0))=='COMPLETED'
    assert s.done_pages(rid)==[1,2]

def test_cookie_import_accepts_lianjia_only_and_never_returns_other_domains(tmp_path):
    from housequant.browser import load_cookies
    import json
    p=tmp_path/'cookies.json'
    p.write_text(json.dumps({'cookies':[{'name':'test','value':'local-test','domain':'.lianjia.com','path':'/','secure':True,'httpOnly':True}]}))
    assert load_cookies(p)[0]['domain']=='.lianjia.com'
    p.write_text(json.dumps([{'name':'test','value':'local-test','domain':'.other.example','path':'/'}]))
    with pytest.raises(ValueError,match='Lianjia|链家'):load_cookies(p)

def test_invalid_cookie_input_fails_before_browser_launch(tmp_path):
    from housequant.browser import load_cookies
    p=tmp_path/'bad.json';p.write_text('{broken')
    with pytest.raises(ValueError,match='JSON'):load_cookies(p)
