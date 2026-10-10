#!/usr/bin/env python3
"""Build a read-only audit of house.db and an independent, versioned supplement.
Inputs: retained official pages/XLS and existing raw files. No crawler, house.db,
or prior documentation is modified. Python: pandas, xlrd, BeautifulSoup.
Yearbook revisions are deliberately kept separate from original bulletin vintages.
"""
from pathlib import Path
from datetime import datetime, timedelta
import argparse, csv, hashlib, html, json, re, sqlite3
import pandas as pd
from bs4 import BeautifulSoup

P = argparse.ArgumentParser()
P.add_argument('--root', type=Path, required=True)
P.add_argument('--date', default='2026-10-10')
P.add_argument('--template', type=Path)
A = P.parse_args()
ROOT, DAY = A.root.resolve(), A.date
OUT = ROOT/'data'/'supplement'/DAY
RAW, CLEAN = OUT/'source_pages', OUT/'clean'
CLEAN.mkdir(parents=True, exist_ok=True)
REPORT = ROOT/'analysis'/'supplement_v1'
REPORT.mkdir(parents=True, exist_ok=True)
NOW = datetime.now().astimezone().isoformat()
sources = []

def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save_csv(name, rows):
    d = pd.DataFrame(rows)
    p = CLEAN/(name+'.csv')
    d.to_csv(p, index=False, encoding='utf-8-sig')
    return d
def connector(name):
    p = RAW/('connector_'+name+'.json')
    if not p.exists(): return ''
    x = json.loads(p.read_text())
    return '\n'.join(c.get('text','') for c in x.get('content',[]) if c.get('type')=='text')
def lines(name):
    return [(int(n), t) for n,t in re.findall(r'^L(\d+):\s*(.*)$', connector(name), re.M)]
def compact(t): return re.sub(r'\s+', '', str(t))
def number(t): return float(re.sub(r'[\s,\u3000]', '', str(t)))
def evidence_source(sid, p, url, published='', definition=''):
    sources.append(dict(source_id=sid, source_url=url, published_at=published,
        available_at=(str(pd.Timestamp(published).date()+timedelta(days=1)) if published else DAY),
        availability_rule='next_calendar_day_after_page_date' if published else 'retrieval_date_only',
        retrieved_at=datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(),
        local_file=str(p.relative_to(ROOT)), sha256=digest(p),
        definition=definition, fetch_status='retained'))

# Official bulletin panel: only numbers actually present in retained text.
city_rows=[]
for city in ['sh','bj']:
    for year in range(2020,2026):
        name = 'annual2025' if city=='sh' and year==2025 else f'{city}_{year}'
        ls = dict(lines(name))
        ls.update(dict(lines(f'{city}_{year}_tail')))
        text = '\n'.join(ls.values())
        if not text: continue
        dt = re.search(r'(?:日期：\s*|上海市统计局[^\n]*?)(20\d{2}-\d{2}-\d{2})', text)
        if not dt: raise ValueError(f'Missing bulletin publication date: {city} {year}')
        published = dt[1]
        src = f'{city}_bulletin_{year}'
        url = re.search(r'https?://[^\s)\"]+', connector(name))[0]
        evidence_source(src, RAW/('connector_'+name+'.json'), url, published,
            'Original bulletin vintage; GDP level at current prices, reported growth at comparable prices')
        tail=RAW/('connector_'+f'{city}_{year}_tail'+'.json')
        if tail.exists():
            sources[-1]['additional_local_file']=str(tail.relative_to(ROOT))
            sources[-1]['additional_sha256']=digest(tail)
        available = str(pd.Timestamp(published).date()+timedelta(days=1))
        def add(metric,value,unit,line,definition,reference_date=None):
            city_rows.append(dict(city=city, year=year, metric=metric, value=float(value),unit=unit,
                reference_date=reference_date or f'{year}-12-31', published_at=published,available_at=available,
                source_id=src,source_url=url,evidence_line=line,vintage='original_bulletin',
                definition=definition, historical_release_verified=1))
        for n,t in sorted(ls.items()):
            s=compact(t)
            # Different GDP level vintages must never be used to calculate cross-vintage growth.
            m=re.search(r'(?:地区生产总值|上海市生产总值)(?:\[\d+\]|（GDP）|\(GDP\))*([\d.]+)亿元',s)
            if m:
                add('gdp_current_price',m[1],'亿元',n,'当年价格；不同公报可能存在经济普查修订')
                g=re.search(r'比上年(增长|下降)([\d.]+)%',s)
                if g:add('gdp_real_yoy',float(g[2])*(-1 if g[1]=='下降' else 1),'%',n,'公报公布的可比价格增速，不由跨版本GDP计算')
            m=re.search(r'全市常住人口(?:\[\d+\])?(?:为)?([\d.]+)万人',s)
            if m:
                add('resident_population',m[1],'万人',n,'公报常住人口口径；不等于人口流入',f'{year}-11-01' if city=='bj' and year==2025 else None)
            m=re.search(r'(?:全年)?全市居民人均可支配收入(?:为)?([\d.]+)元',s)
            if m:add('disposable_income_all_residents',m[1],'元/人/年',n,'全体居民抽样调查；不等于潜在购房家庭收入')
            m=re.search(r'城镇(?:常住)?居民人均可支配收入(?:为)?([\d.]+)元',s)
            if m:add('disposable_income_urban',m[1],'元/人/年',n,'城镇居民抽样调查')
            m=re.search(r'(?:城镇)?新增就业岗位([\d.]+)万个',s)
            if m:add('new_urban_jobs_positions',m[1],'万个',n,'岗位流量，与新增就业人数分开')
            m=re.search(r'城镇新增就业(?:人数)?([\d.]+)万人',s)
            if m:add('new_urban_employment_people',m[1],'万人',n,'新增就业人数流量，不是就业存量')
            m=re.search(r'城镇调查失业率(?:全年)?(?:平均值为|平均为|均值为)([\d.]+)%',s)
            if m:add('surveyed_unemployment_annual_mean',m[1],'%',n,'年度平均；不混入季末或上界数值')
            if '房地产开发投资' in s:
                g=re.search(r'房地产开发投资(?:额)?比上年(增长|下降)([\d.]+)%',s)
                if g:add('real_estate_development_investment_yoy',float(g[2])*(-1 if g[1]=='下降' else 1),'%',n,'全部房地产开发投资，不仅住宅')
                for metric,pat in [
                    ('developer_floor_area_under_construction',r'(?:商品房|全市房屋)施工面积([\d.]+)万平方米'),
                    ('developer_floor_area_completed',r'(?:全年房屋)?竣工面积([\d.]+)万平方米'),
                    ('developer_floor_area_new_started',r'本年新开工面积([\d.]+)万平方米'),
                    ('new_commodity_property_sales_area',r'(?:新建)?商品房销售面积([\d.]+)万平方米'),
                    ('new_commodity_residential_sales_area',r'住宅销售面积([\d.]+)万平方米'),
                    ('existing_property_registration_area',r'(?:二手)?存量房买卖登记面积([\d.]+)万平方米'),
                    ('existing_property_online_contract_area',r'二手房交易网签面积(?:\[\d+\])?([\d.]+)万平方米')]:
                    m=re.search(pat,s)
                    if m:add(metric,m[1],'万平方米',n,'保留原口径：登记/网签、住宅/全部商品房不能混用')
                for metric,pat in [('new_commodity_property_sales_amount',r'商品房销售额([\d.]+)亿元'),('new_commodity_residential_sales_amount',r'住宅销售额([\d.]+)亿元')]:
                    m=re.search(pat,s)
                    if m:add(metric,m[1],'亿元',n,'新房交易金额；不能推导二手房可成交价格')
