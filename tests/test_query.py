import csv
import importlib.util
import sqlite3
import pytest
from housequant.store import Store
from test_store import row

def test_read_only_research_available():
    assert importlib.util.find_spec('housequant.query'), 'Missing read-only research and export layer'

@pytest.fixture
def data(tmp_path):
    s=Store(tmp_path/'house.db');ids=[]
    for price,t in [(500,'2026-10-10T09:00:00+08:00'),(490,'2026-10-10T10:00:00+08:00')]:
        rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'},snapshot_at=t)
        s.commit_page(rid,1,[row('001',price),row('002',600)],source_url=None);s.finish(rid);ids.append(rid)
    from housequant.query import Research
    return s,Research(s.path,tmp_path/'exports'),ids

def test_query_latest_retains_history(data):
    s,q,ids=data
    result=q.query(city='北京')
    assert result['total']==2
    assert result['rows'][0]['price_low']==490
    assert len(q.history('001','bj')['rows'])==2

def test_cursor_snapshot_does_not_leak_new_rows(data):
    s,q,ids=data
    first=q.query(city='bj',limit=1)
    rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'})
    s.commit_page(rid,1,[row('003')],source_url=None)
    second=q.query(city='bj',limit=1,cursor=first['next_cursor'])
    assert [r['source_listing_id'] for r in first['rows']+second['rows']]==['001','002']
    assert second['next_cursor'] is None

def test_cursor_cannot_change_filters(data):
    s,q,ids=data;c=q.query(city='bj',limit=1)['next_cursor']
    with pytest.raises(ValueError):q.query(city='sh',cursor=c)

def test_export_count_and_formula_safety(data):
    s,q,ids=data
    rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'})
    x=row('003');x['community']='=HYPERLINK("evil")';s.commit_page(rid,1,[x],source_url=None)
    out=q.export(dataset='listing',city='bj',format='csv')
    with open(out['path'],encoding='utf-8-sig') as f:rs=list(csv.DictReader(f))
    assert out['row_count']==3 and len(rs)==3
    assert rs[-1]['community'].startswith("'=")
    assert rs[0]['source_listing_id']=="'001"
    assert out['quality_path']

def test_query_connection_denies_write(data):
    s,q,ids=data
    with q.connect() as c:
        with pytest.raises(sqlite3.OperationalError):c.execute('delete from observation')

def test_partial_snapshot_disappearance_not_labeled(data):
    s,q,ids=data;s.set_state(ids[-1],'PARTIAL')
    assert q.changes(ids[0],ids[-1])['status']=='NOT_COMPARABLE'

def test_complete_scope_not_observed_not_sold(data):
    s,q,ids=data
    rid=s.create_run(dataset='listing',city='bj',scope={'url':'https://bj.lianjia.com/ershoufang/'})
    s.commit_page(rid,1,[row('001')],source_url=None);s.finish(rid)
    result=q.changes(ids[0],rid)
    assert result['not_observed']==['002'] and 'sold' not in result

def test_single_rent_pair_insufficient(data):
    s,q,ids=data
    rid=s.create_run(dataset='rent',city='bj',scope={'url':'https://bj.lianjia.com/zufang/'})
    x=row('R1',3000);x.update(price_type='asking_monthly_yuan',rent_type='整租')
    s.commit_page(rid,1,[x],source_url=None)
    assert q.comparable_rent('bj','c1',2,100)['status']=='INSUFFICIENT_SAMPLE'

def test_range_rent_and_shared_excluded(data):
    s,q,ids=data
    rid=s.create_run(dataset='rent',city='bj',scope={'url':'https://bj.lianjia.com/zufang/'})
    rows=[]
    for i in range(12):
        x=row('R'+str(i),3000);x.update(price_type='range_monthly_yuan',price_high=4000,rent_type='整租');rows.append(x)
    s.commit_page(rid,1,rows,source_url=None)
    assert q.comparable_rent('bj','c1',2,100)['rent_n']==0

def test_quality_reports_missing_transaction_labels(data):
    s,q,ids=data;r=q.quality()
    assert r['transaction_labels']==0
    assert '成交' in r['research_limits']

def test_macro_context_canonical_labels_and_bulk_export(data):
    s,q,ids=data
    with s.connect() as c:
        c.executescript('CREATE TABLE fact_macro_panel(month TEXT,city TEXT,credit_impulse REAL,nbs_price_index_mom REAL); INSERT INTO fact_macro_panel VALUES ("2026-09-01","bj",25,99),("2026-09-01","sh",25,98);')
    out=q.context('macro',city='北京')
    assert out['total']==1 and out['rows'][0]['social_financing_ttm_gdp_level_pct']==25
    assert 'credit_impulse' not in out['rows'][0]
    assert out['historical_backtest_allowed'] is False
    export=q.export(dataset='macro',format='jsonl')
    assert export['row_count']==2

def test_context_cannot_select_arbitrary_table(data):
    s,q,ids=data
    with pytest.raises(ValueError):q.context('sqlite_master')

def test_rent_yield_requires_explicit_quality_match(tmp_path):
    from housequant.store import Store
    from housequant.query import Research
    s=Store(tmp_path/'house.db')
    for dataset in ('listing','rent'):
        rid=s.create_run(dataset=dataset,city='bj',scope={'test':'quality'},snapshot_at='2026-10-10T00:00:00Z')
        rows=[{'source_listing_id':str(i),'community_id':'c1','bedrooms':2,'area':100,'price_low':500 if dataset=='listing' else 4000,'price_high':500 if dataset=='listing' else 4000,'price_type':'asking_total_wan' if dataset=='listing' else 'asking_monthly_yuan','rent_type':'整租','fitment':None} for i in range(10)]
        s.commit_page(rid,1,rows,source_url=None,evidence_hash='test')
        s.finish(rid)
    result=Research(s.path,tmp_path/'exports').comparable_rent('bj','c1',2,100,as_of_date='2026-10-10')
    assert result['status']=='QUALITY_MATCH_REQUIRED'
    assert 'asking_gross_yield_pct' not in result
