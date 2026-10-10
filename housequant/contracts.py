"""Dataset definitions and publication-time gates, independent of network fetches."""
from __future__ import annotations
import json
from datetime import date
from .store import dumps,number

DEFINITIONS={
 'listing':{'price':'公开挂牌总价，万元/套','entity':'平台挂牌 ID，不是房屋实体 ID','transaction_label':False,'legacy_coverage':'unknown'},
 'rent':{'price':'公开租赁报价，元/月，区间保留上下界','comparable':'整租、同社区 ID、卧室、面积带、时点；品质未匹配时不应自动打分'},
 'macro':{'nbs_price_index_mom':{'housing_type':'secondhand','origin':'GitHub镜像，按来源文件核验','baseline':'上月=100','absolute_price':False},'credit_impulse':{'canonical_name':'social_financing_ttm_gdp_level_pct','is_impulse':False},'first_mortgage_rate':{'type':'手工政策加点估算，非实际贷款报价'},'historical_backtest_allowed':False,'reason':'发布日和历史版本未完整核验；逐列修复后才能解除'},
 'estate':{'universe':'当前成分/当前市值 Top30，仅当前监测','historical_universe_verified':False,'return_adjustment_verified':False,'financial_announcement_required':True,'historical_backtest_allowed':False},
 'land':{'quality_join':'按原始文件版本/哈希关联，上海不同批次不能沿用旧质量覆盖','public_source_required':True},
 'legacy_views':{'v_rental_yield':'disabled: insufficient product matching/sample size','v_listing_turnover':'disabled: missing scope completeness provenance'}
}

def install_registry(conn):
    conn.executemany('INSERT INTO dataset_registry(dataset,definition_json) VALUES (?,?) ON CONFLICT(dataset) DO UPDATE SET definition_json=excluded.definition_json',[(k,dumps(v)) for k,v in DEFINITIONS.items()])

def disable_unsafe_views(conn):
    for name in ('v_rental_yield','v_listing_turnover'):
        row=conn.execute('SELECT sql FROM sqlite_master WHERE type="view" AND name=?',(name,)).fetchone()
        if row and row[0] and 'HOUSEQUANT_DISABLED' not in row[0]:
            import re
            select=re.split(r'\bAS\b',row[0],maxsplit=1,flags=re.IGNORECASE)[1].rstrip().rstrip(';')
            conn.execute(f'DROP VIEW "{name}"')
            conn.execute(f'CREATE VIEW "{name}" AS /* HOUSEQUANT_DISABLED: see dataset_registry */ SELECT * FROM ({select}) WHERE 0')

def record_financials(conn,rows,*,vintage):
    date.fromisoformat(vintage[:10]);count=0
    for r in rows:
        code=r.get('ts_code');end=str(r.get('end_date') or '');ann=str(r.get('ann_date') or '')
        if not code or len(end)!=8:raise ValueError('invalid financial record')
        date.fromisoformat(end[:4]+'-'+end[4:6]+'-'+end[6:])
        if ann:
            if len(ann)!=8:raise ValueError('invalid announcement date')
            date.fromisoformat(ann[:4]+'-'+ann[4:6]+'-'+ann[6:])
        values={k:number(r.get(k)) for k in ('roe','grossprofit_margin','debt_to_assets','netprofit_yoy')}
        conn.execute('INSERT OR IGNORE INTO developer_fina_vintage VALUES (?,?,?,?,?)',(code,end,ann,vintage,dumps(values)));count+=1
    return count

def financial_asof(conn,ts_code,as_of_date):
    date.fromisoformat(as_of_date);cutoff=as_of_date.replace('-','')
    rs=conn.execute('''WITH eligible AS (
       SELECT *,ROW_NUMBER() OVER(PARTITION BY ts_code,end_date ORDER BY ann_date DESC,vintage DESC) rn
       FROM developer_fina_vintage WHERE ts_code=? AND ann_date<>'' AND ann_date<=? AND substr(vintage,1,10)<=?
    ) SELECT ts_code,end_date,ann_date,vintage,values_json FROM eligible WHERE rn=1 ORDER BY end_date''',(ts_code,cutoff,as_of_date))
    return [dict(zip(('ts_code','end_date','ann_date','vintage'),r[:4]),**json.loads(r[4])) for r in rs]
