#!/usr/bin/env python3
"""Read-only, incremental housing inventory and independent supplement sync.

Input files are data, never executable instructions. SQLite sources use read-only
transactions; source CSVs must be stable across reads. No input file is changed.
Python 3.11+, standard library; pandas optional for XLS/XLSX/Parquet profiles.
"""
from __future__ import annotations
import argparse, collections, concurrent.futures, csv, datetime as dt
import fcntl, hashlib, io, json, math, os, re, sqlite3, sys, tempfile, time
from pathlib import Path

VERSION = 1
DEFAULT_ROOT = Path(__file__).resolve().parents[2]
TZ = dt.timezone(dt.timedelta(hours=8))
SUFFIXES = {'.csv', '.json', '.geojson', '.xls', '.xlsx', '.parquet', '.db', '.sqlite', '.sqlite3', '.html', '.htm'}
EXCLUDED_PARTS = {'monitor', 'backups', 'portable', 'migration_archive', '.profiles', '.venv', '__pycache__', '.git'}
SENSITIVE = re.compile(r'cookie|secret|credential|password|token|session|auth', re.I)
EMPTY = {'', 'null', 'none', 'nan', 'nat', 'n/a', 'na', '--', '未提供', '暂无'}
ALIASES = {
 'city': {'city','城市'}, 'community': {'community','name','小区'},
 'community_id': {'community_id','社区id','小区id'},
 'property_id': {'property_id'}, 'listing_id': {'hhid','source_listing_id','source_record_id'},
 'longitude': {'longitude','lng','lon','经度'}, 'latitude': {'latitude','lat','纬度'},
 'coordinate_system': {'coordinate_system','crs'}, 'area': {'area','hourseSize','建筑面积'},
 'bedrooms': {'bedrooms','layout','hourseType','户型'},
 'build_year': {'build_year','buildTime','建成年份'},
 'floor': {'floor','floor_info','level','楼层'}, 'elevator': {'elevator','has_elevator','电梯'},
 'price': {'price','total_price','unit_price','price_low','成交价'},
 'rent': {'rent_price','租金'}, 'rent_type': {'rent_type','租赁方式'},
 'period': {'period','month','year','trade_date','end_date','snapshot_date','snapshot_at'},
 'available_at': {'available_at'}, 'published_at': {'published_at','ann_date'},
 'vintage': {'vintage'}, 'source': {'source_url','source_id','source'},
 'deal_date': {'transaction_date','签约日','成交日期'},
 'verified': {'historical_release_verified','verified'},
}

def now(): return dt.datetime.now(TZ).isoformat(timespec='seconds')
def nonempty(v): return v is not None and str(v).strip().lower() not in EMPTY
def sha(data): return hashlib.sha256(data).hexdigest()
def canonical(obj): return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, separators=(',',':'))
def write_json(path, obj): atomic(path, json.dumps(obj, ensure_ascii=False, indent=2)+'\n')
def atomic(path, text):
 path.parent.mkdir(parents=True, exist_ok=True)
 fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.'+path.name)
 try:
  with os.fdopen(fd,'w',encoding='utf-8') as f: f.write(text); f.flush(); os.fsync(f.fileno())
  os.replace(temp,path)
 finally:
  if os.path.exists(temp): os.unlink(temp)
def write_csv(path, rows, columns=None):
 if columns is None: columns = list(dict.fromkeys(k for row in rows for k in row))
 out=io.StringIO(); out.write('\ufeff')
 w=csv.DictWriter(out,fieldnames=columns or ['empty'],extrasaction='ignore'); w.writeheader()
 for row in rows: w.writerow({k:canonical(v) if isinstance(v,(dict,list)) else v for k,v in row.items()})
 atomic(path,out.getvalue())
def load(path, default):
 try: return json.loads(path.read_text(encoding='utf-8'))
 except FileNotFoundError: return default
def stamp(path):
 s=path.stat(); return [s.st_size,s.st_mtime_ns]
def relative(path,root): return str(path.relative_to(root))
def q(identifier): return '"'+identifier.replace('"','""')+'"'

def csv_rows(data):
 for encoding in ('utf-8-sig','gb18030'):
  try: text=data.decode(encoding); break
  except UnicodeDecodeError: continue
 else: raise ValueError('Unknown CSV encoding')
 reader=csv.DictReader(io.StringIO(text))
 if reader.fieldnames is None: raise ValueError('CSV has no header')
 cols=[str(c) for c in reader.fieldnames]
 if len(cols)!=len(set(cols)): raise ValueError('Duplicate CSV headers')
 rows=[]
 for r in reader:
  if None in r: raise ValueError('Malformed CSV: excess columns')
  if any(v is None for v in r.values()): raise ValueError('Malformed CSV: short row')
  rows.append(r)
 return cols,rows

