from pathlib import Path
import csv,json,hashlib,re,datetime,collections,shutil
ROOT=Path(__file__).resolve().parents[4]  # project-relative from analysis/monitor_v1/audits/date/script
D=ROOT/'data/supplement/rolling/liquidity/retained_anjuke_nonprice_20261021'
D.mkdir(parents=True,exist_ok=True);(D/'clean').mkdir(exist_ok=True)
A=ROOT/'analysis/monitor_v1/audits/2026-10-21-daily';A.mkdir(parents=True,exist_ok=True)
source=ROOT/'data/raw/kaggle/sh_anjuke_2024_listing.csv';source_before=(source.stat().st_size,source.stat().st_mtime_ns)
source_sha=hashlib.sha256(source.read_bytes()).hexdigest();sid='retained_sh_anjuke_nonprice_'+source_sha[:16]
at=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat()
with (ROOT/'data/monitor/community_candidates.csv').open(encoding='utf-8-sig') as h:names={r['community'] for r in csv.DictReader(h) if r['city']=='sh'}
rows=[];scanned=0;matched=collections.Counter()
def area(v):
 m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*㎡\s*',v);return m[1] if m else ''
def year(v):
 m=re.fullmatch(r'\s*(\d{4})年建造\s*',v);return m[1] if m else ''
with source.open(encoding='utf-8-sig') as h:
 for line,r in enumerate(csv.DictReader(h),2):
  scanned+=1
  if r.get('小区') not in names:continue
  matched[r['小区']]+=1
  details=[r.get('详情'+str(i),'').strip() for i in range(1,6)]
  affirmative='有电梯' in details;negative='无电梯' in details
  elevator='有' if affirmative and not negative else ('无' if negative and not affirmative else '')
  rows.append(dict(city='sh',community=r['小区'],district=r.get('区',''),bizcircle=r.get('街道',''),source_listing_id=r.get('_id',''),source_row_number=line,source_id=sid,provider='anjuke_reported_retained_export_unverified',listing_type='historical_listing_reported_unverified',source_url=r.get('标题链接',''),source_file=source.relative_to(ROOT).as_posix(),source_snapshot_at=at,source_snapshot_basis='current_local_CSV_observation_not_live_listing_or_historical_date',available_at=at,vintage='2026-10-21_local_retained_export',historical_release_verified=0,strict_pit_eligible=0,physical_identity_verified=0,community_identity_verified=0,current_availability_verified=0,transaction_label_verified=0,record_original_page_obtained=0,original_file_obtained=0,is_excerpt=0,retrieval_method='readonly_local_retained_CSV_extract_not_original_ad_page',candidate_match_status='exact_candidate_name_only_not_identity',area=area(r.get('总面积','')),area_as_reported=r.get('总面积',''),area_definition='source reports square metres; construction vs usable area unverified',bedrooms=r.get('居室数',''),halls_as_reported=r.get('厅堂数',''),bathrooms_as_reported=r.get('卫生间数',''),orientation=r.get('朝向',''),floor_info=r.get('楼层位置',''),build_year=year(r.get('建造年份','')),build_year_as_reported=r.get('建造年份',''),fitment=r.get('装修',''),elevator=elevator,elevator_evidence_as_reported=';'.join(x for x in details if x in {'有电梯','无电梯'}),property_fee_as_reported=r.get('物业费用',''),house_use_as_reported=r.get('物业类型',''),transaction_right_as_reported=r.get('产权性质',''),tenure_as_reported=r.get('产权年限',''),ownership_age_as_reported=r.get('房本年限',''),community_households_as_reported=r.get('小区户数',''),greening_rate_as_reported=r.get('绿化率',''),coordinate_system='',spatial_join_ready=0,model_eligible=0,needs_business_review=1,ad_quality_flag='retained_advertisement_original_and_history_unverified',evidence_locator='CSV source row '+str(line)+'; exact Chinese column names; year and area parsed only for explicit units',definition='Retained export nonprice attributes only; source bytes verified, platform provenance and historical version unverified; not independent homes, completed sales, or current stock'))
assert source_before==(source.stat().st_size,source.stat().st_mtime_ns)
f=D/'clean/listing_nonprice_observations.csv'
with f.open('w',encoding='utf-8-sig',newline='') as h:w=csv.DictWriter(h,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
validation=dict(at=at,source_file=source.relative_to(ROOT).as_posix(),source_sha256=source_sha,source_data_rows=scanned,candidate_rows=len(rows),candidate_exact_names=len(matched),matched_names=dict(matched),elevator_explicit_yes=sum(r['elevator']=='有' for r in rows),elevator_explicit_no=sum(r['elevator']=='无' for r in rows),elevator_unknown=sum(r['elevator']=='' for r in rows),source_unmodified=True,no_price_columns=True,identity_history_spatial_model_eligible_promoted=False,definition='No row deduplication or cross-export/physical identity merge; source row number preserves record versions; explicit year/area unit parsing only')
(D/'VALIDATION.json').write_text(json.dumps(validation,ensure_ascii=False,indent=2)+'\n')
(D/'README.md').write_text('''# 已存安居客导出非价格字段提取 2026-10-21

只读原始 sh_anjuke_2024_listing.csv，按上海候选名称精确匹配，保留源行号、原URL及原值；不读取或输出价格。area只解析明确㎡单位，建年只解析明确年建造格式；所有原值另存。电梯只采原始详情列精确“有电梯/无电梯”，不从空白、标签未出现或清洗表False推断无电梯。费用保留完整原字符串与单位，不填净租金或维护成本。

不合并其他clean/规范化导出，也不跨来源按广告ID推断住房。源文件名2024不证明采集/发布日；source_snapshot_at/available_at是本次本地读取，不是历史挂牌或原文首次可见。未取得原广告页面，不作当前在售、成交、身份、空间或历史模型准入。全部记录标记原件和历史待核验，禁止作为已验证模型样本。候选名称命中不证明小区身份。

原件SHA、完整扫描和候选数量见VALIDATION.json；可复现脚本在analysis/monitor_v1/audits/2026-10-21-daily/extract_retained_anjuke_nonprice.py。原库与其他工作流文件未修改。
''')
script=A/'extract_retained_anjuke_nonprice.py'
if Path(__file__).resolve()!=script.resolve():shutil.copyfile(__file__,script)
files=[source,f,D/'VALIDATION.json',D/'README.md',script]
manifest=[]
for p in files:manifest.append(dict(source_id=sid,source_url='local retained export; row advertisement URLs preserved, original pages not obtained',local_file=p.relative_to(ROOT).as_posix(),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),available_at=at,historical_release_verified=0,strict_pit_eligible=0,physical_identity_verified=0,original_file_obtained=0,role='raw_retained_export_or_documented_derivative'))
with (D/'SOURCE_MANIFEST.csv').open('w',encoding='utf-8-sig',newline='') as h:w=csv.DictWriter(h,fieldnames=list(manifest[0]));w.writeheader();w.writerows(manifest)
print(json.dumps({k:validation[k] for k in ['candidate_rows','candidate_exact_names','elevator_explicit_yes','elevator_explicit_no','elevator_unknown','source_sha256']},ensure_ascii=False))
