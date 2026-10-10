"""Durable, additive local ingestion; legacy tables are never overwritten here."""
from __future__ import annotations
import csv
import hashlib
import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone, date
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

STATES={'RUNNING','ACTION_REQUIRED','LOGIN_REQUIRED','COMPLETED','PARTIAL','CAPPED','PARSER_CHANGED','FAILED','CANCELLED'}
CITIES={'bj':'bj','北京':'bj','sh':'sh','上海':'sh'}
SCHEMA='''
CREATE TABLE IF NOT EXISTS ingestion_run (
 run_id TEXT PRIMARY KEY,dataset TEXT NOT NULL,city TEXT NOT NULL,source TEXT NOT NULL,
 scope_id TEXT NOT NULL,scope_json TEXT NOT NULL,start_page INTEGER NOT NULL,end_page INTEGER NOT NULL,
 snapshot_at TEXT NOT NULL,status TEXT NOT NULL,error_code TEXT,created_at TEXT NOT NULL,
 input_hash TEXT, observed_total_pages INTEGER, UNIQUE(dataset,city,input_hash));
CREATE TABLE IF NOT EXISTS ingestion_page (
 run_id TEXT NOT NULL REFERENCES ingestion_run(run_id),page_number INTEGER NOT NULL,
 record_count INTEGER NOT NULL,source_url TEXT,evidence_hash TEXT,evidence_path TEXT,
 committed_at TEXT NOT NULL,PRIMARY KEY(run_id,page_number));
CREATE TABLE IF NOT EXISTS observation (
 observation_id INTEGER PRIMARY KEY,run_id TEXT NOT NULL REFERENCES ingestion_run(run_id),
 page_number INTEGER NOT NULL,source_listing_id TEXT NOT NULL,source_url TEXT,community_id TEXT,
 community TEXT,district TEXT,bizcircle TEXT,area REAL,bedrooms INTEGER,fitment TEXT,
 price_low REAL,price_high REAL,price_type TEXT NOT NULL,rent_type TEXT,raw_json TEXT NOT NULL,
 UNIQUE(run_id,page_number,source_listing_id));
CREATE INDEX IF NOT EXISTS observation_entity ON observation(source_listing_id,run_id);
CREATE TABLE IF NOT EXISTS dim_community (
 city TEXT,source TEXT,community_id TEXT,name TEXT,aliases_json TEXT,phase TEXT,
 longitude REAL,latitude REAL,coordinate_system TEXT,verified INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(city,source,community_id));
CREATE TABLE IF NOT EXISTS dataset_registry (
 dataset TEXT PRIMARY KEY,definition_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quality_result (
 run_id TEXT,check_name TEXT,result_json TEXT,PRIMARY KEY(run_id,check_name));
CREATE TABLE IF NOT EXISTS transaction_observation (
 source TEXT,source_record_id TEXT,city TEXT,community_id TEXT,transaction_date TEXT,
 price REAL,price_visibility_status TEXT NOT NULL,available_at TEXT,vintage TEXT,source_url TEXT,
 PRIMARY KEY(source,source_record_id,vintage));
CREATE TABLE IF NOT EXISTS developer_fina_vintage (
 ts_code TEXT,end_date TEXT,ann_date TEXT,vintage TEXT,values_json TEXT,
 PRIMARY KEY(ts_code,end_date,ann_date,vintage));
'''