def kind_for(name, cols):
 n=name.lower(); c=set(cols)
 if {'station_order','station_name_temporary','project_id'}<=c: return 'planned_station'
 if {'service_record_id','service_type'}<=c: return 'services'
 if {'entity_level','verification_scope'}<=c and c & {'elevator_as_reported','parking_as_reported','tenure_as_reported'}: return 'physical'
 if {'policy_id','policy_type'}<=c: return 'financing'
 if {'release_id','historical_release_verified'}<=c: return 'vintage'
 if 'community_liquidity' in n and {'city','community','metric','value','source_snapshot_at'}<=c: return 'liquidity'
 if 'transaction_date' in c or 'transaction_observation' in n: return 'transaction'
 if 'land_id' in c or 'land_' in n: return 'land'
 if 'supply' in n and 'metric' in c: return 'supply'
 if 'metric' in c and 'district' in c: return 'district_demand'
 if c & {'project_id','event_id','event_type','record_type'}: return 'planning'
 if (c & {'community_id','source_community_id','community'}) and c & {'coordinate_system','aliases_json','property_management'}: return 'community'
 if c & {'days_on_market','follow_count','first_observed_at','last_observed_at'} and 'liquidity' in n: return 'liquidity'
 if c & {'rent_price'} or ('rent' in n and 'price_low' in c): return 'rent'
 if c & {'total_price','unit_price','source_listing_id'} or 'listing' in n: return 'listing'
 if 'ann_date' in c or 'developer_fina' in n: return 'developer_vintage'
 if 'metric' in c or 'macro' in n or 'price_index' in n: return 'macro'
 return 'other'

def profile_rows(name, cols, rows):
 filled=collections.Counter(); cities=collections.Counter(); metrics=collections.Counter()
 ranges={}; digest=hashlib.sha256(); joint=collections.Counter(); domains={}
 for concept,aliases in ALIASES.items(): domains[concept]=set(cols)&aliases
 row_count=0
 for row in rows:
  row_count+=1
  digest.update(canonical(row).encode()); digest.update(b'\n')
  for col in cols:
   v=row.get(col)
   if not nonempty(v): continue
   filled[col]+=1
   if col in {'city','城市'}: cities[str(v)]+=1
   if col=='metric': metrics[str(v)]+=1
   if col in {'period','month','year','snapshot_date','snapshot_at','transaction_date','published_at','available_at','trade_date','event_date','effective_date'}:
    s=str(v); old=ranges.get(col,[s,s]); ranges[col]=[min(old[0],s),max(old[1],s)]
  present={c for c in cols if nonempty(row.get(c))}
  has={k:bool(names&present) for k,names in domains.items()}
  if has['community_id'] and has['longitude'] and has['latitude'] and has['coordinate_system']: joint['identified_geo']+=1
  if has['deal_date'] and has['price'] and has['community_id'] and has['source']: joint['transaction_minimum_fields']+=1
  if has['period'] and has['available_at'] and has['vintage'] and has['source']: joint['asof_fields']+=1
  if str(row.get('historical_release_verified','')).lower() in {'1','true'} and has['published_at'] and has['available_at']: joint['verified_release']+=1
  if has['area'] and has['bedrooms'] and has['build_year'] and has['floor']: joint['basic_physical_fields']+=1
  if has['rent'] and has['community'] and has['area'] and has['bedrooms'] and str(row.get('rent_type','')) in {'整租','whole','whole_unit'}: joint['whole_rent_minimum_fields']+=1
 return dict(dataset=name,kind=kind_for(name,cols),rows=row_count,columns=cols,
  nonnull=dict(filled),null_rate={c:round(1-filled[c]/row_count,4) if row_count else None for c in cols},
  cities=dict(cities),metrics=dict(metrics),date_ranges=ranges,joint=dict(joint),
  content_hash=digest.hexdigest(),status='ok')

def inspect_positional_csv(path,root):
 """Narrow adapter for the retained national CSV; names are positions, never inferred meanings."""
 rel=relative(path,root); before=stamp(path)
 encoding='utf-8-sig'
 try:
  with path.open(encoding=encoding,newline='') as f: next(csv.reader(f))
 except UnicodeDecodeError: encoding='gb18030'
 with path.open(encoding=encoding,newline='') as f:
  reader=csv.reader(f)
  try: original=next(reader)
  except StopIteration: raise ValueError('CSV has no header')
  named=[c for c in original if c!='']
  if len(named)!=len(set(named)): raise ValueError('Duplicate CSV headers')
  used=set(named); cols=[]
  for i,c in enumerate(original,1):
   alias=c
   if c=='':
    alias='__unlabeled_csv_column_'+str(i).zfill(4)
    while alias in used: alias+='_' 
   cols.append(alias); used.add(alias)
  def records():
   for line,row in enumerate(reader,2):
    if not row: continue
    if len(row)!=len(cols): raise ValueError('Malformed CSV: column width at input row '+str(line))
    yield dict(zip(cols,row))
  profile=profile_rows(rel,cols,records())
 profile['path']=rel
 profile['header_mapping']={'original':original,'normalized':cols,'renamed_positions_1based':[i+1 for i,c in enumerate(original) if c==''],'method':'positional_aliases_only_no_semantic_inference','all_columns_preserved':True}
 profile['row_identity_definition']='source CSV rows, not verified independent homes or historical observations'
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 if before!=stamp(path): raise RuntimeError('Source changed during read; deferred to next run')
 return dict(path=rel,stamp=before,sha256=h.hexdigest(),content_hash=h.hexdigest(),profiles=[profile],status='ok')

