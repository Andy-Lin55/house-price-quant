"""Local entry point; acquisition stays separate from the readonly MCP."""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import json
import sqlite3
import sys
from datetime import datetime,timezone
from pathlib import Path
from .store import Store,dumps
from .parse import normalize_record,parse_page
from .query import Research

from .paths import ROOT,default_project_root

def import_legacy(store):
    imported=[]
    with store.connect() as c:
        tables={r[0] for r in c.execute('SELECT name FROM sqlite_master WHERE type="table"')}
        groups=[]
        for dataset,table in [('listing','fact_listing_snapshot'),('rent','fact_rent_snapshot')]:
            if table in tables:
                for group in c.execute(f'SELECT DISTINCT city,snapshot_date FROM "{table}" ORDER BY city,snapshot_date'):
                    raws=[dict(r) for r in c.execute(f'SELECT * FROM "{table}" WHERE city=? AND snapshot_date=? ORDER BY hhid',tuple(group))]
                    groups.append((dataset,group[0],group[1],raws,table))
    for dataset,city,day,raws,table in groups:
        key=hashlib.sha256(dumps([table,city,day,raws]).encode()).hexdigest()
        normalized=[normalize_record(x,dataset,city) for x in raws]
        rid=store.create_run(dataset=dataset,city=city,scope={'legacy_table':table,'snapshot_date':day,'coverage':'unknown'},source='legacy_db',snapshot_at=day+'T00:00:00+08:00',input_hash=key)
        if not store.done_pages(rid):store.commit_page(rid,1,normalized,source_url=None,evidence_hash=key,empty_evidence=not raws)
        store.set_state(rid,'PARTIAL','LEGACY_COVERAGE_AND_TIMESTAMP_UNKNOWN');imported.append({'run_id':rid,'dataset':dataset,'city':city,'rows':len(raws)})
    return imported

def backup_before_migration(path):
    if not path.exists():return None
    src=sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro',uri=True)
    try:
        if src.execute("SELECT 1 FROM sqlite_master WHERE name='ingestion_run'").fetchone():return None
        dest=path.parent/'backups'/('pre_v2_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.db')
        dest.parent.mkdir(parents=True,exist_ok=True);out=sqlite3.connect(dest)
        try:src.backup(out)
        finally:out.close()
        return str(dest)
    finally:src.close()

