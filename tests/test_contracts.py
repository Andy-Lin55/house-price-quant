import importlib.util
import json
import sqlite3
import pytest
from housequant.store import Store

def test_quality_contracts_available():
    assert importlib.util.find_spec('housequant.contracts'), 'Missing explicit metric/vintage contracts'

def test_financial_revision_asof_uses_announcement_date(tmp_path):
    from housequant.contracts import record_financials,financial_asof
    s=Store(tmp_path/'house.db')
    with s.connect() as c:
        record_financials(c,[{'ts_code':'A','end_date':'20260331','ann_date':'20260428','roe':5}],vintage='2026-04-28')
        record_financials(c,[{'ts_code':'A','end_date':'20260331','ann_date':'20260801','roe':2}],vintage='2026-08-01')
        assert financial_asof(c,'A','2026-04-01')==[]
        assert financial_asof(c,'A','2026-05-01')[0]['roe']==5
        assert financial_asof(c,'A','2026-09-01')[0]['roe']==2

def test_missing_financial_announcement_not_backtestable(tmp_path):
    from housequant.contracts import record_financials,financial_asof
    s=Store(tmp_path/'house.db')
    with s.connect() as c:
        record_financials(c,[{'ts_code':'A','end_date':'20260331','roe':5}],vintage='2026-10-10')
        assert financial_asof(c,'A','2026-12-01')==[]

def test_unknown_legacy_diff_rejected(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'db'))
    from diff import compute_diff
    s=Store(tmp_path/'house.db')
    with s.connect() as c:
        c.executescript('CREATE TABLE fact_listing_snapshot(city TEXT,snapshot_date TEXT,hhid TEXT); INSERT INTO fact_listing_snapshot VALUES ("bj","2026-10-09","001"),("bj","2026-10-10","002");')
        with pytest.raises(ValueError,match='coverage|v2|scope'):compute_diff(c,'bj')

def test_unsafe_legacy_views_disabled_on_migration(tmp_path):
    p=tmp_path/'house.db'
    with sqlite3.connect(p) as c:
        c.executescript('CREATE VIEW v_rental_yield AS SELECT 5 AS gross_yield_pct; CREATE VIEW v_listing_turnover AS SELECT "removed" AS status;')
    Store(p)
    with sqlite3.connect(p) as c:
        assert c.execute('select * from v_rental_yield').fetchall()==[]
        assert c.execute('select * from v_listing_turnover').fetchall()==[]

def test_metric_registry_does_not_call_credit_level_impulse(tmp_path):
    from housequant.contracts import install_registry
    s=Store(tmp_path/'house.db')
    with s.connect() as c:
        install_registry(c)
        definitions=json.loads(c.execute("select definition_json from dataset_registry where dataset='macro'").fetchone()[0])
        assert definitions['credit_impulse']['canonical_name']=='social_financing_ttm_gdp_level_pct'
        assert definitions['nbs_price_index_mom']['housing_type']=='secondhand'
        assert definitions['historical_backtest_allowed'] is False

def test_late_revision_with_same_announcement_cannot_leak_to_past(tmp_path):
    from housequant.contracts import record_financials,financial_asof
    s=Store(tmp_path/'house.db')
    with s.connect() as c:
        record_financials(c,[{'ts_code':'A','end_date':'20260331','ann_date':'20260428','roe':5}],vintage='2026-04-28')
        record_financials(c,[{'ts_code':'A','end_date':'20260331','ann_date':'20260428','roe':1}],vintage='2026-10-10')
        assert financial_asof(c,'A','2026-05-01')[0]['roe']==5