def inspect_file(path,root):
 rel=relative(path,root); before=stamp(path)
 if rel=='data/raw/paid/community_listing_2007_2023_national.csv':
  return inspect_positional_csv(path,root)
 if path.suffix in {'.db','.sqlite','.sqlite3'}:
  conn=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)
  try:
   conn.execute('PRAGMA query_only=ON'); conn.execute('BEGIN')
   tables=conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
   profiles=[]
   for (t,) in tables:
    cur=conn.execute('SELECT * FROM '+q(t)); cols=[x[0] for x in cur.description]
    p=profile_rows(rel+'::'+t,cols,[dict(zip(cols,row)) for row in cur])
    p.update(path=rel,table=t); profiles.append(p)
   return dict(path=rel,stamp=before,profiles=profiles,status='ok',content_hash=sha(canonical(profiles).encode()))
  finally: conn.close()
 data=path.read_bytes()
 if before!=stamp(path): raise RuntimeError('Source changed during read; deferred to next run')
 suffix=path.suffix.lower(); profiles=[]
 if suffix=='.csv':
  cols,rows=csv_rows(data); profiles=[profile_rows(rel,cols,rows)]
 elif suffix in {'.json','.geojson'}:
  obj=json.loads(data)
  if isinstance(obj,list) and all(isinstance(r,dict) for r in obj):
   profiles=[profile_rows(rel,list(dict.fromkeys(k for r in obj for k in r)),obj)]
  # Connector responses, authentication and arbitrary config are not model tables.
 elif suffix in {'.xls','.xlsx','.parquet'}:
  import pandas as pd
  if suffix=='.parquet': frames={'data':pd.read_parquet(io.BytesIO(data))}
  else: frames=pd.read_excel(io.BytesIO(data),sheet_name=None)
  for sheet,frame in frames.items():
   frame.columns=[str(c) for c in frame.columns]
   frame=frame.astype(object).where(frame.notna(),None)
   profiles.append(profile_rows(rel+'::'+sheet,list(frame.columns),frame.to_dict('records')))
 for p in profiles: p['path']=rel
 return dict(path=rel,stamp=before,sha256=sha(data),content_hash=sha(data),profiles=profiles,status='ok')

def discover(root):
 files=[]
 for sub in ('data','db','exports'):
  base=root/sub
  if not base.exists(): continue
  for p in base.rglob('*'):
   if p.is_symlink() or not p.is_file() or p.suffix.lower() not in SUFFIXES: continue
   rel=p.relative_to(root)
   # Derived daily outputs must not inflate source coverage or feed themselves.
   if rel.parts[:3]==('data','cleaned','daily'): continue
   if set(rel.parts)&EXCLUDED_PARTS or SENSITIVE.search(p.name): continue
   files.append(p)
 return sorted(files)

def verify_manifests(root):
 checks=[]; source_good={}; errors=[]
 manifests=sorted(p for p in (root/'data/supplement').rglob('*') if p.is_file() and p.name.lower() in {'source_manifest.csv','source_manifest.json'})
 for manifest in manifests:
  if 'monitor' in manifest.parts or manifest.is_symlink(): continue
  try:
   if manifest.suffix=='.json':
    if any(p.name.lower()=='source_manifest.csv' for p in manifest.parent.iterdir()): continue
    obj=json.loads(manifest.read_text(encoding='utf-8-sig'))
    rows=obj if isinstance(obj,list) else obj.get('sources',[])
    rows=[{**row,'sha256':row.get('sha256') or row.get('local_fileSHA256') or row.get('local_file_sha256','')} for row in rows]
   else: _,rows=csv_rows(manifest.read_bytes())
   for row in rows:
    if not row.get('local_file') and row.get('error'):
     checks.append(dict(manifest=relative(manifest,root),source_id=row.get('source_id',''),passed=None,status='recorded_fetch_failure',error=row['error']))
     source_good[row.get('source_id','')]=False
     continue
    for field,hash_field in [('local_file','sha256'),('text_file','text_sha256'),('text_local_file','text_sha256'),('additional_local_file','additional_sha256')]:
     local=row.get(field,'')
     if field!='local_file' and not local: continue
     p=Path(local)
     if not p.is_absolute():
      choices=[candidate for candidate in (root/p,manifest.parent/p) if candidate.exists()]
      if len({str(candidate.resolve()) for candidate in choices})>1: raise ValueError('Ambiguous relative evidence path')
      p=choices[0] if choices else manifest.parent/p
     resolved=p.resolve()
     if not resolved.is_relative_to(root) or p.is_symlink(): raise ValueError('Evidence path outside project or symlink')
     expected=row.get(hash_field,''); passed=bool(expected) and resolved.is_file() and sha(resolved.read_bytes())==expected
     checks.append(dict(manifest=relative(manifest,root),source_id=row.get('source_id',''),local_file=relative(resolved,root),passed=passed))
     sid=row.get('source_id',''); source_good[sid]=source_good.get(sid,True) and passed
     if not passed: errors.append(dict(path=local,error='Evidence SHA256 missing or mismatch'))
  except Exception as e: errors.append(dict(path=relative(manifest,root),error=str(e)))
 return dict(checks=checks,errors=errors,verified_source_ids=sorted(s for s,ok in source_good.items() if s and ok))