def main(argv=None):
    p=argparse.ArgumentParser(description='本地房价数据采集、恢复、质量和导出')
    p.add_argument('--db',type=Path,default=ROOT/'db'/'house.db');p.add_argument('--exports',type=Path,default=ROOT/'exports')
    commands=p.add_subparsers(dest='command',required=True)
    commands.add_parser('init');commands.add_parser('import-legacy');commands.add_parser('quality')
    for cmd in ('import-csv','import-page'):
        sub=commands.add_parser(cmd);sub.add_argument('path',type=Path);sub.add_argument('--city',choices=['bj','sh'],required=True);sub.add_argument('--dataset',choices=['listing','rent'],default='listing')
        if cmd=='import-csv':sub.add_argument('--date',required=True)
        else:sub.add_argument('--url',required=True);sub.add_argument('--page',type=int,default=1)
    crawl=commands.add_parser('crawl');crawl.add_argument('--city',required=True,choices=['bj','sh']);crawl.add_argument('--dataset',choices=['listing','rent'],default='listing');crawl.add_argument('--url');crawl.add_argument('--start-page',type=int,default=1);crawl.add_argument('--max-pages',type=int,default=10);crawl.add_argument('--run-id');crawl.add_argument('--profile',type=Path);crawl.add_argument('--browser',choices=['chromium','chrome','msedge'],default='chromium');crawl.add_argument('--headless',action='store_true');crawl.add_argument('--delay',type=float,default=15);crawl.add_argument('--cookies-file',type=Path)
    for cmd in ('query','export'):
        sub=commands.add_parser(cmd);sub.add_argument('--city',choices=['bj','sh']);sub.add_argument('--dataset',choices=['listing','rent','macro','land','estate_index','developer_daily','developer_financial_legacy','city_annual','district_fundamentals','price_index_70city','planning_events','land_quality','land_monthly'],default='listing');sub.add_argument('--run-id');sub.add_argument('--date-from');sub.add_argument('--date-to');sub.add_argument('--all-history',action='store_true')
        if cmd=='export':sub.add_argument('--format',choices=['csv','jsonl'],default='csv')
        else:sub.add_argument('--cursor');sub.add_argument('--limit',type=int,default=100)
    a=p.parse_args(argv)
    try:
        if a.command in {'quality','query','export'}:
            q=Research(a.db,a.exports)
            if a.command=='quality':result=q.quality()
            else:
                kw=dict(dataset=a.dataset,city=a.city,run_id=a.run_id,date_from=a.date_from,date_to=a.date_to,latest=not a.all_history)
                if a.command=='export':result=q.export(**kw,format=a.format)
                elif a.dataset in {'listing','rent'}:result=q.query(**kw,cursor=a.cursor,limit=a.limit)
                else:result=q.context(a.dataset,a.city,a.date_from,a.date_to,a.limit)
        else:
            backup=backup_before_migration(a.db);s=Store(a.db)
            if a.command=='init':result={'db':str(s.path),'backup':backup,'imported':import_legacy(s)}
            elif a.command=='import-legacy':result={'imported':import_legacy(s)}
            elif a.command=='import-csv':result={'run_id':s.import_csv(a.path,dataset=a.dataset,city=a.city,snapshot_date=a.date)}
            elif a.command=='import-page':
                parsed=parse_page(a.path.read_text(encoding='utf-8'),a.url,a.dataset,a.city)
                if parsed.state not in {'LIST','EMPTY'}:raise ValueError('page import rejected: '+parsed.state)
                if parsed.current_page is not None and parsed.current_page!=a.page:raise ValueError('page number mismatch')
                rid=s.create_run(dataset=a.dataset,city=a.city,scope={'url':a.url,'mode':'current_page'},start_page=a.page,end_page=a.page,source='lianjia_current_page')
                from .browser import save_evidence
                digest,path=save_evidence(s,rid,a.page,parsed.public_evidence)
                s.commit_page(rid,a.page,parsed.records,source_url=a.url,evidence_hash=digest,evidence_path=path,empty_evidence=parsed.state=='EMPTY',observed_total_pages=parsed.total_pages)
                state=s.finish(rid,capped=(parsed.total_pages or 0)>a.page or (parsed.total_pages or 0)>=100,total_pages=parsed.total_pages) if parsed.total_pages is not None else 'PARTIAL'
                # A manually imported page alone cannot assert complete multi-page coverage.
                if a.page>1 or parsed.total_pages is None:s.set_state(rid,'PARTIAL','CURRENT_PAGE_ONLY');state='PARTIAL'
                result={'run_id':rid,'status':state,'rows':len(parsed.records)}
            elif a.command=='crawl':
                from .browser import run_browser
                url=a.url or f'https://{a.city}.lianjia.com/'+('ershoufang/' if a.dataset=='listing' else 'zufang/')
                scope={'url':url,'sort':'site_default'};end=a.start_page+a.max_pages-1
                if a.run_id:s.validate_resume(a.run_id,dataset=a.dataset,city=a.city,scope=scope,start_page=a.start_page,end_page=end);rid=a.run_id
                else:rid=s.create_run(dataset=a.dataset,city=a.city,scope=scope,start_page=a.start_page,end_page=end)
                print('run_id='+rid,file=sys.stderr,flush=True)
                profile=a.profile or ROOT/'.profiles'/('lianjia' if a.browser=='chromium' else 'lianjia-'+a.browser)
                state=asyncio.run(run_browser(s,rid,profile,headless=a.headless,delay=a.delay,cookies_file=a.cookies_file,browser_choice=a.browser))
                exported=Research(s.path,a.exports).export(dataset=a.dataset,run_id=rid,latest=False)
                result={'run_id':rid,'status':state,'rows':len(s.rows(rid)),'export':exported}
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (ValueError,FileNotFoundError,sqlite3.Error) as e:
        print(str(e),file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
