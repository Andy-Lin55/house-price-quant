"""Read retained Shanghai workbook; extract candidate-name nonprice evidence only."""
import csv, json, hashlib, re
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter
from openpyxl import load_workbook
ROOT=Path(__file__).resolve().parents[2]
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def collect():
 source=ROOT/'data/raw/paid/sh_transaction_2011_2022_lianjia.xlsx'
 if not source.exists():return {'status':'source_missing'}
 candidates=ROOT/'data/monitor/community_candidates.csv'
 names={r['community'].strip() for r in csv.DictReader(candidates.open(encoding='utf-8-sig')) if r['city']=='sh' and r['community'].strip()}
 sha=digest(source);scope_sha=hashlib.sha256(json.dumps(sorted(names),ensure_ascii=False).encode()).hexdigest()
 out=ROOT/'data/supplement/rolling/liquidity/retained_transaction_nonprice';state=out/'STATE.json'
 if state.exists():
  old=json.loads(state.read_text())
  if (out/'clean/listing_nonprice_observations.csv').exists() and old.get('source_sha256')==sha and old.get('scope_sha256')==scope_sha:return {'status':'unchanged','candidate_rows':old['candidate_rows']}
 out.mkdir(parents=True,exist_ok=True);(out/'clean').mkdir(exist_ok=True);at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat();sid='retained_sh_tx_nonprice_'+sha[:16];before=source.stat()
 mapping={'区域':'district','商圈':'bizcircle','小区':'community','经度':'longitude','纬度':'latitude','挂牌时间':'first_listing_at_as_reported','成交日期':'historical_transaction_date_as_reported','成交周期（天）':'days_on_market_as_reported','调价（次）':'repricing_count_as_reported','带看（次）':'view_count_as_reported','关注（人）':'follow_count_as_reported','浏览（次）':'browse_count_as_reported','房屋户型':'layout','所在楼层':'floor_info','建筑面积（㎡）':'area','户型结构':'layout_structure_as_reported','套内面积（㎡）':'interior_area_as_reported','建筑类型':'building_type_as_reported','房屋朝向':'orientation','建成年代':'build_year','装修情况':'fitment','建筑结构':'building_structure_as_reported','供暖方式':'heating_as_reported','梯户比例':'ladder_households','产权年限':'tenure_as_reported','配备电梯':'elevator','交易权属':'transaction_right','房屋用途':'house_use_as_reported','房屋年限':'ownership_age_as_reported','房权所属':'property_ownership_as_reported'}
 wb=load_workbook(source,read_only=True,data_only=True);s=wb['上海'];it=s.iter_rows(values_only=True);next(it);header=next(it);assert len(header)==34 and {'链家编号','小区','建筑面积（㎡）'}<=set(header)
 base={'city':'sh','provider':'lianjia_as_reported_by_unverified_workbook','listing_type':'historical_transaction_reported_unverified','source_id':sid,'source_file':str(source.relative_to(ROOT)),'source_sheet':'上海','source_snapshot_at':at,'source_snapshot_basis':'current_local_workbook_observation_not_live_listing','available_at':at,'vintage':at,'coordinate_system':'','coord_crs':'','spatial_join_ready':'0','physical_identity_verified':'0','historical_release_verified':'0','strict_pit_eligible':'0','transaction_label_verified':'0','sale_status':'historical_workbook_claim_only_not_verified','source_url':'','record_original_page_obtained':'0','observation_basis':'retained_workbook_exact_candidate_name_filter_not_verified_identity','candidate_match_status':'name_exact_only','area_definition':'建筑面积（㎡）按源列标签；未核产权或测绘','definition':'仅提取已存成交表的非价格原值；采集来源、成交证据、首挂定义及坐标系尚未核验'}
 fields=list(base)+['source_row_number','source_listing_id','bedrooms']+list(mapping.values());count=0;scanned=0;matched=Counter();id_counts=Counter();nonempty=Counter();dates=[]
 target=out/'clean/listing_nonprice_observations.csv'
 with target.open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
  for n,values in enumerate(it,3):
   scanned+=1;raw=dict(zip(header,values));name=str(raw.get('小区') or '').strip()
   if name not in names:continue
   row={**base,'source_row_number':n,'source_listing_id':str(raw.get('链家编号') or ''),'bedrooms':''}
   for src,dst in mapping.items():row[dst]='' if raw.get(src) is None else str(raw[src])
   m=re.match(r'(\d+)室',row['layout']);row['bedrooms']=m[1] if m else ''
   writer.writerow(row);count+=1;matched[name]+=1;id_counts[row['source_listing_id']]+=1
   for k in ['area','build_year','elevator','floor_info','longitude','latitude']:nonempty[k]+=bool(row[k])
   if row['historical_transaction_date_as_reported']:dates.append(row['historical_transaction_date_as_reported'])
 wb.close();assert source.stat().st_size==before.st_size and source.stat().st_mtime_ns==before.st_mtime_ns
 qa={'source_sha256':sha,'scope_sha256':scope_sha,'available_at':at,'scanned_data_rows':scanned,'candidate_rows':count,'candidate_name_count':len(matched),'matched_names':dict(matched),'nonempty_as_reported':dict(nonempty),'repeat_platform_id_groups':sum(v>1 for k,v in id_counts.items() if k),'reported_date_min':min(dates) if dates else '', 'reported_date_max':max(dates) if dates else '', 'no_price_columns':True,'historical_or_physical_admission_promoted':False,'source_unmodified':True,'candidate_rows_not_independent_homes':True}
 (out/'VALIDATION.json').write_text(json.dumps(qa,ensure_ascii=False,indent=2));state.write_text(json.dumps(qa,ensure_ascii=False,indent=2))
 (out/'README.md').write_text(f'# 已存上海历史成交表非价格属性提取\n\n只读原Workbook全表{scanned}行，按既有上海候选小区名称精确筛选{count}行、{len(matched)}个名称；同名不证明相同小区或物理住房。保留源行号、字段原值和文件SHA，不输出挂牌价或成交价。\n\nsource_snapshot_at/available_at是本次本地Workbook观察时间，不是历史网页采集日、首挂日或签约证据。成交日、周期、调价、带看和楼层建年等均为导出表报告值；当前有效/成交标签/历史版本/身份准入保持未核验。坐标系空，不能按数字猜测或用于通勤。原页面和提供方来源凭证尚未取得。候选样本非随机，不用此行数证明Alpha或覆盖全国。原件不修改。\n')
 manifest=[{'source_id':sid,'source_url':'','local_file':str(source.relative_to(ROOT)),'sha256':sha,'available_at':at,'artifact_role':'retained_workbook_origin_unverified'}]
 for p in [target,out/'VALIDATION.json',out/'README.md']:
  manifest.append({'source_id':sid,'source_url':'','local_file':str(p.relative_to(ROOT)),'sha256':digest(p),'available_at':at,'artifact_role':'nonprice_derived_evidence'})
 with (out/'SOURCE_MANIFEST.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(manifest[0]));w.writeheader();w.writerows(manifest)
 return qa
if __name__=='__main__':print(json.dumps(collect(),ensure_ascii=False))