def sync_clean(root,out,verified_sources=(),verified_audit_files=()):
 """Version-aware row union, with lineage; conflicts remain separate vintages."""
 district=[]; planning=[]; rents=[]; communities=[]; liquidity=[]; rental_exposure=[]; community_liquidity=[]; developers=[]; financing=[]; releases=[]; physical=[]; services=[]; stations=[]; permits=[]; audited_annual=[]; issues=[]
 audited={}; audited_count=0; source_hashes={}
 for af in sorted((root/'data/supplement').rglob('strict_pit_admission.csv')):
  if relative(af,root) not in verified_audit_files: continue
  try:
   _,arows=csv_rows(af.read_bytes())
   for ar in arows:
    if str(ar.get('strict_pit_eligible'))!='0': continue
    sp=(root/ar['source_file']).resolve()
    if not sp.is_relative_to(root) or not sp.is_file(): raise ValueError('Audited source missing or outside project')
    if str(sp) not in source_hashes: source_hashes[str(sp)]=sha(sp.read_bytes())
    if source_hashes[str(sp)]!=ar['source_file_sha256']: raise ValueError('Audited source changed; re-audit required')
    key=(relative(sp,root),ar['city'],ar['year'],ar['metric'],ar['source_id'])
    audited[key]={**ar,'audit_file':relative(af,root)}
  except Exception as e: issues.append(dict(path=relative(af,root),error=str(e)))
 for p in sorted((root/'data/supplement').rglob('*.csv')):
  if 'monitor' in p.parts or p.is_symlink() or not ('clean' in p.parts or p.name=='community_attributes.csv'): continue
  try:
   before=stamp(p); cols,rows=csv_rows(p.read_bytes())
   if before!=stamp(p): raise RuntimeError('source changed')
   if {'station_order','station_name_temporary','project_id'}<=set(cols): target=stations
   elif {'service_record_id','service_type'}<=set(cols): target=services
   elif {'entity_level','verification_scope'}<=set(cols) and set(cols)&{'elevator_as_reported','parking_as_reported','tenure_as_reported'}: target=physical
   elif {'policy_id','policy_type'}<=set(cols): target=financing
   elif {'release_id','historical_release_verified'}<=set(cols): target=releases
   elif {'ts_code','statement','ann_date','f_ann_date','end_date','report_type','update_flag'}<=set(cols): target=developers
   elif 'community_liquidity' in p.name and {'city','community','metric','value','source_snapshot_at'}<=set(cols): target=community_liquidity
   elif {'city','permit_id','project_name','issued_at'}<=set(cols): target=permits
   elif {'city','district','year','metric','value','unit'}<=set(cols): target=district
   elif any(k[0]==relative(p,root) for k in audited) and {'city','year','metric','value','unit'}<=set(cols): target=audited_annual
   elif 'city' in cols and set(cols)&{'project_id','event_id'}: target=planning
   elif {'city','source_listing_id','source_snapshot_at'}<=set(cols): target=liquidity
   elif {'city','rent_price','rent_type','area','bedrooms'}<=set(cols): target=rents
   elif {'city','community','address','build_year'}<=set(cols): target=communities
   else: continue
   for row in rows:
    ak=(relative(p,root),row.get('city',''),row.get('year',''),row.get('metric',''),row.get('source_id',''))
    if ak in audited:
     ar=audited[ak]; audited_count+=1
     row={**row,'historical_release_verified_as_reported':row.get('historical_release_verified',''),
      'available_at_as_reported':row.get('available_at',''),'historical_release_verified':'0',
      'available_at':ar['actual_evidence_collected_at'],'strict_pit_eligible':'0',
      'historical_verification_audit_file':ar['audit_file'],'historical_verification_audit_reason':ar['gate_reason']}
    if target is liquidity and str(row.get('build_year','')).strip() in {'板楼','塔楼','板塔结合','暂无数据'}:
     reported=row.get('build_year','')
     row={**row,'build_year_as_reported':reported,'build_year':'',
      'build_year_quality_flag':'building_type_mapped_as_year' if reported.strip()!='暂无数据' else 'source_year_unavailable',
      'build_year_model_eligible':'0'}
    destination=rental_exposure if target is liquidity and row.get('listing_type')=='rent' else target
    destination.append({**row,'lineage_file':relative(p,root),
     'source_evidence_integrity':'sha256_verified' if row.get('source_id') in verified_sources else 'unverified'})
  except Exception as e: issues.append(dict(path=relative(p,root),error=str(e)))
 def union(rows,key_fields):
  grouped={}
  for row in rows:
   payload={k:v for k,v in row.items() if k!='lineage_file'}; key=canonical(payload)
   if key not in grouped: grouped[key]={**payload,'lineage_files':[]}
   grouped[key]['lineage_files'].append(row['lineage_file'])
  unique=list(grouped.values()); checks=collections.defaultdict(set)
  for row in unique: checks[tuple(str(row.get(k,'')) for k in key_fields)].add(str(row.get('value','')))
  for row in unique:
   row['value_conflict']=int(str(row.get('value_conflict',0)).lower() in {'1','true'} or len(checks[tuple(str(row.get(k,'')) for k in key_fields)])>1)
   row['lineage_files']=sorted(set(row['lineage_files']))
  return sorted(unique,key=canonical)
 permits=union(permits,['city','permit_id','source_id','vintage'])
 district=union(district,['city','district','year','period','reference_date','metric','unit','vintage','observation_type'])
 planning=union(planning,['city','project_id','event_id','published_at','event_date','effective_date','record_type','event_type'])
 rents=union(rents,['city','source_record_id','observed_at','vintage'])
 communities=union(communities,['city','community','phase','source_id','vintage'])
 liquidity=union(liquidity,['city','source_listing_id','source_snapshot_at','vintage'])
 rental_exposure=union(rental_exposure,['city','provider','source_listing_id','source_snapshot_at','vintage'])
 community_liquidity=union(community_liquidity,['city','community','metric','source_id','source_snapshot_at','vintage'])
 developers=union(developers,['ts_code','statement','end_date','ann_date','f_ann_date','report_type','update_flag','vintage'])
 financing=union(financing,['city','policy_id','rule_id','effective_date','vintage'])
 releases=union(releases,['release_id','period','metric','unit','vintage'])
 physical=union(physical,['city','community','phase','source_listing_id','source_id','vintage'])
 services=union(services,['city','service_record_id','academic_year','rule_type','source_id','vintage'])
 stations=union(stations,['city','project_id','event_id','station_order','vintage'])
 write_csv(out/'synced_audited_city_annual.csv',union(audited_annual,['city','year','metric','source_id','vintage']))
 write_csv(out/'synced_presale_permits.csv',permits)
 write_csv(out/'synced_district_fundamentals.csv',district)
 write_csv(out/'synced_planning_events.csv',planning)
 write_csv(out/'synced_rent_observations.csv',rents)
 write_csv(out/'synced_community_attributes.csv',communities)
 write_csv(out/'synced_listing_nonprice_observations.csv',liquidity)
 write_csv(out/'synced_rental_exposure_observations.csv',rental_exposure)
 write_csv(out/'synced_community_liquidity_observations.csv',community_liquidity)
 write_csv(out/'synced_developer_financial_versions.csv',developers)
 write_csv(out/'synced_financing_policies.csv',financing)
 write_csv(out/'synced_historical_releases.csv',releases)
 write_csv(out/'synced_physical_attributes.csv',physical)
 write_csv(out/'synced_services_rules.csv',services)
 write_csv(out/'synced_transit_planned_stations.csv',stations)
 return dict(audited_historical_rows=audited_count,presale_permit_rows=len(permits),district_rows=len(district),planning_rows=len(planning),planned_station_rows=len(stations),rent_rows=len(rents),community_attribute_rows=len(communities),listing_nonprice_rows=len(liquidity),listing_invalid_build_year_rows=sum(bool(r.get('build_year_quality_flag')) for r in liquidity),listing_duplicate_snapshot_groups=sum(n>1 for n in collections.Counter(tuple(r.get(k,'') for k in ['source_id','source_listing_id','source_snapshot_at']) for r in liquidity if all(r.get(k) for k in ['source_id','source_listing_id','source_snapshot_at'])).values()),rental_exposure_rows=len(rental_exposure),community_liquidity_rows=len(community_liquidity),developer_financial_rows=len(developers),financing_policy_rows=len(financing),historical_release_rows=len(releases),physical_attribute_rows=len(physical),services_rule_rows=len(services),services_rows_by_type=dict(collections.Counter(r.get('service_type','unknown') for r in services)),district_value_conflicts=sum(r['value_conflict'] for r in district),errors=issues)