city = save_csv('city_annual_original_vintages',city_rows)
assert not city.duplicated(['city','year','metric','vintage']).any()

# Beijing original XLS: historical numbers are a revised 2025 yearbook vintage.
district_rows=[]
def dr(city, district,year,metric,value,unit,src,url,cell,definition):
    district_rows.append(dict(city=city,district=district,year=year,metric=metric,value=float(value),unit=unit,
        source_id=src,source_url=url,evidence_cell=cell,vintage='2025_yearbook',published_at='',
        available_at=DAY,historical_release_verified=0,definition=definition,
        geo_scope='city_total' if district=='全市' else ('economic_zone' if '开发区' in district else 'administrative_district')))
for code,metric,unit,definition in [
    ('2-01','resident_population','万人','2015–2019按两次人口普查修订；2020普查推算；其后年度抽样；不是净流入'),
    ('2-02','nonlocal_resident_population','万人','外来常住人口存量；其增减不是净迁移，落户会改变分类'),
    ('2-04','gdp_current_price','亿元','历史GDP按五经普修订；各区扣除市一级核算部分，区合计不等于全市'),
    ('2-13','disposable_income_all_residents','元/人/年','居民抽样调查，XLS储存值；历史版本发布日未回补')]:
    p=RAW/f'bj_{code}.xls'
    if not p.exists():continue
    d=pd.read_excel(p,header=None)
    url=f'http://hgk.tjj.beijing.gov.cn/2025qynj/qynj/zk/html/{code}.xls'
    src='bj_yearbook2025_'+code
    evidence_source(src,p,url,definition=definition)
    for i in range(3,len(d)):
        district=compact(d.iloc[i,0])
        if district!='全市' and not re.fullmatch(r'.+区',district):continue
        for j in range(1,11):
            v=pd.to_numeric(d.iloc[i,j],errors='coerce')
            if pd.notna(v):dr('bj',district,2014+j,metric,v,unit,src,url,f'R{i+1}C{j+1}',definition)
for code,spec in [
    ('3-07',[(1,'nonprivate_unit_employment','人'),(2,'nonprivate_unit_wage_total','亿元'),(3,'nonprivate_unit_average_wage','元/年')]),
    ('3-15',[(1,'developer_floor_area_under_construction','万平方米'),(4,'developer_floor_area_completed','万平方米'),(7,'new_commodity_property_sales_area','万平方米'),(10,'new_commodity_residential_sales_area','万平方米')])]:
    p=RAW/f'bj_{code}.xls'
    if not p.exists():continue
    d=pd.read_excel(p,header=None);src='bj_yearbook2025_'+code
    url=f'http://hgk.tjj.beijing.gov.cn/2025qynj/qynj/zk/html/{code}.xls'
    definition='非私营单位统计，不代表全部就业' if code=='3-07' else '销售包含期现房；原表同时给出2023修订值与2024数据'
    evidence_source(src,p,url,definition=definition)
    for i in range(3 if code=='3-07' else 5,len(d)):
        district=compact(d.iloc[i,0])
        if district!='全市' and not re.fullmatch(r'.+区',district):continue
        for j,metric,unit in spec:
            for col,year in ([(j,2024)] if code=='3-07' else [(j,2024),(j+1,2023)]):
                v=pd.to_numeric(d.iloc[i,col],errors='coerce')
                if pd.notna(v):dr('bj',district,year,metric,v,unit,src,url,f'R{i+1}C{col+1}',definition)