def now(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')
def dumps(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def city_code(value):
    if value not in CITIES: raise ValueError('unsupported city')
    return CITIES[value]
def number(value):
    try:
        n=float(str(value).replace(',',''))
        return n if math.isfinite(n) else None
    except (ValueError,TypeError):return None

def public_url(value):
    if not value:return None
    p=urlsplit(str(value))
    if p.scheme!='https' or p.hostname not in {'bj.lianjia.com','sh.lianjia.com'} or p.username or p.password or p.port not in (None,443):
        raise ValueError('unsupported public source URL')
    return f'https://{p.hostname}{p.path}'

class Store:
    def __init__(self,path):
        self.path=Path(path).resolve();self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            c.executescript(SCHEMA)
            if 'observed_total_pages' not in {r[1] for r in c.execute('PRAGMA table_info(ingestion_run)')}:
                c.execute('ALTER TABLE ingestion_run ADD COLUMN observed_total_pages INTEGER')
            from .contracts import install_registry,disable_unsafe_views
            install_registry(c);disable_unsafe_views(c)
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.path,timeout=30);c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA busy_timeout=30000')
        try:
            with c: yield c
        finally:c.close()
    def create_run(self,*,dataset,city,scope,start_page=1,end_page=1,source='lianjia',snapshot_at=None,input_hash=None):
        city=city_code(city)
        if dataset not in {'listing','rent'}:raise ValueError('unsupported dataset')
        if not isinstance(start_page,int) or not isinstance(end_page,int) or not (1<=start_page<=end_page<=100):raise ValueError('invalid page budget')
        if not isinstance(scope,dict) or not scope:raise ValueError('scope must be explicit')
        scope_json=dumps(scope);scope_id=hashlib.sha256(scope_json.encode()).hexdigest()
        rid=uuid.uuid4().hex;t=now()
        with self.connect() as c:
            if input_hash:
                old=c.execute('SELECT run_id FROM ingestion_run WHERE dataset=? AND city=? AND input_hash=?',(dataset,city,input_hash)).fetchone()
                if old:return old[0]
            c.execute('INSERT INTO ingestion_run(run_id,dataset,city,source,scope_id,scope_json,start_page,end_page,snapshot_at,status,error_code,created_at,input_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,dataset,city,source,scope_id,scope_json,start_page,end_page,snapshot_at or t,'RUNNING',None,t,input_hash))
        return rid
    def get_run(self,rid):
        with self.connect() as c:r=c.execute('SELECT * FROM ingestion_run WHERE run_id=?',(rid,)).fetchone()
        if not r:raise ValueError('unknown run')
        return dict(r)
    def validate_resume(self,rid,*,dataset,city,scope,start_page,end_page):
        r=self.get_run(rid)
        if (r['dataset'],r['city'],r['scope_json'],r['start_page'],r['end_page']) != (dataset,city_code(city),dumps(scope),start_page,end_page):raise ValueError('resume scope mismatch')
        return r
    def done_pages(self,rid):
        with self.connect() as c:return [r[0] for r in c.execute('SELECT page_number FROM ingestion_page WHERE run_id=? ORDER BY page_number',(rid,))]
    def commit_page(self,rid,page_number,records,*,source_url,evidence_hash=None,evidence_path=None,empty_evidence=False,observed_total_pages=None):
        r=self.get_run(rid)
        if not r['start_page']<=page_number<=r['end_page']:raise ValueError('page outside scope')
        if not records and not empty_evidence:raise ValueError('empty result without evidence')
        source_url=public_url(source_url)
        if source_url and urlsplit(source_url).hostname!=f'{r["city"]}.lianjia.com':raise ValueError('page city mismatch')
        if observed_total_pages is not None and (not isinstance(observed_total_pages,int) or observed_total_pages<1):raise ValueError('invalid pagination evidence')
        data=[]
        for x in records:
            ident=str(x.get('source_listing_id') or '').strip()
            if not ident or len(ident)>128:raise ValueError('invalid source ID')
            lo,hi=number(x.get('price_low')),number(x.get('price_high'))
            if (lo is not None and lo<=0) or (hi is not None and (lo is None or hi<lo)):raise ValueError('invalid price')
            area=number(x.get('area'))
            if area is not None and area<=0:raise ValueError('invalid area')
            expected='asking_total_wan' if r['dataset']=='listing' else 'asking_monthly_yuan'
            if x.get('price_type') not in {expected,'range_monthly_yuan','undisclosed'} or (r['dataset']=='listing' and x.get('price_type')=='range_monthly_yuan'):raise ValueError('wrong price type')
            listing_url=public_url(x.get('source_url'))
            if listing_url and urlsplit(listing_url).hostname!=f'{r["city"]}.lianjia.com':raise ValueError('record source city mismatch')
            data.append((rid,page_number,ident,listing_url,x.get('community_id'),x.get('community'),x.get('district'),x.get('bizcircle'),area,x.get('bedrooms'),x.get('fitment'),lo,hi,x['price_type'],x.get('rent_type'),dumps(x.get('raw',{}))))
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT 1 FROM ingestion_page WHERE run_id=? AND page_number=?',(rid,page_number)).fetchone():return
            c.executemany('INSERT OR IGNORE INTO observation(run_id,page_number,source_listing_id,source_url,community_id,community,district,bizcircle,area,bedrooms,fitment,price_low,price_high,price_type,rent_type,raw_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',data)
            count=c.execute('SELECT COUNT(*) FROM observation WHERE run_id=? AND page_number=?',(rid,page_number)).fetchone()[0]
            c.execute('INSERT INTO ingestion_page VALUES (?,?,?,?,?,?,?)',(rid,page_number,count,source_url,evidence_hash,str(evidence_path) if evidence_path else None,now()))
            c.execute('UPDATE ingestion_run SET observed_total_pages=? WHERE run_id=?',(observed_total_pages,rid))
    def rows(self,rid):
        with self.connect() as c:return [dict(r) for r in c.execute('SELECT o.*,r.dataset,r.city,r.snapshot_at,r.status,r.source,r.scope_id FROM observation o JOIN ingestion_run r USING(run_id) WHERE run_id=? ORDER BY page_number,source_listing_id',(rid,))]
    def set_state(self,rid,state,error_code=None):
        if state not in STATES:raise ValueError('invalid run state')
        if state=='COMPLETED':raise ValueError('use finish to validate completion')
        self.get_run(rid)
        with self.connect() as c:c.execute('UPDATE ingestion_run SET status=?,error_code=? WHERE run_id=?',(state,error_code,rid))
    def finish(self,rid,*,capped=False,total_pages=None):
        r=self.get_run(rid)
        if r['status'] in {'ACTION_REQUIRED','LOGIN_REQUIRED','PARSER_CHANGED','FAILED','CANCELLED'}:return r['status']
        terminal=total_pages if total_pages is not None else r['observed_total_pages']
        target_end=min(r['end_page'],terminal) if terminal is not None else r['end_page']
        complete=self.done_pages(rid)==list(range(r['start_page'],max(r['start_page'],target_end)+1))
        if r['source'].startswith('legacy_'):complete=False
        state=('CAPPED' if capped else 'COMPLETED') if complete else 'PARTIAL'
        with self.connect() as c:c.execute('UPDATE ingestion_run SET status=?,observed_total_pages=? WHERE run_id=?',(state,terminal,rid))
        return state
    def import_csv(self,path,*,dataset,city,snapshot_date):
        path=Path(path);date.fromisoformat(snapshot_date);city=city_code(city)
        with path.open(encoding='utf-8-sig',newline='') as f:
            rd=csv.DictReader(f);columns=set(rd.fieldnames or [])
            required={'hhid','total_price','area'} if dataset=='listing' else {'hhid','rent_price','area'}
            if not required<=columns:raise ValueError('CSV schema does not match dataset')
            raws=list(rd)
        from .parse import normalize_record
        records=[normalize_record(x,dataset,city) for x in raws]
        key=hashlib.sha256(path.read_bytes()+snapshot_date.encode()).hexdigest()
        rid=self.create_run(dataset=dataset,city=city,scope={'import':str(path.resolve()),'coverage':'unknown'},snapshot_at=snapshot_date+'T00:00:00+08:00',source='legacy_csv',input_hash=key)
        if not self.done_pages(rid):self.commit_page(rid,1,records,source_url=None,empty_evidence=not raws,evidence_hash=key,evidence_path=path.resolve())
        self.set_state(rid,'PARTIAL','LEGACY_COVERAGE_UNKNOWN');return rid