def community_candidates(root,out):
 conn=sqlite3.connect((root/'db/house.db').as_uri()+'?mode=ro',uri=True,timeout=5)
 source=[]
 try:
  conn.execute('PRAGMA query_only=ON'); conn.execute('BEGIN')
  tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  for t in ('fact_listing_snapshot','fact_rent_snapshot'):
   if t not in tables: continue
   cur=conn.execute('SELECT * FROM '+q(t)); cols=[x[0] for x in cur.description]
   for row in cur: source.append((t,dict(zip(cols,row))))
  if {'observation','ingestion_run'}<=tables:
   cur=conn.execute('SELECT o.*,r.city,r.dataset FROM observation o JOIN ingestion_run r ON o.run_id=r.run_id')
   cols=[x[0] for x in cur.description]
   for row in cur: source.append(('observation',dict(zip(cols,row))))
 finally: conn.close()
 # Current raw rows can precede ingestion. Older historical filenames need explicit date mapping.
 for p in sorted((root/'data/raw').glob('*/*.csv')):
  try:
   before=stamp(p); cols,rows=csv_rows(p.read_bytes())
   if before!=stamp(p): continue
   if {'city','community','area'}<=set(cols) and ('total_price' in cols or 'rent_price' in cols):
    source.extend((relative(p,root),r) for r in rows)
  except Exception: continue
 grouped={}
 for origin,row in source:
  if not nonempty(row.get('community')) or row.get('city') not in {'sh','bj','上海','北京'}: continue
  key=tuple(str(row.get(k,'')) for k in ('city','district','bizcircle','community'))
  if key not in grouped: grouped[key]=dict(zip(('city','district','bizcircle','community'),key),origins=set(),community_ids=set(),observations=0)
  g=grouped[key]; g['origins'].add(origin); g['observations']+=1
  if nonempty(row.get('community_id')): g['community_ids'].add(str(row['community_id']))
 rows=[]
 for key,g in sorted(grouped.items()):
  rows.append({**g,'origins':sorted(g['origins']),'community_ids':sorted(g['community_ids']),
   'candidate_key':sha(canonical(key).encode())[:20],'verification_status':'待核验：候选名称，不是可信房屋ID'})
 write_csv(out/'community_candidates.csv',rows)
 return dict(candidate_communities=len(rows),cities=dict(collections.Counter(r['city'] for r in rows)))