for name,code,spec in [
    ('sh_district_pop2024_direct','C0202',[(1,'land_area','平方公里'),(2,'resident_population','万人'),(3,'nonlocal_resident_population','万人'),(4,'population_density','人/平方公里')]),
    ('sh_housing_stock2024_direct','C1005',[(1,'building_stock_all','万平方米'),(2,'building_stock_residential','万平方米'),(3,'building_stock_nonresidential','万平方米')])]:
    src='sh_yearbook2025_'+code;url=f'https://tjj.sh.gov.cn/tjnj/2025tjnj/{code}.htm'
    evidence_source(src,RAW/('connector_'+name+'.json'),url,definition='2024年截面，年鉴具体发布日未证实，仅按采集日可见')
    for n,t in lines(name):
        cells=[compact(q) for q in t.split('|')]
        if len(cells)!=len(spec)+1:continue
        district=cells[0]
        if district in ['全市','总计']:district='全市'
        elif not district.endswith('区'):continue
        try:
            values={j:number(cells[j]) for j,_,_ in spec}
        except ValueError:
            continue
        for j,metric,unit in spec:
            dr('sh',district,2024,metric,values[j],unit,src,url,f'L{n}',
                '住房存量不是待售库存；人口密度不是小区拥挤度')
district=save_csv('district_fundamentals_latest_vintage',district_rows)
assert not district.duplicated(['city','district','year','metric','vintage']).any()

# Existing 70-city files: keep only documented indices; never export the synthetic
# “actual house price” column. A changed third-column definition is not a fixed index.
price=[]
for p in sorted((ROOT/'data/macro/raw_70city').glob('*.csv')):
    d=pd.read_csv(p);month=p.stem[:4]+'-'+p.stem[4:6]
    cols=list(d.columns);third=cols[3]
    for _,r in d.iterrows():
        price.append(dict(month=month,city=r.iloc[0],segment='secondhand_residential',mom_index=r.iloc[1],
            yoy_index=r.iloc[2],fixed_2020_index=r.iloc[3] if '定基' in third else None,
            ytd_average_yoy_index=r.iloc[3] if '平均' in third else None,
            raw_third_column=third,source_file=str(p.relative_to(ROOT)),source_sha256=digest(p),
            published_at='2025-07-15' if month=='2025-06' else '',
            available_at='2025-07-16' if month=='2025-06' else DAY,
            historical_release_verified=int(month=='2025-06'),
            source_url='https://www.stats.gov.cn/sj/zxfb/202507/t20250715_1960403.html' if month=='2025-06' else '',
            source_status='official_all_city_crosscheck' if month=='2025-06' else 'existing_file_not_reverified'))
prices=save_csv('secondhand_70city_monthly',price)
assert not prices.duplicated(['month','city']).any()
counts=prices.groupby('month').city.nunique()
assert (counts==70).all(), counts.to_dict()
# Independent official June 2025 table cross-check for all 70 cities.
expected={};inside=False
for n,t in lines('nbs_202506'):
    if '表2：' in t:inside=True;continue
    if inside and '表3：' in t:break
    if not inside or '|' not in t:continue
    cells=[compact(q) for q in t.split('|')]
    if len(cells)==8:
        for j in [0,4]:
            try:expected[cells[j]]=(float(cells[j+1]),float(cells[j+2]),float(cells[j+3]))
            except ValueError:pass
assert len(expected)==70, len(expected)
for _,r in prices[prices.month=='2025-06'].iterrows():
    assert tuple(round(float(x),4) for x in [r.mom_index,r.yoy_index,r.ytd_average_yoy_index])==expected[compact(r.city)]

# Planning inventory: annual work-plan statuses are targets, including “建成”.
projects=[]
def project(city,pid,name,status,date,url,src,line,kind='annual_plan',actual='',scope=''):
    projects.append(dict(city=city,project_id=pid,name=name,status=status,record_type=kind,
        published_at=date,available_at=str(pd.Timestamp(date).date()+timedelta(days=1)),
        effective_date=actual,geographic_scope=scope,longitude=None,latitude=None,
        source_id=src,source_url=url,evidence_line=line,
        historic_first_announcement_at='',spatial_join_ready=0))
url='https://www.shanghai.gov.cn/nw48306/20260226/81f6559887674c8bb40402a4f1428953.html'
for n,t in lines('sh_projects_2026'):
    cells=[q.strip() for q in t.split('|')]
    if len(cells)==3 and cells[0].isdigit():
        project('sh','SH2026-'+cells[0],cells[1],cells[2],'2026-02-26',url,'sh_projects_2026',n)
assert len(projects)==184
# Beijing targeted metro construction list, not all 300 projects.
url='https://www.beijing.gov.cn/ywdt/gzdt/202602/t20260203_4486789.html'
bj_names=['亦庄线增站','15号线增站','19号线二期北延及支线','亦庄线-5号线、10号线联络线','12号线剩余段','22号线北京段','13号线扩能提升','3号线一期剩余段','1号线支线','M101线一期','28号线','大兴机场线北延','首都机场线望京南站']
for i,name in enumerate(bj_names):
    project('bj',f'BJ2026-{i+1}',name,'年度计划新建' if i<3 else '年度计划在建','2026-02-03',url,'bj_projects_2026',35 if i<2 else 37 if i==2 else 38)
url='https://zdb.beijing.gov.cn/zfxxgk/zfxxgkzl/fdzdgknr/ghxx/202608/t20260812_4820199.html'
for pid,name,status,line in [('M101','M101线一期','车站主体13%；区间5%；停车场15%',10),('L22','22号线红庙至平谷','车站封顶及区间贯通；安装装修65%',11),('SUB','市郊铁路副中心线北京西至良乡','已建成通车；具体开通日未回补',10),('L17WX','17号线望京西站','已建成开通；具体开通日未回补',14),('NE','市郊铁路东北环线','北段路基3%、桥涵3%；南段施工',15)]:
    project('bj','BJQ2-'+pid,name,status,'2026-08-12',url,'bj_progress_2026q2',line,'observed_progress')
url='https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202512/t20251228_4370895.html'
for pid,name,scope in [('17','17号线中段','工人体育场—十里河；广渠门外暂缓开通'),('18','18号线','马连洼—天通苑东'),('6','6号线南延','潞城—潞阳')]:
    project('bj','BJOPEN-'+pid,name,'开通试运营','2025-12-28',url,'bj_metro_open_20251227',20,'observed_opening','2025-12-27',scope)
