#!/usr/bin/env python3
"""Conservative, source-preserving cleaning of independent synced tables.
Not a complete feature engineering pipeline or evidence of model eligibility.
"""
import csv, hashlib, json, re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[2]
NULLS={'null','none','nan','n/a','暂无数据','暂无','未知'}
NUMERIC={'area','rent_price','bedrooms','total_floors','build_year','longitude','latitude'}
INTEGER={'bedrooms','total_floors','build_year'}
BAD_YEAR={'板楼','塔楼','板塔结合'}

def clean_row(original):
 row=dict(original); changes={}; issues=[]
 for k,v in original.items():
  v='' if v is None else str(v)
  value=v.strip()
  if value.lower() in NULLS: value=''
  if k in NUMERIC and value:
   if k=='build_year' and value in BAD_YEAR:
    issues.append('build_year_contains_building_type'); value=''
   else:
    candidate=value.replace(',','')
    if k=='build_year': candidate=re.sub(r'年(?:建)?$','',candidate)
    try:
     n=Decimal(candidate)
     if not n.is_finite(): raise InvalidOperation
     if k in INTEGER and n!=n.to_integral_value(): raise InvalidOperation
     if k in {'area','rent_price','total_floors'} and n<=0: raise InvalidOperation
     if k=='bedrooms' and n<0: raise InvalidOperation
     if k=='build_year' and not 1800<=n<=datetime.now(ZoneInfo('Asia/Shanghai')).year:
      raise InvalidOperation
     if k=='longitude' and not -180<=n<=180: raise InvalidOperation
     if k=='latitude' and not -90<=n<=90: raise InvalidOperation
     value=format(n,'f').rstrip('0').rstrip('.') if '.' in format(n,'f') else format(n,'f')
    except (InvalidOperation,ValueError):
     issues.append('invalid_numeric:'+k);value=''
  if value!=v: changes[k]=v
  row[k]=value
 for k in ['available_at','observed_at','source_snapshot_at','published_at']:
  v=row.get(k,'')
  if not v: continue
  try:
   parsed=datetime.fromisoformat(v)
   if 'T' in v or re.search(r'\d{2}:\d{2}',v):
    if parsed.tzinfo is None: issues.append('timezone_unknown:'+k)
    else:
     value=parsed.astimezone(ZoneInfo('Asia/Shanghai')).isoformat()
     if value!=v: changes.setdefault(k,original[k]);row[k]=value
  except ValueError: issues.append('date_precision_or_format_review:'+k)
 if row.get('build_year_quality_flag'):issues.append('source_build_year_quarantined')
 if row.get('value_conflict') in {'1','1.0','true','True'}:issues.append('source_value_conflict')
 if row.get('ad_quality_flag'):issues.append('advertisement_requires_review')
 if row.get('source_evidence_integrity')!='sha256_verified':issues.append('source_integrity_not_verified')
 if row.get('longitude') and row.get('latitude') and not row.get('coordinate_system'):
  issues.append('coordinate_system_unknown')
 row['_clean_changes']=json.dumps(changes,ensure_ascii=False,sort_keys=True)
 row['_clean_issues']=json.dumps(sorted(set(issues)),ensure_ascii=False)
 return row

