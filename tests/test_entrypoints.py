import importlib.util
import sqlite3
import sys
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]

def normalizer():
    spec=importlib.util.spec_from_file_location('legacy_normalize',ROOT/'crawler'/'normalize.py');m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m);return m

def test_default_input_ignores_rent_and_land_csv(tmp_path):
    m=normalizer();m.RAW_DIR=tmp_path;d=tmp_path/'bj';d.mkdir()
    (d/'2026-10-10_pg1-1.csv').write_text('hhid,total_price,area\n001,500,100\n')
    (d/'rent_by_bizcircle_2026-10-10.csv').write_text('bizcircle,rent_median\nA,3000\n')
    assert m.latest_raw_csv('bj').name=='2026-10-10_pg1-1.csv'

def test_normalize_import_preserves_partial_and_valid_date(tmp_path):
    m=normalizer();m.RAW_DIR=tmp_path;d=tmp_path/'bj';d.mkdir()
    (d/'2026-10-10_pg1-1.csv').write_text('hhid,total_price,area\n001,500,100\n')
    stats=m.run('bj',db_path=tmp_path/'house.db')
    assert stats['status']=='PARTIAL' and stats['row_count']==1
    with sqlite3.connect(tmp_path/'house.db') as c:
        assert c.execute('select snapshot_at from ingestion_run').fetchone()[0].startswith('2026-10-10')

def test_cli_reimport_legacy_is_idempotent(tmp_path):
    from housequant.cli import main
    db=tmp_path/'house.db'
    with sqlite3.connect(db) as c:
        c.executescript('CREATE TABLE fact_listing_snapshot(hhid TEXT,city TEXT,snapshot_date TEXT,total_price REAL,area REAL); INSERT INTO fact_listing_snapshot VALUES ("001","bj","2026-10-10",500,100);')
    assert main(['--db',str(db),'init'])==0
    assert main(['--db',str(db),'import-legacy'])==0
    with sqlite3.connect(db) as c:
        assert c.execute('select count(*) from observation').fetchone()[0]==1
        assert c.execute('select count(*) from fact_listing_snapshot').fetchone()[0]==1

def test_legacy_pw_cli_routes_to_durable_runner(monkeypatch,tmp_path):
    import housequant.cli
    spec=importlib.util.spec_from_file_location('legacy_pw',ROOT/'crawler'/'lianjia_pw.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    calls=[]
    def invoke(argv):calls.append(argv);return 0
    monkeypatch.setattr(housequant.cli,'main',invoke)
    assert m.main(['--city','sh','--max-pages','2','--headed'])==0
    assert len(calls)==1 and 'crawl' in calls[0] and '--max-pages' in calls[0]

def test_installed_package_default_paths_use_project_not_site_packages(tmp_path):
    from housequant.cli import default_project_root
    root=tmp_path/'project';(root/'housequant').mkdir(parents=True);(root/'pyproject.toml').write_text('[project]\nname="house-price-quant-local"\n')
    module=root/'.venv/lib/python3.11/site-packages/housequant/cli.py'
    assert default_project_root(module,root/'.venv')==root
    assert default_project_root(root/'housequant/cli.py',root/'.venv')==root

def test_switching_browser_keeps_existing_session_separate(monkeypatch,tmp_path):
    import housequant.cli as cli
    import housequant.browser as browser
    monkeypatch.setattr(cli,'ROOT',tmp_path)
    old=tmp_path/'.profiles/lianjia';old.mkdir(parents=True)
    (old/'session.marker').write_text('existing-session')
    async def local_browser_boundary(store,rid,profile,**kwargs):
        # Substitute only the external browser; real CLI/store/export still run.
        profile.mkdir(parents=True,exist_ok=True)
        (profile/'session.marker').write_text('new-session')
        store.set_state(rid,'ACTION_REQUIRED','CAPTCHA')
        return 'ACTION_REQUIRED'
    monkeypatch.setattr(browser,'run_browser',local_browser_boundary)
    assert cli.main(['--db',str(tmp_path/'house.db'),'--exports',str(tmp_path/'exports'),
                     'crawl','--city','sh','--max-pages','2','--browser','msedge'])==0
    assert (old/'session.marker').read_text()=='existing-session'
    assert (tmp_path/'.profiles/lianjia-msedge/session.marker').read_text()=='new-session'