def gap_report(root,profiles,events):
 paths=[p for p in (root/'data/supplement').rglob('model_data_gap_register.csv') if 'monitor' not in p.parts]
 if not paths: raise FileNotFoundError('Original model gap register missing')
 with sorted(paths)[0].open(encoding='utf-8-sig') as f: baseline=list(csv.DictReader(f))
 # Retained national community-month aggregates are inventoried, but cannot
 # establish dwelling attributes, listing paths, or point-in-time admission.
 # Filter at this consumer boundary so cached profiles cannot bypass the rule.
 coverage_profiles=[p for p in profiles if p.get('path')!='data/raw/paid/community_listing_2007_2023_national.csv']
 groups=collections.defaultdict(list)
 for p in coverage_profiles:
  if p['status']=='ok' and p['rows']>0: groups[p['kind']].append(p)
 domains={'真实成交标签':'transaction','房屋与小区统一标识':'community','历史时点可见性':'vintage',
 '家庭配置与约束':'family','可比整租和净租金':'rent','区域人口收入就业':'district_demand',
 '竞争住宅供应':'supply','规划与通勤':'planning','小区和房屋质量':'physical',
 '流动性历史':'liquidity','真实融资与税费':'financing','学区及公共服务':'services','地产股因子历史版本':'developer_vintage'}
 allrows=sum(p['rows'] for p in profiles)
 evidence={'transaction':groups['transaction'],'community':groups['community'],
 'rent':groups['rent'],'district_demand':groups['district_demand'],'supply':groups['land']+groups['supply'],
 'planning':groups['planning']+groups['planned_station'],'physical':groups['physical']+groups['listing']+groups['community']+groups['liquidity'],'liquidity':groups['listing']+groups['liquidity'],
 'vintage':[p for p in coverage_profiles if p.get('joint',{}).get('asof_fields',0)],'financing':groups['financing'],'services':groups['services'],'developer_vintage':groups['developer_vintage']}
 relevant={domain:sum(p['rows'] for p in ps) for domain,ps in evidence.items()}
 statuses=[]; tasks=[]; attempts=load(root/'data/monitor/attempts.json',{})
 changed={e['path'] for e in events if e['event'] in {'new','changed'}}
 for gap in baseline:
  d=domains[gap['data']]; ps=evidence.get(d,[])
  joint={k:sum(p.get('joint',{}).get(k,0) for p in ps) for k in ('identified_geo','transaction_minimum_fields','verified_release','basic_physical_fields','whole_rent_minimum_fields')}
  if d=='family': status='待个人输入或实际报价'
  elif not ps: status='未发现有记录的有效数据表'
  else: status='已有候选数据，仍需业务核验与覆盖检验'
  cities=sorted({c for p in ps for c in p.get('cities',{})})
  if d=='district_demand': detail='区级面板可增量合并；仍需核验指标口径、两城年份覆盖与发布版本'
  elif d=='liquidity': detail='历史挂牌仅支持挂牌观察；下架/重复挂牌不能当成交；租赁曝光不能当买卖流动性，仍需失败/成交区分'
  elif d=='transaction': detail=f"最低字段非空记录 {joint['transaction_minimum_fields']}；尚未证明价格可见、同产品样本充足或标签成熟"
  elif d=='community': detail=f"ID+坐标+坐标系非空记录 {joint['identified_geo']}；字段非空不代表可信身份或坐标核验"
  elif d=='vintage': detail=f"带核验标记及发布/可见日的记录 {joint['verified_release']}；源数据标记仍需证据复核"
  elif d=='rent': detail=f"整租且社区/面积/户型/租金非空记录 {joint['whole_rent_minimum_fields']}；跨文件导出不累计为独立样本，净费用仍缺"
  elif d=='physical': detail=f"跨来源基础属性非空记录 {joint['basic_physical_fields']}（含重复导出，非独立住房数）；商业资料仍需现场核验，缺电梯×楼层等不能完成质量控制"
  elif d=='financing': detail='公开政策需按生效时间、适用条件及后续修订匹配；个人资格认定、银行审批报价与实际中介成本仍待核验'
  elif d=='services': detail='年度招生规则需与具体门牌、学位占用及资格匹配；学校标签或服务目录不能证明录取，未核验坐标系的点位不进入通勤计算'
  else: detail=gap['requirement']
  owner=('另一工作流：仅挂牌价与成交价' if d=='transaction' else '本工作流：采集、整理与核验')
  if d=='family': owner='本工作流整理；个人金额与需求由用户提供'
  if d=='financing': owner='本工作流采集公开政策；个人融资认定与报价待核验'
  statuses.append(dict(priority=gap['priority'],data=gap['data'],domain=d,current_status=status,
   evidence_sources=len(ps),evidence_cities=';'.join(cities),minimum_field_checks=joint,
   changed_sources=sum(p['path'] in changed for p in ps),next_required=detail,
   owner=owner,original_owner=gap['owner'],original_status=gap['status'],auto_closed=False))
  action='external_collection' if d=='transaction' else ('personal_input' if d=='family' else 'public_research')
  last=attempts.get(d,{})
  due=True
  if last.get('at'):
   elapsed=(dt.datetime.now(TZ)-dt.datetime.fromisoformat(last['at'])).total_seconds()
   due=elapsed >= (24*3600 if last.get('outcome')=='blocked' else 6*3600)
  tasks.append(dict(task_id=d,priority=gap['priority'],data=gap['data'],action=action,owner=owner,
   due=due,last_attempt=last.get('at',''),last_outcome=last.get('outcome',''),requirement=gap['requirement'],
   changed_sources=sum(p['path'] in changed for p in ps),destination=f"data/supplement/rolling/{'transit_events' if d=='planning' else d}/",
   instruction='本工作流负责所有非价格数据的实际采集与核验；仅挂牌价和成交价交另一工作流。可读取其新价格记录提取非价格属性和历史过程，缺字段由本工作流补。个人事实不代填。'))
 return statuses,tasks