# Shanghai source is pre-opening announcement: not independent confirmation of opening.
project('sh','SHAIRPORT2024','市域机场线','公告计划2024-12-27初期运营','2024-12-26',
    'https://www.shanghai.gov.cn/nw4411/20241226/b9c60b9318d4407f853ad524d974bad6.html','sh_airport_open_20241227',8,'opening_announcement','','虹桥2号航站楼—浦东1号2号航站楼')
planning=save_csv('planning_events',projects)
for sid,url,date,definition in [
    ('sh_projects_2026','https://www.shanghai.gov.cn/nw48306/20260226/81f6559887674c8bb40402a4f1428953.html','2026-02-26','年度计划；发布日期由官方URL与公开检索元数据核验，不等于首次公告日'),
    ('bj_projects_2026','https://www.beijing.gov.cn/ywdt/gzdt/202602/t20260203_4486789.html','2026-02-03','市政府门户转载北京日报：年度交通计划'),
    ('bj_progress_2026q2','https://zdb.beijing.gov.cn/zfxxgk/zfxxgkzl/fdzdgknr/ghxx/202608/t20260812_4820199.html','2026-08-12','重大项目办：二季度实际进展；仅本次发布时点可见'),
    ('bj_metro_open_20251227','https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202512/t20251228_4370895.html','2025-12-28','市政府门户转载北京日报：开通后事实记录'),
    ('sh_airport_open_20241227','https://www.shanghai.gov.cn/nw4411/20241226/b9c60b9318d4407f853ad524d974bad6.html','2024-12-26','市政府门户转载解放日报：开通前公告，需事后确认'),
    ('m1_definition_2025','https://jrj.sh.gov.cn/SCDT197/20241203/e2d0d7d348ab4aaaa2fde9a976d3ae17.html','2024-12-03','央行M1新定义，2024回溯修订在2025首次公布'),
    ('nbs_202506','https://www.stats.gov.cn/sj/zxfb/202507/t20250715_1960403.html','2025-07-15','官方二手住宅表2；对70城210项数值独立核验')]:
    evidence_source(sid,RAW/('connector_'+sid+'.json'),url,date,definition)