def run(root=ROOT):
 source=root/'data/monitor';out=root/'data/cleaned/daily';out.mkdir(parents=True,exist_ok=True)
 tables=[]
 for p in sorted(source.glob('synced_*.csv')):
  before=p.read_bytes(); digest=hashlib.sha256(before).hexdigest()
  with p.open(encoding='utf-8-sig',newline='') as f:
   reader=csv.DictReader(f);fields=reader.fieldnames; originals=list(reader)
  rows=[];seen={};groups=defaultdict(list)
  for i,original in enumerate(originals,2):
   row=clean_row(original)
   # Only exact whole input rows collapse; distinct versions and field conflicts remain.
   key=json.dumps(original,ensure_ascii=False,sort_keys=True)
   if key in seen:rows[seen[key]]['_source_csv_rows'].append(i);continue
   seen[key]=len(rows);row['_source_csv_rows']=[i];rows.append(row)
  identifier=next((k for k in ['service_record_id','event_id','release_id','rule_id','permit_id','station_order','source_listing_id','source_record_id','metric','community'] if k in (fields or [])),None)
  if identifier:
   keyfields=[k for k in ['city','source_id',identifier,'community','phase','year','period','reference_date','source_snapshot_at','observed_at','vintage'] if k in fields]
   for i,row in enumerate(rows):
    if not row.get('source_id') or not row.get(identifier):continue
    key=tuple(row.get(k,'') for k in keyfields);groups[key].append(i)
  conflict_groups=0
  for key,indices in groups.items():
   if len(indices)>1:
    conflict_groups+=1;group=hashlib.sha256(json.dumps(key,ensure_ascii=False).encode()).hexdigest()[:16]
    for i in indices:rows[i]['_same_source_key_variant_group']=group
  extra=['_clean_changes','_clean_issues','_source_csv_rows','_same_source_key_variant_group']
  tmp=out/(p.stem+'.tmp')
  with tmp.open('w',encoding='utf-8-sig',newline='') as f:
   w=csv.DictWriter(f,fieldnames=fields+extra);w.writeheader()
   for row in rows:
    row['_source_csv_rows']=json.dumps(row['_source_csv_rows']);w.writerow(row)
  tmp.replace(out/p.name)
  assert hashlib.sha256(p.read_bytes()).hexdigest()==digest,'Source changed during cleaning'
  tables.append(dict(table=p.name,source_file=p.relative_to(root).as_posix(),source_sha256=digest,input_rows=len(originals),output_rows=len(rows),exact_duplicates_removed=len(originals)-len(rows),changed_rows=sum(r['_clean_changes']!='{}' for r in rows),review_rows=sum(r['_clean_issues']!='[]' for r in rows),same_source_key_variant_groups=conflict_groups,clean_file=(out/p.name).relative_to(root).as_posix(),clean_sha256=hashlib.sha256((out/p.name).read_bytes()).hexdigest()))
 report=dict(at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),status='ok',tables=tables,limitations='Only independent synced tables cleaned. No cross-platform physical identity merge, missing-value imputation, unit conversion, current-status inference, or historical eligibility promotion. Original raw files and other workflow databases untouched. Review flags and missing business evidence require model-specific admission.')
 (out/'QUALITY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 lines=['# 每日数据清洗','',f"检查时间：{report['at']}",'','来源及原库保留；只删除整行完全相同的重复记录。不同版本和同键属性差异保留并分组。数值、空值和带时区时间统一格式；无法解析的字段置空并保留原值。缺失值不补零，数量不证明身份或模型可用。','', '| 数据表 | 原行数 | 清洗后 | 完全重复删除 | 字段变化行 | 待核验行 |','|---|---:|---:|---:|---:|---:|']
 lines += [f"| {t['table']} | {t['input_rows']} | {t['output_rows']} | {t['exact_duplicates_removed']} | {t['changed_rows']} | {t['review_rows']} |" for t in tables]
 lines += ['','待核验包含未通过来源校验、异常广告、来源数值冲突及字段解析问题，不代表这些行全部不可用于所有研究。坐标、真实身份、费用口径、历史版本等业务缺口仍需逐因子验收。','', '逐表来源/输出SHA、重复数和版本分组数见QUALITY.json。']
 (out/'LATEST.md').write_text('\n'.join(lines)+'\n')
 # Refresh the read-only project navigator after the cleaned inputs are saved.
 import importlib.util
 organizer_path=Path(__file__).with_name('organize_project.py')
 spec=importlib.util.spec_from_file_location('house_project_organizer',organizer_path)
 organizer=importlib.util.module_from_spec(spec);spec.loader.exec_module(organizer)
 report['organization']=organizer.run(root)
 return report

if __name__=='__main__':
 import argparse
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=ROOT);args=parser.parse_args()
 r=run(args.root);print(json.dumps({'status':r['status'],'tables':len(r['tables']),'input_rows':sum(t['input_rows'] for t in r['tables']),'output_rows':sum(t['output_rows'] for t in r['tables']),'changed_rows':sum(t['changed_rows'] for t in r['tables']),'review_rows':sum(t['review_rows'] for t in r['tables']),'organization':r.get('organization',{})},ensure_ascii=False))