def run(root,workers=4):
 root=root.resolve()
 out=root/'data/monitor'; out.mkdir(parents=True,exist_ok=True)
 with (out/'run.lock').open('a') as lock:
  try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError: return dict(status='skipped',reason='another monitor run is active')
  previous=load(out/'state.json',{'files':{},'run_id':None}); files=discover(root); current={}; errors=[]
  todo=[]
  for p in files:
   rel=relative(p,root); old=previous['files'].get(rel)
   # Active DB/WAL gets a new consistent profile every run, including checkpoint changes.
   if p.suffix not in {'.db','.sqlite','.sqlite3'} and old and old.get('stamp')==stamp(p) and old.get('status')=='ok': current[rel]=old
   else: todo.append(p)
  with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
   futures={pool.submit(inspect_file,p,root):p for p in todo}
   for f in concurrent.futures.as_completed(futures):
    p=futures[f]; rel=relative(p,root)
    try: current[rel]=f.result()
    except Exception as e:
     errors.append(dict(path=rel,error=str(e))); old=previous['files'].get(rel)
     # Failed reads do not pretend a previous successful table was updated.
     if old: current[rel]={**old,'status':'deferred','error':str(e)}
     else: current[rel]=dict(path=rel,status='deferred',error=str(e),profiles=[])
  events=[]
  for rel,item in sorted(current.items()):
   old=previous['files'].get(rel)
   if item.get('status')!='ok': continue
   event='new' if old is None else ('changed' if item.get('content_hash')!=old.get('content_hash') else None)
   if event:
    before={p['dataset']:p for p in (old or {}).get('profiles',[])}
    changes=[]
    for p in item.get('profiles',[]):
     b=before.get(p['dataset'],{})
     if p['content_hash']!=b.get('content_hash'):
      changes.append(dict(dataset=p['dataset'],rows_before=b.get('rows',0),rows_after=p['rows'],
       delta_rows=p['rows']-b.get('rows',0),added_columns=sorted(set(p['columns'])-set(b.get('columns',[]))),
       cities=p['cities'],date_ranges=p['date_ranges']))
    events.append(dict(event=event,path=rel,changes=changes))
  for rel in sorted(set(previous['files'])-set(current)): events.append(dict(event='removed',path=rel,changes=[]))
  profiles=[p for item in current.values() if item.get('status')=='ok' for p in item.get('profiles',[])]
  provenance=verify_manifests(root)
  write_json(out/'source_integrity.json',provenance)
  errors.extend(provenance['errors'])
  sync=sync_clean(root,out,set(provenance['verified_source_ids']),{c['local_file'] for c in provenance['checks'] if c.get('passed') and c.get('local_file')})
  db=current.get('db/house.db',{})
  if db.get('status')=='ok':
   portable_state=load(out/'portable_snapshot_state.json',{})
   if portable_state.get('source_hash')!=db.get('content_hash') or portable_state.get('journal_mode')!='delete':
    portable=root/'db/portable';portable.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(dir=portable,prefix='.snapshot-',suffix='.db');os.close(fd)
    source=sqlite3.connect((root/'db/house.db').as_uri()+'?mode=ro',uri=True,timeout=5)
    target=sqlite3.connect(temp)
    try:
     source.backup(target)
     if target.execute('PRAGMA journal_mode=DELETE').fetchone()[0]!='delete': raise RuntimeError('Portable snapshot journal mode is not self-contained')
     if target.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise RuntimeError('Portable snapshot failed integrity check')
     os.replace(temp,portable/'house_latest.db')
     write_json(out/'portable_snapshot_state.json',dict(at=now(),source_hash=db['content_hash'],journal_mode='delete',path='db/portable/house_latest.db'))
    finally:
     source.close();target.close()
     if os.path.exists(temp):os.unlink(temp)
  try: candidates=community_candidates(root,out)
  except Exception as e: candidates={'error':str(e)}; errors.append(dict(path='community_candidates',error=str(e)))
  gaps,tasks=gap_report(root,profiles,events)
  run_id=dt.datetime.now(TZ).strftime('%Y%m%dT%H%M%S%f%z'); initial=previous['run_id'] is None
  result=dict(version=VERSION,run_id=run_id,at=now(),status='partial' if errors or sync['errors'] else 'ok',
   baseline=initial,files=len(current),profiled_tables=len(profiles),changed_files=0 if initial else len(events),
   baseline_files=len(events) if initial else 0,events=events,errors=errors,sync=sync,candidates=candidates,
   provenance_checks=len(provenance['checks']),
   gaps=gaps,tasks=tasks,note='各来源包含重复导出与版本，行数不能相加为独立样本；候选数据不自动关闭缺口。')
  write_json(out/'runs'/f'{run_id}.json',result)
  write_json(out/'latest.json',result)
  write_json(out/'state.json',dict(version=VERSION,run_id=run_id,files=current))
  write_csv(out/'dataset_inventory.csv',profiles)
  write_csv(out/'gap_status.csv',gaps)
  write_csv(out/'supplement_tasks.csv',tasks)
  write_json(out/'supplement_tasks.json',tasks)
  with (out/'events.jsonl').open('a',encoding='utf-8') as f:
   for e in events: f.write(canonical(dict(run_id=run_id,at=result['at'],baseline=initial,**e))+'\n')
  lines=['# 房产数据增量监控',f"\n检查时间：{result['at']}。状态：{result['status']}。",
   f"\n已检查 {len(current)} 个文件、{len(profiles)} 个数据表。"+('本次建立基线，已有文件不算新增。' if initial else f"相对上次 {len(events)} 个文件发生实质变化。"),
   f"\n独立同步区级数据 {sync['district_rows']} 条、规划事件 {sync['planning_rows']} 条；保留版本、来源和冲突标记。",
   f"\n独立同步预售许可来源版本 {sync['presale_permit_rows']} 条；用途未知保持未知，获批许可不是在售住房或待售库存，页内记录不代表全市完整覆盖。",
   f"\n规划草案站点关系 {sync['planned_station_rows']} 条另表保存，不增加公告事件数；暂命名及未知坐标不能代替运营站点与实际通勤。",
   f"\n同步整租广告 {sync['rent_rows']} 条、小区属性来源版本 {sync['community_attribute_rows']} 条、非价格历史观察 {sync['listing_nonprice_rows']} 条。",
   f"\n非价格合并中隔离 {sync.get('listing_invalid_build_year_rows',0)} 条无效建年字段，原建筑类型或暂无数据保留在报告字段；{sync.get('listing_duplicate_snapshot_groups',0)}组同源同ID同日属性版本不能累计为独立住房，原始记录不改。",
   f"\n另表同步租赁曝光观察 {sync['rental_exposure_rows']} 条，不并入买卖观察或成交周期；旧记录未明确类型时仍保留原始类型未知。",
   f"\n另表同步平台自报小区流动性汇总 {sync['community_liquidity_rows']} 条，不属于核验成交标签或全市场库存。",
   f"\n独立同步开发商财报来源版本 {sync['developer_financial_rows']} 条；当前接口版本和公告日期不证明历史时点可见性，两家示例不能代表行业成分、京沪区域盈利或购房Alpha。",
   f"\n历史时点审计修正 {sync['audited_historical_rows']} 条合并记录：保留原标记与原可见日，恢复实际采集时刻并禁止严格历史回测。缺口中的源标记计数可能包含镜像重复，不能当已核验历史样本。",
   f"\n同步公开融资税费规则 {sync['financing_policy_rows']} 条、历史发布证据 {sync['historical_release_rows']} 条；规则条数不是完整覆盖，历史可见性仍按逐条证据判断。",
   f"\n同步房屋属性来源版本 {sync['physical_attribute_rows']} 条、公共服务来源条目 {sync['services_rule_rows']} 条，其中年度地段地址 {sync['services_rows_by_type'].get('school_boundary',0)} 条、学位占用学校/校区名单 {sync['services_rows_by_type'].get('school_occupancy',0)} 条、招生政策规则 {sync['services_rows_by_type'].get('school_admission_policy',0)} 条。年度地址条目不是独立住房数；商业资料不等于现场核验，招生规则需逐门牌和年度匹配。",
   f"\n生成 {candidates.get('candidate_communities',0)} 个小区候选条目；名称不等于核验后的社区ID。",
   '\n| 优先级 | 数据 | 当前证据 | 下一步 |','|---|---|---|---|']
  if 'data/raw/paid/community_listing_2007_2023_national.csv' in current:
   lines.insert(3,'\n口径验收：全国社区月度挂牌汇总保留在文件盘点中，已排除出住房属性、流动性及历史准入缺口证据；其城市文本含广告页脚，不能作为京沪逐套住房覆盖。')
  # Keep evidence scope visible after an unchanged heartbeat refresh.
  recent_attempts=load(out/'attempts.json',{})
  domain_names={g['domain']:g['data'] for g in gaps}
  recent_lines=['\n最近补充记录（一次尝试的结果，不表示缺口已解决）：']
  for domain,attempt in sorted(recent_attempts.items(),key=lambda item:item[1].get('at',''),reverse=True)[:4]:
   recent_lines.append(f"\n- {attempt.get('at','')} · {domain_names.get(domain,domain)} · {attempt.get('outcome','')}：{attempt.get('note','')}")
  if recent_attempts:
   position=next(i for i,line in enumerate(lines) if line.startswith('\n| 优先级'))
   lines[position:position]=recent_lines
  for g in gaps: lines.append(f"| {g['priority']} | {g['data']} | {g['current_status']}；{g['evidence_sources']} 个来源 | {g['next_required']} |")
  lines+=['\n监控只读源数据，补充结果写入独立目录。历史挂牌不当成交，撤牌不当成交，计划不当开通。',
   '\n运行记录在 runs/，文件/表清单在 dataset_inventory.csv，任务队列在 supplement_tasks.csv。',
   '\n发现错误：'+(canonical(errors+sync['errors']) if errors or sync['errors'] else '无读取错误。')]
  atomic(out/'LATEST.md','\n'.join(lines)+'\n')
  return {k:result[k] for k in ('run_id','at','status','baseline','files','profiled_tables','changed_files','sync','candidates','errors')}