# One consistent read transaction for all active database figures.
con=sqlite3.connect((ROOT/'db/house.db').as_uri()+'?mode=ro',uri=True)
con.execute('PRAGMA query_only=ON');con.execute('BEGIN')
tables=[r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
audit={'as_of':NOW,'main_db_quick_check':con.execute('PRAGMA quick_check').fetchone()[0],
       'main_db_rows':{t:con.execute('SELECT COUNT(*) FROM '+t).fetchone()[0] for t in tables}}
macro=pd.read_sql_query('SELECT * FROM fact_macro_panel',con)
land=pd.read_sql_query('SELECT * FROM fact_land_auction',con)
listing=pd.read_sql_query('SELECT * FROM fact_listing_snapshot',con)
rent=pd.read_sql_query('SELECT * FROM fact_rent_snapshot',con)
con.rollback();con.close()
audit['listing_city_counts']=listing.groupby('city').size().to_dict()
audit['listing_snapshot_dates']=sorted(listing.snapshot_date.unique().tolist())
audit['rent_city_counts']=rent.groupby('city').size().to_dict()
audit['listing_missing_coords']=int((listing.longitude.isna()|listing.latitude.isna()).sum())
audit['macro_fields']=[dict(field=c,non_null=int(macro[c].notna().sum()),
    min_month=macro.loc[macro[c].notna(),'month'].min() if macro[c].notna().any() else '',
    max_month=macro.loc[macro[c].notna(),'month'].max() if macro[c].notna().any() else '') for c in macro.columns if c not in ['city','month']]
national=macro[macro.city=='bj'].sort_values('month').copy()
national['credit_flow_gdp_ratio']=national.credit_impulse
national['credit_ratio_change_12m_pp']=national.credit_flow_gdp_ratio-national.credit_flow_gdp_ratio.shift(12)
national['m1_regime']=national.month.map(lambda m:'new_definition' if m>='2025-01' else '2024_revised_backfill_vintage_unknown' if m>='2024-01' else 'legacy_definition')
national['available_at']=DAY; national['historical_release_verified']=0
national['credit_definition']='existing_TSF_12m/GDP_4q;level_not_impulse;GDP_release_alignment_unverified'
derived=save_csv('macro_definition_flags',national[['month','credit_flow_gdp_ratio','credit_ratio_change_12m_pp','m1_regime','available_at','historical_release_verified','credit_definition']])
raw_sh=ROOT/'data/raw/sh'/f'land_{DAY}.csv'
sh_raw_count=0
if raw_sh.exists():
    before=raw_sh.stat();b=raw_sh.read_bytes();after=raw_sh.stat()
    audit['sh_land_raw_changed_during_read']=before.st_mtime_ns!=after.st_mtime_ns or before.st_size!=after.st_size
    audit['sh_land_raw_sha256']=hashlib.sha256(b).hexdigest()
    import io
    s=pd.read_csv(io.BytesIO(b));sh_raw_count=len(s);s['input_lineage']='current_sh_raw_file'
    audit['sh_land_raw_rows']=sh_raw_count
    land['input_lineage']='main_db_read_snapshot'
    # Existing master table wins if a parallel workflow has already inserted a row.
    land=pd.concat([land,s],ignore_index=True).drop_duplicates(['city','land_id'],keep='first')
for col in ['start_price','deal_price','building_area','premium_rate']:
    land[col]=pd.to_numeric(land[col],errors='coerce')
land['residential_related']=land.usage.fillna('').str.contains('住宅|居住|商品房')
land['mixed_use_flag']=land.usage.fillna('').str.contains('商|办公|科研|工业')
land['estimated_building_area']=land.usage.fillna('').str.contains('估算')
land['valid_date']=pd.to_datetime(land.deal_date,errors='coerce').notna()
land['positive_deal']=land.deal_price.gt(0)
land['premium_recomputed_pct']=(land.deal_price/land.start_price-1)*100
land['premium_descriptive_usable']=land.residential_related&land.valid_date&land.positive_deal&land.start_price.gt(0)&land.premium_recomputed_pct.ge(-0.01)
land['floor_price_exact_usable']=land.premium_descriptive_usable&land.building_area.gt(0)&~land.estimated_building_area
land['available_at']=DAY;land['historical_release_verified']=0
land['input_coverage']='not_full_market;sh_latest_file_only;bj_official_list_existing'
land_clean=save_csv('land_quality_flags',land)
monthly=[]
land['month']=pd.to_datetime(land.deal_date,errors='coerce').dt.strftime('%Y-%m')
for (city_code,month),g in land[land.premium_descriptive_usable].groupby(['city','month']):
    monthly.append(dict(city=city_code,month=month,residential_related_deals=len(g),
        mixed_use_deals=int(g.mixed_use_flag.sum()),start_price_sum_wan=g.start_price.sum(),deal_price_sum_wan=g.deal_price.sum(),
        weighted_premium_pct=(g.deal_price.sum()/g.start_price.sum()-1)*100,
        period_complete=int(month<DAY[:7]),available_at=DAY,historical_release_verified=0,
        coverage_status='observed_subset_only;not_all_supply_or_failed_auctions'))
land_month=save_csv('land_residential_monthly_observed_subset',monthly)
audit['land_city_counts']=land.groupby('city').size().to_dict()
audit['land_premium_usable_by_city']=land[land.premium_descriptive_usable].groupby('city').size().to_dict()

# Rental yield eligibility: whole-unit + same community/layout/area are needed.
rq=rent.copy();rq['whole_unit']=rq.rent_type.fillna('').str.contains('整租')
rq['matching_fields_present']=rq.community.notna()&rq.layout.notna()&rq.area.gt(0)&rq.rent_price.gt(0)
rq['requires_same_product_match']=1;rq['validated_rental_yield_available']=0
save_csv('rent_matching_quality',rq)
audit['rent_whole_units']=rent.loc[rq.whole_unit].groupby('city').size().to_dict()
required=['nbs_secondhand_index_mom','lpr_5y','m2_yoy','credit_impulse','m1_yoy','fai_yoy']
audit['complete_macro_city_months']=macro.dropna(subset=required).groupby('city').size().to_dict()
audit['model_training_transaction_rows']=0 if not any('deal' in t or 'transaction' in t for t in tables) else None

# Operational contracts and precise remaining requirements.
gaps=[
 ('P0','真实成交标签','接入中（另一个工作流）','当前数据库无成交事实表','两城多年成交明细，价格/面积/签约日/社区ID；原始页面与采集日期','交易价格模型与12/36个月Alpha标签','链家工作流'),
 ('P0','房屋与小区统一标识','缺失','挂牌30条，坐标全缺','community_id、名称别名、坐标系、行政区/板块；property_id可信匹配','估值、同类租售匹配、地理因子','接入后清洗'),
 ('P0','历史时点可见性','部分补齐','公报有发布日期；原宏观和年鉴缺历史发布版本','每指标period/published_at/available_at/vintage/source；未知日期不进历史回测','防止用未来信息证明Alpha','补充工作流'),
 ('P0','家庭配置与约束','待用户输入','持有5–10年/可先卖后租已知；金额与需求未填','现住房贷款余额/净售款区间、现金、备用金、月供上限、通勤与父母居住约束','一套改善与双住房方案、现金流压力测试','用户与银行报价'),
 ('P1','可比整租和净租金','样本不足','租赁76条，仅单日快照；旧收益率视图按板块跨产品配对','同小区/面积段/卧室/整租匹配；空置、维修、物业、租约与议价','估值锚与北京投资现金流','链家工作流与核验'),
 ('P1','区域人口收入就业','已补部分','北京2015–2024区级面板；上海2024截面；京沪2020–2025公报','上海区级多年度收入就业；北京最新区级更新；版本发布时间','城市与区域需求归因','补充工作流'),
 ('P1','竞争住宅供应','已补部分','京沪住宅土地质量标记；北京2023/2024区级新房供应；上海住宅存量',f'两城预售许可证/新开工/交付/库存/去化；地块坐标、纯住宅计容面积；上海土地当前原始文件{sh_raw_count}条片段','新增供给压力，不能用工业地溢价代替','补充工作流'),
 ('P1','规划与通勤','已补事件清单','上海184项年度计划；北京13项地铁计划+进度+开通事件','站点坐标、历次批准/开工/延期/实际通车、通勤路线、首次公告日','识别未充分定价的未来便利度','补充工作流'),
 ('P1','小区和房屋质量','缺失','楼龄等字段有缺失，无物业/楼栋/电梯可靠主表','建年、电梯×楼层、得房率/户型、维护/物业、噪音、产权、车位，现场验证','质量调整估值及个人居住评分','链家详情与尽调'),
 ('P1','流动性历史','缺失','只有1天挂牌快照；下架不等于成交','连续快照、首挂日、调价、带看或关注时长、成交周期、失败/撤牌区分','议价与退出风险','链家工作流'),
 ('P1','真实融资与税费','待报价','first_mortgage_rate为LPR加手工加点','个人首/二套认定、城市购房条件、银行报价、首付、税费、中介成本','资金占用与5/10年净回报','银行/中介当前报价'),
 ('P2','学区及公共服务','缺失','无年度划片和入学条件','年度招生边界/占用条件、学校/医院/公园坐标；名校标签不是录取保证','个人适配与可解释质量溢价','官方与现场'),
 ('P2','地产股因子历史版本','待修订','当前30家公司回溯；财务表无公告日','历史成分、复权收益、ann_date/修订版本，做增量预测价值检验','仅候选宏观信号，先不用作核心Alpha','后续可选')]
gap=save_csv('model_data_gap_register',[dict(priority=a,data=b,status=c,evidence=d,requirement=e,model_use=f,owner=g) for a,b,c,d,e,f,g in gaps])
family=[dict(field=k,value='',unit=u,required_for=r) for k,u,r in [
 ('current_home_net_sale_low','万元','预算反推'),('current_home_net_sale_base','万元','预算反推'),('current_home_net_sale_high','万元','预算反推'),
 ('liquid_cash','万元','预算反推'),('reserve_cash_min','万元','家庭韧性'),('monthly_payment_cap','元/月','贷款压力'),('temporary_rent_months','月','先卖后买'),
 ('temporary_rent_cost','元/月','先卖后买'),('shanghai_daily_commute_target','地点/分钟','居住门槛'),('parents_housing_requirement','文本','一套/两套对比'),
 ('minimum_bedrooms','间','居住门槛'),('beijing_investment_or_backup','文本','城市配置'),('hold_years','年','5/10年情景')]]
save_csv('family_decision_inputs_template',family)

# Machine-readable independent database. No writes to the shared house.db.
db=ROOT/'db'/'supplement_20261010.db';tmp=db.with_suffix('.tmp.db')
if tmp.exists():tmp.unlink()
sc=sqlite3.connect(tmp)
for name,d in [('city_annual',city),('district_fundamentals',district),('price_index_70city',prices),('planning_events',planning),('land_quality',land_clean),('land_monthly',land_month),('macro_definition_flags',derived),('data_gap_register',gap)]:
    d.to_sql(name,sc,index=False,if_exists='replace')
sc.execute('CREATE INDEX idx_city_period ON city_annual(city,year,metric)')
sc.execute('CREATE INDEX idx_district_period ON district_fundamentals(city,district,year,metric)')
sc.execute('CREATE INDEX idx_price_period ON price_index_70city(city,month)')
sc.execute('CREATE VIEW historical_release_verified_city AS SELECT * FROM city_annual WHERE historical_release_verified=1')
sc.commit();assert sc.execute('PRAGMA quick_check').fetchone()[0]=='ok';sc.close();tmp.replace(db)
audit['supplement_rows']={'city_annual':len(city),'district_fundamentals':len(district),'price_index_70city':len(prices),'planning_events':len(planning),'land_quality':len(land_clean),'land_monthly':len(land_month)}
audit['cross_checks']={'june_2025_70city_mom_yoy_ytd': '210/210 matched',
 'district_population_sh2024_sum':float(district[(district.city=='sh')&(district.metric=='resident_population')&(district.geo_scope=='administrative_district')].value.sum()),
 'district_population_bj2024_sum':float(district[(district.city=='bj')&(district.metric=='resident_population')&(district.year==2024)&(district.geo_scope=='administrative_district')].value.sum())}
audit['caveats']=['最新年鉴包含历史修订，采集日可见不等于历史可见','全市GDP与各区GDP不要求求和','原宏观有效月份67/城并非134份独立全国政策实验','规划名单中的建成是年度目标，不能视为已开通','土地统计为已见子集，住宅相关可能含混合用途','不能由缺少成交标签的数据验证投资Alpha']
(REPORT/'data_readiness_snapshot.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2))
pd.DataFrame(sources).to_csv(OUT/'SOURCE_MANIFEST.csv',index=False,encoding='utf-8-sig')
(OUT/'source_registry.json').write_text(json.dumps(sources,ensure_ascii=False,indent=2))
failed=[]
for p in RAW.glob('connector_*.json'):
    t='\n'.join(c.get('text','') for c in json.loads(p.read_text()).get('content',[]))
    if 'Failed to fetch' in t or 'not accessible' in t:failed.append(dict(file=p.name,reason=t[:550]))
(REPORT/'fetch_limitations.json').write_text(json.dumps(failed,ensure_ascii=False,indent=2))

md=f'''# 京沪房价模型：补充数据与缺口核验

核验时点：{NOW}。主数据库只读；本次数据单独存于 `db/supplement_20261010.db`。

## 本次落地

| 数据集 | 记录数 | 适用范围 |
|---|---:|---|
| 京沪2020–2025原始公报指标 | {len(city)} | 原发布日期可核验；指标覆盖不完全 |
| 区级基本面/供应/就业 | {len(district)} | 北京2015–2024面板及2023/2024供应；上海2024人口与住宅存量 |
| 标准化70城二手住宅指数 | {len(prices)} | 原37个月×70城，2022-06–2025-06；是指数，不是绝对房价 |
| 规划与交通事件 | {len(planning)} | 上海184项年度目标、北京13项交通计划和进度/开通记录；非完整历史事件库 |
| 土地质量标记 | {len(land_clean)} | 北京主库+上海当前原始文件；保留异常和混合用途，不删除原数据 |

## 已验证与仍不能证明的内容

国家统计局2025-06二手住宅表与原文件70城的环比、同比和年内平均指数全部一致（210项数值）。其他36个月尚未逐月重新核对官方页面，均标为待核验。年内平均指数与2020定基指数已分列，删除原文件“实际房价”合成列。

主库挂牌为{audit['listing_city_counts']}，快照日为{audit['listing_snapshot_dates']}；租赁为{audit['rent_city_counts']}。没有已入库的真实成交事实表。此时不能验证可成交价格，更不能声称模型拥有12/36个月投资Alpha。

六项宏观共同有效月份为{audit['complete_macro_city_months']}。全国指标复制到京沪两行不会增加独立时间样本。现有credit_impulse实际是12个月社融/GDP的水平，已经另存为credit_flow_gdp_ratio及其12个月变化；原GDP可见性未经验证，历史回测禁用。2025年M1口径变更及2024回溯修订已标记，禁止无检验混接。

年鉴中北京历史GDP按五经普修订，2023竣工面积也与当年初步公报不同。保留两种vintage；不得拿不同版本的GDP绝对值相除计算“增长”。未知的历史发布日期不伪造，available_at保守为本次采集日。原始公报日期已证实，统一次日才进入模型，以免日内前视。

上海土地当前原始文件是{sh_raw_count}条近期片段，主库可能仍在由另一工作流更新。本次住宅相关土地合格溢价样本为{audit['land_premium_usable_by_city']}。不是全市场供地覆盖，也不等于纯住宅；上海估算建筑面积不能当作准确计容面积。月度溢价按起始价加权，标记当月未完整。

规划“建成”保留为年度计划目标。北京22号线二季度进度仅证明建设进展，不证明已经运营。上海机场线保留为开通前公告，实际开通需独立官方事后记录；北京三条2025-12-27开通线已有事后来源，但还缺首次预期形成日和站点地理匹配。

## 对现有模型路线的必要修订

1. 挂牌横截面只能建立挂牌价格基准。真实成交标签接入后再训练当前可成交估值，按时间和小区留出验证。一次快照30条不足以估计复杂多因子系数。
2. 挂牌调价不是重复销售。Repeat-Sales需要可信同一实体的至少两次实际成交；无法匹配时用成交特征价格指数。旧文档“37个北京快照足够”没有数据库证据。
3. Alpha标签为未来12/36个月真实成交质量调整收益，减同城/相似价位与产品基准。采用滚动时间验证、重叠标签隔离和小区外样本；36个月未成熟不计成功。
4. 公报与供应数据先用于需求/供给描述。规划因子必须有当时可见公告与地理影响范围；已被价格充分体现的便利度是质量溢价，不能直接叫Alpha。
5. 居住适配设硬门槛，再比较5/10年现金流与压力情景。卖房净回款、备用金、实际房贷和税费尚缺，预算不能凭空固定。

详细清单见 `clean/model_data_gap_register.csv`，家庭输入见 `clean/family_decision_inputs_template.csv`。本核验结论优先于旧勘察文档的“90%完备”概括；没有可核查的统一分母支持该比例。

## 接入方式与复现

主工作流继续写house.db。本补充库通过city、district、year/month与source_id连接；不按城市月份生硬复制为小区收益样本。先构造community_id主表、同产品匹配和发布时间过滤，再下沉因素。

本脚本只读取主库和保留原始资料，生成本次目录下的clean、独立补充库和核验报告。每条官方数值有来源URL、原始单元格/行号、单位、版本和可见时间规则。完整源文档及失败请求也保留。部分政府页面直连受限，已通过公开读取通道取得数据；无法读取的表不算已完成。
'''
(REPORT/'DATA_READINESS.md').write_text(md)
(ROOT/'docs/SUPPLEMENT_DATA_AUDIT_20261010.md').write_text(md)

# Reuse the user's approved standalone HTML's visual and interaction framework.
if A.template:
    s=BeautifulSoup(A.template.read_text(),'html.parser')
    s.title.string='京沪房价量化 · 数据补充与缺口核验'
    left=s.select_one('.toolbar-left');left.clear()
    left.append(BeautifulSoup('<b>京沪 <span>HOUSING</span></b><span class="toolbar-label">数据就绪核验</span>','html.parser'))
    deck=s.select_one('#deck');deck.clear()
    extra=s.new_tag('style');extra.string='''.audit-table{width:100%;border-collapse:collapse;font-size:20px;line-height:1.55}.audit-table th{text-align:left;background:#e8eee6;color:#123e34}.audit-table th,.audit-table td{padding:15px 18px;border-bottom:1px solid #d8dfd5}.audit-cols{display:grid;grid-template-columns:1fr 1fr;gap:40px}.audit-box{padding:28px;background:#edf0e7}.audit-box p{font-size:23px;line-height:1.7}.audit-chart{width:100%;border:0;background:transparent;padding:0;cursor:zoom-in}.audit-chart img{width:100%}.audit-small{font-size:19px;line-height:1.65;color:#67756d}.audit-tag{color:#9a7131;font-size:18px}.audit-metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:28px}.audit-metrics b{display:block;font-size:58px;color:#123e34}.audit-metrics span{font-size:22px}''';s.head.append(extra)
    def table(headers,rows):
        return '<table class="audit-table"><thead><tr>'+''.join('<th>'+html.escape(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td data-edit>'+html.escape(str(v))+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
    pages=[]
    pages.append(('补齐区域基本面，估值与Alpha仍需要成交证据',
        '数据已落入同一研究文件夹；主数据库和链家采集流程继续由另一工作流维护',
        '<div class="audit-metrics">'+''.join(f'<div><b data-edit>{n:,}</b><span data-edit>{label}</span></div>' for n,label in [(len(city),'京沪原公报指标'),(len(district),'区级基本面记录'),(len(planning),'规划与交通记录')])+'</div><div class="note" data-edit>目前可开展宏观与区域描述、供应核验和模型数据设计。当前可成交估值、12/36个月Alpha验证与家庭资金配置仍有P0缺口。</div><p class="audit-small" style="margin-top:35px" data-edit>70城指数为既有文件标准化；规划清单以年度目标为主。新增记录数不代表已具备独立预测能力。</p>'))
    pages.append(('北京已有十年区级面板，上海区级历史还需延展','年鉴保留为最新修订版本，原始公报按真实发布日期保存',table(['数据','已落地','可支持的判断'],[
        ['京沪城市基本面','2020–2025公报：GDP、收入、就业、住房开发销售','城市需求与供给趋势；指标覆盖不完全'],
        ['北京区域','2015–2024人口/外来人口/GDP/收入；2024就业工资','区级需求变化；外来人口不是净迁移'],
        ['北京新房供应','2023、2024施工/竣工/销售及住宅销售','当前版本的供应比较'],
        ['上海区域','2024年16区人口/密度/居住房屋存量','地段需求与存量对比；不是待售库存'],
        ['时间可见性','公报有发布日；年鉴具体历史发布日尚缺','原公报可按次日可见；年鉴禁止冒充历史当时版本']])) )
    pages.append(('指数可以做宏观背景，不能充当小区成交收益','37个月×70城：2022-06至2025-06；2025-06全表210项数值通过官方复核',table(['已修正口径','原因','模型处理'],[
        ['二手住宅指数与新房分开','原v1列名有混淆','保留segment，不用合成“实际房价”'],
        ['第三列按定义拆分','2020定基指数与年内平均同比不同','分别存储，不拼成一条时间序列'],
        ['信贷变量改名并增加变化值','原指标是社融/GDP水平','原GDP发布时间未核验，回测禁用'],
        ['M1制度变化标记','2025新口径、2024回溯修订','比较需使用同口径与历史版本'],
        ['京沪共享全国指标','复制两行不等于样本翻倍','宏观因子数量受独立月份限制']])) )
    pages.append(('规划与土地先保证口径，再做空间因子','年内“建成”是目标；地块住宅相关不等于全部纯住宅',table(['数据','当前证据','还需要'],[
        ['上海184项重大工程','年度建设计划与目标状态','实际进度、首次公告、落地时间与坐标'],
        ['北京轨道交通','13项计划、二季度进度、2025年底开通事件','站点位置、真实通勤改善、公告历史'],
        ['住宅土地子集',str(audit['land_premium_usable_by_city'])+'条溢价质量合格样本','两城完整供地/失败拍卖与纯住宅计容面积'],
        ['上海土地覆盖',f'本次读取文件{sh_raw_count}条近期交易片段','长期历史、住宅交付计划与预售库存'],
        ['土地月度指标','按起始价加权；标记当月未完整','不能把混合/工业地热度直接映射到目标小区']])) )
    # Static vector chart, embedded inside standalone HTML and supported by original zoom UI.
    import base64
    rows=[('成交标签','待接入',0),('小区地理匹配','缺失',0),('城市宏观','部分可用',1),('区域基本面','部分补齐',1),('供应与规划','部分补齐',1),('家庭资金约束','待填写',0)]
    svg='<svg xmlns="http://www.w3.org/2000/svg" width="1350" height="430" viewBox="0 0 1350 430"><rect width="1350" height="430" fill="#f8f7f1"/>'
    for i,(label,status,level) in enumerate(rows):
        y=30+i*65;svg+=f'<text x="20" y="{y+30}" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="25" fill="#123e34">{label}</text><rect x="280" y="{y}" width="760" height="42" rx="3" fill="#e5e8de"/><rect x="280" y="{y}" width="{480 if level else 150}" height="42" rx="3" fill="{"#23725b" if level else "#c5a56b"}"/><text x="1070" y="{y+30}" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="24" fill="#182f2b">{status}</text>'
    svg+='</svg>'
    pages.append(('四项P0缺口决定模型能否进入决策','条形仅表示阶段分类，不表示数据完备百分比',f'<button class="audit-chart" data-chart aria-label="放大数据阶段图"><img alt="数据阶段分类" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}"></button><p class="audit-small" data-edit>成交事实与可信社区标识由接入结果决定；历史时点可见性由来源版本决定；资金与居住约束由个人实际情况决定。此时不给“90%完备”或投资胜率。</p>'))
    pages.append(('模型顺序：成交估值 → 相对收益验证 → 家庭配置','每一步都有明确的数据门槛，避免把质量溢价与未来Alpha混为一谈',table(['步骤','模型与验证','启动门槛'],[
        ['1 当前可成交估值','两城分层特征价格；按时间与小区留出','真实成交、房屋特征、坐标和社区标识'],
        ['2 质量调整价格指数','成交特征价格指数；可信实体可做重复销售','多期实际成交；挂牌调价不能替代'],
        ['3 12/36个月Alpha','未来实际相对收益；滚动验证与重叠标签隔离','成熟未来标签、当时可见因子、同类基准'],
        ['4 一套/双住房决策','5/10年净现金流、居住门槛与压力情景','净售款、现金、备用金、真实贷款和通勤需求'],
        ['5 报价与执行','估值区间、议价空间与退出风险','目标房屋现场核验、合同/税费/产权信息']])) )
    for i,(title,sub,body) in enumerate(pages):
        deck.append(BeautifulSoup(f'<section class="slide" data-title="{html.escape(title)}"><header><span class="eyebrow">京沪房价量化 <i>·</i> 数据核验</span><span class="audit-tag">{DAY}</span></header><div class="heading"><h1 data-edit>{title}</h1><p class="subtitle" data-edit>{sub}</p></div><div class="content">{body}</div><footer><a href="DATA_READINESS.md">来源与口径：官方公报、统计年鉴、政府项目清单及本地主库快照；完整链接见数据清单</a><span>个人研究 · 数据边界已标注</span><b>{i+1} <i>/</i> {len(pages)}</b></footer></section>','html.parser'))
    script=s.find('script');script.string=script.get_text().replace('365-finance-qfin-redesign-20260916-chart-v7','housing-data-readiness-20261010-v1').replace('365_Finance_管理层汇报_QFIN_最终展示版.html','京沪房价量化_数据缺口核验.html').replace('/365-finance-qfin-redesign-[a-z0-9-]+/','/housing-data-readiness-[a-z0-9-]+/').replace('365-finance-qfin-redesign-export-','housing-data-readiness-export-')
    (REPORT/'DATA_READINESS.html').write_text('<!doctype html>\n'+str(s))
print(json.dumps({'rows':audit['supplement_rows'],'macro_common_months':audit['complete_macro_city_months'], 'land_quality':audit['land_premium_usable_by_city'],'validation':audit['cross_checks'],'report':str(REPORT/'DATA_READINESS.html')},ensure_ascii=False,indent=2))
