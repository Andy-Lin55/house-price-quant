#!/usr/bin/env python3
"""Extract physical attributes and listing exposure from already collected data.
No prices are collected or exported. Filename dates are explicitly unverified.
Unchanged input snapshots are not represented as new observations.
"""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import csv,hashlib,json,re,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(Path(__file__).resolve().parent))
from monitor import write_csv,write_json,load,now,sha,stamp,canonical

def number(v):
 try:return float(str(v).replace(',',''))
 except (ValueError,TypeError):return None
def bedroom(v):
 m=re.search(r'(\d+)室',str(v));return int(m[1]) if m else None
def collect(root=ROOT):
 root=root.resolve();out=root/'data/supplement/rolling/liquidity/clean';out.mkdir(parents=True,exist_ok=True)
 source_manifest=[];records={};scope=set()
 candidates=root/'data/monitor/community_candidates.csv'
 if candidates.exists():
  with candidates.open(encoding='utf-8-sig') as f:scope={r['community'] for r in csv.DictReader(f)}
 scope.update(['慧芝湖二期','凯利海华府','印象欧洲','万科新里程','万科金色里程'])
 inputs=sorted((root/'data/raw').glob('*/*.csv'))+sorted((root/'data/raw/bj/history').glob('*.csv'))
 state_path=root/'data/monitor/nonprice_state.json'
 fingerprint=sha(canonical({'scope':sorted(scope),'inputs':[(str(p.relative_to(root)),stamp(p)) for p in inputs]}).encode())
 prior=load(state_path,{})
 if prior.get('fingerprint')==fingerprint and (out/'listing_nonprice_observations.csv').exists():return {'status':'unchanged','rows':prior.get('rows',0)}
 for p in inputs:
  before=stamp(p);hash_input=hashlib.sha256();file_rows=[]
  city='bj' if 'bj' in p.relative_to(root).parts else 'sh'
  historical='history' in p.parts
  with p.open('rb') as f:
   for chunk in iter(lambda:f.read(1024*1024),b''):hash_input.update(chunk)
  try:
   with p.open(encoding='utf-8-sig') as f:
    reader=csv.DictReader(f)
    if not {'community'}<=set(reader.fieldnames or []):continue
    if not ({'total_price','unit_price'} & set(reader.fieldnames or [])):continue
    for row in reader:
     if historical and row.get('community') not in scope:continue
     identifier=str(row.get('hhid') or row.get('source_listing_id') or '').strip("'")
     if not identifier:continue
     area=number(row.get('hourseSize') or row.get('area'))
     layout=row.get('hourseType') or row.get('layout') or ''
     observed=row.get('crawl_ts') or row.get('snapshot_at') or row.get('snapshot_date') or ''
     basis='crawler_reported_timestamp'
     if not observed:
      m=re.search(r'(20\d{6})',p.name)
      observed=datetime.strptime(m[1],'%Y%m%d').date().isoformat() if m else ''
      basis='filename_inferred_unverified' if observed else 'unknown'
     r=dict(city=row.get('city') or city,source_listing_id=identifier,community=row.get('community',''),
      district=row.get('district',''),bizcircle=row.get('bizcircle') or row.get('position') or '',
      area=area,layout=layout,bedrooms=bedroom(layout),orientation=row.get('orientation') or row.get('direction') or '',
      fitment=row.get('fitment',''),floor_info=row.get('floor_info') or row.get('level') or '',
      build_year=row.get('build_year') or row.get('buildTime') or '',elevator='',property_management='',
      follow_count=number(row.get('follow_count')),days_on_market=number(row.get('days_on_market')),
      source_snapshot_at=observed,source_snapshot_basis=basis,available_at=now(),historical_release_verified=0,
      source_url=row.get('link') or row.get('source_url') or '',source_id='local_'+sha(str(p.relative_to(root)).encode())[:16],
      source_file=str(p.relative_to(root)),vintage='current_local_acquisition',
      identity_status='platform_listing_id_only; same physical property unverified',
      sale_status='unknown; not inferred from disappearance')
     key=(r['city'],identifier,observed,r['community'],r['area'],r['layout'],r['floor_info'],r['build_year'],r['follow_count'],r['days_on_market'])
     if key not in records:records[key]=r
     file_rows.append(r)
   if before!=stamp(p):raise RuntimeError('Source changed during extraction: '+str(p))
   if file_rows:source_manifest.append(dict(source_id=file_rows[0]['source_id'],source_url='local retained public listing CSV; row URLs preserved',local_file=str(p.relative_to(root)),sha256=hash_input.hexdigest(),available_at=now(),definition='已采集原文件；仅提取非价格属性；历史快照日期未证实'))
  except UnicodeDecodeError:continue
 rows=sorted(records.values(),key=lambda r:(r['city'],r['source_listing_id'],r['source_snapshot_at']))
 write_csv(out/'listing_nonprice_observations.csv',rows)
 summary={}
 for r in rows:
  k=(r['city'],r['source_listing_id']);g=summary.setdefault(k,dict(city=k[0],source_listing_id=k[1],community=r['community'],first_observed_at=r['source_snapshot_at'],last_observed_at=r['source_snapshot_at'],observations=0,sale_status='unknown'))
  g['observations']+=1;g['first_observed_at']=min(g['first_observed_at'],r['source_snapshot_at']);g['last_observed_at']=max(g['last_observed_at'],r['source_snapshot_at'])
 write_csv(out/'listing_exposure_summary.csv',list(summary.values()))
 write_csv(out.parent/'SOURCE_MANIFEST.csv',source_manifest)
 result=dict(status='ok',rows=len(rows),platform_listing_ids=len(summary),source_files=len(source_manifest),historical_scope_communities=len(scope),fingerprint=fingerprint)
 write_json(state_path,result);write_json(out.parent/'VALIDATION.json',{**result,'no_price_columns':True,'unknown_sale_status':True,'historical_time_not_verified':True})
 return result
if __name__=='__main__':
 print(json.dumps(collect(),ensure_ascii=False))
 from collect_retained_transaction_nonprice import collect as collect_workbook
 result=collect_workbook()
 print(json.dumps({k:result[k] for k in ['status','candidate_rows','candidate_name_count'] if k in result},ensure_ascii=False))