def record_attempt(root,domain,outcome,note):
 out=root/'data/monitor'; out.mkdir(parents=True,exist_ok=True)
 with (out/'attempts.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  attempts=load(out/'attempts.json',{}); attempts[domain]=dict(at=now(),outcome=outcome,note=note)
  write_json(out/'attempts.json',attempts)

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--root',type=Path,default=DEFAULT_ROOT)
 parser.add_argument('--once',action='store_true')
 parser.add_argument('--watch',action='store_true',help='Optional foreground loop; app heartbeat normally calls --once')
 parser.add_argument('--interval',type=int,default=3600)
 parser.add_argument('--workers',type=int,default=4)
 parser.add_argument('--record-attempt',metavar='DOMAIN')
 parser.add_argument('--outcome',choices=['success','partial','blocked'],default='partial')
 parser.add_argument('--note',default='')
 a=parser.parse_args(); root=a.root.expanduser().resolve()
 if not root.exists(): parser.error('Root directory does not exist')
 if a.interval<60: parser.error('Interval must be at least 60 seconds')
 if not 1<=a.workers<=8: parser.error('Workers must be between 1 and 8')
 if a.record_attempt: record_attempt(root,a.record_attempt,a.outcome,a.note); return
 while True:
  try: print(json.dumps(run(root,a.workers),ensure_ascii=False),flush=True)
  except Exception as e:
   print(json.dumps({'status':'failed','at':now(),'error':str(e)},ensure_ascii=False),flush=True)
   if not a.watch: raise
  if not a.watch: break
  time.sleep(a.interval)

if __name__=='__main__': main()
