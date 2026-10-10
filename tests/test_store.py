import csv
import importlib
import importlib.util
import sqlite3
import pytest

@pytest.fixture
def store(tmp_path):
    assert importlib.util.find_spec('housequant.store'), 'Missing transactional v2 ingestion store'
    return importlib.import_module('housequant.store').Store(tmp_path/'house.db')

def row(id='001',price=500):
    return dict(source_listing_id=id,source_url='https://bj.lianjia.com/ershoufang/001.html',community='小区A',community_id='c1',area=100,bedrooms=2,price_low=price,price_high=price,price_type='asking_total_wan',raw={'title':'公开房源'})

def run(s,**kw):
    return s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/','sort':'default'},start_page=1,end_page=2,**kw)

def test_page_failure_rolls_back_rows_and_progress(store):
    rid=run(store)
    with sqlite3.connect(store.path) as c:
        c.execute("CREATE TRIGGER abort_page BEFORE INSERT ON ingestion_page BEGIN SELECT RAISE(ABORT,'simulate interruption'); END")
    with pytest.raises(sqlite3.IntegrityError): store.commit_page(rid,1,[row()],source_url='https://bj.lianjia.com/ershoufang/')
    with sqlite3.connect(store.path) as c:
        assert c.execute('select count(*) from observation').fetchone()[0]==0
    assert store.done_pages(rid)==[]

def test_restart_resumes_only_committed_pages(store):
    rid=run(store);store.commit_page(rid,1,[row()],source_url='https://bj.lianjia.com/ershoufang/')
    restarted=type(store)(store.path)
    assert restarted.done_pages(rid)==[1]
    assert restarted.rows(rid)[0]['source_listing_id']=='001'
    assert restarted.finish(rid)=='PARTIAL'

def test_same_page_retry_does_not_replace_prices(store):
    rid=run(store);store.commit_page(rid,1,[row()],source_url='https://bj.lianjia.com/ershoufang/')
    store.commit_page(rid,1,[row(price=900)],source_url='https://bj.lianjia.com/ershoufang/')
    assert len(store.rows(rid))==1
    assert store.rows(rid)[0]['price_low']==500

def test_same_day_batches_preserve_history(store):
    a,b=run(store),run(store)
    for rid,price in [(a,500),(b,490)]:store.commit_page(rid,1,[row(price=price)],source_url='https://bj.lianjia.com/ershoufang/')
    with sqlite3.connect(store.path) as c: assert c.execute('select count(*) from observation').fetchone()[0]==2

def test_wrong_scope_resume_rejected(store):
    rid=run(store)
    with pytest.raises(ValueError,match='scope'):store.validate_resume(rid,dataset='listing',city='sh',scope={'url':'https://sh.lianjia.com/ershoufang/','sort':'default'},start_page=1,end_page=2)

def test_empty_page_requires_evidence(store):
    rid=run(store)
    with pytest.raises(ValueError):store.commit_page(rid,1,[],source_url='https://bj.lianjia.com/ershoufang/')
    assert store.done_pages(rid)==[]

def test_unknown_status_cannot_become_success(store):
    rid=run(store);store.set_state(rid,'ACTION_REQUIRED','captcha')
    assert store.finish(rid)=='ACTION_REQUIRED'

def test_complete_requires_contiguous_target_pages(store):
    rid=run(store)
    for p in (1,2):store.commit_page(rid,p,[row(str(p))],source_url='https://bj.lianjia.com/ershoufang/')
    assert store.finish(rid)=='COMPLETED'

def test_invalid_id_rejects_whole_page(store):
    rid=run(store)
    with pytest.raises(ValueError):store.commit_page(rid,1,[row(),row('')],source_url='https://bj.lianjia.com/ershoufang/')
    assert store.done_pages(rid)==[]

def test_legacy_import_idempotent_and_unknown_coverage(store,tmp_path):
    path=tmp_path/'2026-10-10_pg1-1.csv'
    with path.open('w') as f:
        w=csv.DictWriter(f,fieldnames=['hhid','city','total_price','unit_price','area','link']);w.writeheader();w.writerow(dict(hhid='001',city='bj',total_price=500,unit_price=50000,area=100,link='https://bj.lianjia.com/ershoufang/001.html'))
    a=store.import_csv(path,dataset='listing',city='bj',snapshot_date='2026-10-10')
    b=store.import_csv(path,dataset='listing',city='bj',snapshot_date='2026-10-10')
    assert a==b
    assert store.get_run(a)['status']=='PARTIAL'
    assert store.rows(a)[0]['snapshot_at'].startswith('2026-10-10')

def test_wrong_csv_dataset_rejected(store,tmp_path):
    p=tmp_path/'rent.csv';p.write_text('bizcircle,rent_median\nA,3000\n')
    with pytest.raises(ValueError,match='schema'):store.import_csv(p,dataset='listing',city='bj',snapshot_date='2026-10-10')

def test_transactional_store_is_available():
    assert importlib.util.find_spec('housequant.store'), 'Missing transactional v2 ingestion store'
