"""Parameterized research queries; readonly SQLite and bounded export directories."""
from __future__ import annotations
import base64
import csv
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from statistics import median
from .store import city_code,dumps

COLS='o.*,r.dataset,r.city,r.snapshot_at,r.status,r.source,r.scope_id'
COLUMNS=['observation_id','run_id','page_number','source_listing_id','source_url','community_id','community','district','bizcircle','area','bedrooms','fitment','price_low','price_high','price_type','rent_type','raw_json','dataset','city','snapshot_at','status','source','scope_id']

def safe_csv(value,field):
    if value is None:return ''
    if isinstance(value,str) and (field in {'source_listing_id','community_id','land_id','ts_code'} or value.lstrip().startswith(('=','+','-','@','\t','\r'))):return "'"+value
    return value

class Research:
    def __init__(self,path,export_dir):self.path=Path(path).resolve();self.export_dir=Path(export_dir).resolve()
    @contextmanager
    def connect(self):
        c=sqlite3.connect(f'{self.path.as_uri()}?mode=ro',uri=True,timeout=30);c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA query_only=ON');c.execute('BEGIN');yield c
        finally:c.close()
    def _selection(self,c,*,dataset='listing',city=None,community_id=None,run_id=None,date_from=None,date_to=None,latest=True,as_of_id=None):
        if dataset not in {'listing','rent'}:raise ValueError('unsupported dataset')
        if as_of_id is None:as_of_id=c.execute('select coalesce(max(observation_id),0) from observation').fetchone()[0]
        terms=['r.dataset=?','o.observation_id<=?'];params=[dataset,as_of_id]
        for key,val in [('r.city',city_code(city) if city else None),('o.community_id',community_id),('r.run_id',run_id),('r.snapshot_at',None)]:
            if val is not None:terms.append(key+'=?');params.append(val)
        for op,val in [('>=',date_from),('<=',date_to)]:
            if val:
                # ISO local date comparisons are day-based; datetime inputs are disallowed.
                from datetime import date
                date.fromisoformat(val);terms.append('substr(r.snapshot_at,1,10)'+op+'?');params.append(val)
        inner=f'SELECT {COLS},ROW_NUMBER() OVER(PARTITION BY r.city,r.dataset,o.source_listing_id ORDER BY julianday(r.snapshot_at) DESC,o.observation_id DESC) AS rn FROM observation o JOIN ingestion_run r USING(run_id) WHERE '+ ' AND '.join(terms)
        selection='WITH selected AS ('+inner+') SELECT '+','.join(COLUMNS)+' FROM selected'+(' WHERE rn=1' if latest else '')
        return selection,params,as_of_id
    def query(self,*,dataset='listing',city=None,community_id=None,run_id=None,date_from=None,date_to=None,latest=True,limit=100,cursor=None):
        if not isinstance(limit,int) or isinstance(limit,bool) or not 1<=limit<=500:raise ValueError('limit must be 1..500')
        filters=dict(dataset=dataset,city=city_code(city) if city else None,community_id=community_id,run_id=run_id,date_from=date_from,date_to=date_to,latest=bool(latest))
        fingerprint=hashlib.sha256(dumps(filters).encode()).hexdigest();after=0;max_id=None
        if cursor:
            try:
                j=json.loads(base64.urlsafe_b64decode(cursor));after=int(j['after']);max_id=int(j['max'])
                if j['filter']!=fingerprint or after<0 or max_id<after:raise ValueError()
            except Exception:raise ValueError('invalid cursor or changed filters')
        with self.connect() as c:
            selection,params,max_id=self._selection(c,**filters,as_of_id=max_id)
            total=c.execute('select count(*) from ('+selection+')',params).fetchone()[0]
            rows=[dict(r) for r in c.execute('select * from ('+selection+') where observation_id>? order by observation_id limit ?',(*params,after,limit+1))]
            more=len(rows)>limit;rows=rows[:limit]
        nxt=base64.urlsafe_b64encode(dumps({'after':rows[-1]['observation_id'],'max':max_id,'filter':fingerprint}).encode()).decode() if more else None
        return dict(rows=rows,total=total,next_cursor=nxt,as_of_id=max_id,freshness='snapshot_at is acquisition time; coverage/status are included in each row',price_units={'asking_total_wan':'万元/套','asking_monthly_yuan':'元/月','range_monthly_yuan':'元/月区间'},coverage='configured scopes and observed records, not city census')
    def history(self,source_listing_id,city,dataset='listing',limit=100,cursor=None):
        if dataset not in {'listing','rent'}:raise ValueError('unsupported dataset')
        if not isinstance(limit,int) or not 1<=limit<=500:raise ValueError('invalid limit')
        # A history cursor keeps a maximum observation id, so new batches cannot shift pages.
        fingerprint=hashlib.sha256(dumps([source_listing_id,city_code(city),dataset]).encode()).hexdigest()
        after=0;maxid=None
        if cursor:
            try:
                j=json.loads(base64.urlsafe_b64decode(cursor));after=int(j['after']);maxid=int(j['max'])
                if j['filter']!=fingerprint:raise ValueError()
            except Exception:raise ValueError('invalid history cursor')
        with self.connect() as c:
            if maxid is None:maxid=c.execute('select coalesce(max(observation_id),0) from observation').fetchone()[0]
            sql=f'SELECT {COLS} FROM observation o JOIN ingestion_run r USING(run_id) WHERE o.source_listing_id=? AND r.city=? AND r.dataset=? AND o.observation_id<=?'
            params=(str(source_listing_id),city_code(city),dataset,maxid)
            total=c.execute('select count(*) from ('+sql+')',params).fetchone()[0]
            rs=[dict(r) for r in c.execute(sql+' AND o.observation_id>? ORDER BY o.observation_id LIMIT ?',(*params,after,limit+1))]
            more=len(rs)>limit;rs=rs[:limit]
        nxt=base64.urlsafe_b64encode(dumps({'after':rs[-1]['observation_id'],'max':maxid,'filter':fingerprint}).encode()).decode() if more else None
        return {'rows':rs,'total':total,'next_cursor':nxt,'interpretation':'同一平台挂牌 ID 报价观察；不代表房屋重复成交'}
    def changes(self,previous_run,current_run):
        with self.connect() as c:
            pair=[c.execute('select * from ingestion_run where run_id=?',(rid,)).fetchone() for rid in [previous_run,current_run]]
            if any(r is None for r in pair):raise ValueError('unknown run')
            a,b=pair
            key=('dataset','city','scope_id','start_page','end_page')
            if a['status']!='COMPLETED' or b['status']!='COMPLETED' or any(a[k]!=b[k] for k in key):return {'status':'NOT_COMPARABLE','reason':'requires two complete identical scopes'}
            sets=[{r[0] for r in c.execute('select source_listing_id from observation where run_id=?',(rid,))} for rid in [previous_run,current_run]]
        return {'status':'COMPARABLE','new_observed':sorted(sets[1]-sets[0]),'not_observed':sorted(sets[0]-sets[1]),'interpretation':'未观察到不等于撤牌或售出'}
    def comparable_rent(self,city,community_id,bedrooms,area,fitment=None,as_of_date=None,max_age_days=30):
        if not community_id or area<=0 or bedrooms<0:raise ValueError('community, bedrooms and positive area required')
        if not 1<=max_age_days<=90:raise ValueError('invalid freshness window')
        from datetime import date,timedelta
        end=date.fromisoformat(as_of_date) if as_of_date else datetime.now(timezone.utc).date()
        start=(end-timedelta(days=max_age_days)).isoformat()
        groups={}
        with self.connect() as c:
            for dataset in ('listing','rent'):
                sql,params,_=self._selection(c,dataset=dataset,city=city,community_id=community_id,date_from=start,date_to=end.isoformat())
                rs=[dict(r) for r in c.execute(sql,params)]
                valid=[r for r in rs if r['bedrooms']==bedrooms and r['area'] and .9*area<=r['area']<=1.1*area and r['price_low'] is not None and r['price_high']==r['price_low'] and (fitment is None or r['fitment']==fitment)]
                groups[dataset]=[r for r in valid if dataset=='listing' or (r['rent_type']=='整租' and r['price_type']=='asking_monthly_yuan')]
        rn,ln=len(groups['rent']),len(groups['listing'])
        result={'rent_n':rn,'listing_n':ln,'match':{'city':city_code(city),'community_id':community_id,'bedrooms':bedrooms,'area_band':[area*.9,area*1.1],'fitment':fitment,'date_window':[start,end.isoformat()]},'sample_gate':'10 each is a display minimum, not statistical sufficiency','interpretation':'挂牌租售比，未扣税费/空置，非实际投资回报'}
        if rn<10 or ln<10:result['status']='INSUFFICIENT_SAMPLE';return result
        if not fitment:result['status']='QUALITY_MATCH_REQUIRED';return result
        rent=median(r['price_low'] for r in groups['rent']);price=median(r['price_low'] for r in groups['listing'])
        result.update(status='OK',monthly_rent_median=rent,asking_price_median_wan=price,asking_gross_yield_pct=rent*12/(price*10000)*100)
        return result
    def quality(self):
        with self.connect() as c:
            runs=[dict(r) for r in c.execute('select dataset,city,status,count(*) runs,max(snapshot_at) latest from ingestion_run group by dataset,city,status')]
            rows=c.execute('select count(*),sum(price_low is null),sum(community_id is null),sum(area is null) from observation').fetchone()
            count=c.execute("select count(*) from transaction_observation where price is not null and price_visibility_status='visible'").fetchone()[0]
            registry=[dict(r) for r in c.execute('select * from dataset_registry')]
        return {'runs':runs,'observation_count':rows[0],'missing_price':rows[1] or 0,'missing_community_id':rows[2] or 0,'missing_area':rows[3] or 0,'transaction_labels':count,'definitions':registry,'research_limits':'挂牌与成交分开；缺成交标签不能输出可成交估值、重复销售指数或投资 Alpha；未知发布时点数据禁止历史回测'}
    def export(self,*,dataset='listing',city=None,community_id=None,run_id=None,date_from=None,date_to=None,latest=True,format='csv'):
        if dataset not in {'listing','rent'}:
            if community_id or run_id or not latest:raise ValueError('context export does not use observation batch/history filters')
            return self._export_context(dataset=dataset,city=city,date_from=date_from,date_to=date_to,format=format)
        if format not in {'csv','jsonl'}:raise ValueError('unsupported export format')
        self.export_dir.mkdir(parents=True,exist_ok=True);token=uuid.uuid4().hex
        path=self.export_dir/f'{dataset}_{token}.{format}';tmp=path.with_suffix('.tmp');count=0
        try:
            with self.connect() as c:
                sql,params,max_id=self._selection(c,dataset=dataset,city=city,community_id=community_id,run_id=run_id,date_from=date_from,date_to=date_to,latest=latest)
                expected=c.execute('select count(*) from ('+sql+')',params).fetchone()[0]
                with tmp.open('w',encoding='utf-8-sig' if format=='csv' else 'utf-8',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=COLUMNS) if format=='csv' else None
                    if w:w.writeheader()
                    for record in c.execute(sql+' ORDER BY observation_id',params):
                        r=dict(record)
                        if w:w.writerow({k:safe_csv(r[k],k) for k in COLUMNS})
                        else:f.write(dumps(r)+'\n')
                        count+=1
                if count!=expected:raise RuntimeError('export count mismatch')
            tmp.replace(path)
            metadata={'row_count':count,'as_of_id':max_id,'filters':dict(dataset=dataset,city=city,community_id=community_id,run_id=run_id,date_from=date_from,date_to=date_to,latest=latest),'price_units':{'asking_total_wan':'万元/套','asking_monthly_yuan':'元/月','range_monthly_yuan':'元/月区间'},'csv_text_ids':'IDs prefixed with apostrophe to preserve text in spreadsheets','coverage':'observations only; not a city census','sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            quality_path=path.with_suffix('.quality.json');quality_path.write_text(json.dumps(metadata,ensure_ascii=False,indent=2))
            return {'path':str(path),'row_count':count,'quality_path':str(quality_path)}
        finally:
            if tmp.exists():tmp.unlink()

    def _context_selection(self,c,dataset,city=None,date_from=None,date_to=None):
        allowed={
          'macro':('main','fact_macro_panel','month'), 'land':('main','fact_land_auction','deal_date'),
          'estate_index':('main','fact_estate_index_daily','trade_date'),
          'developer_daily':('main','fact_developer_daily','trade_date'),
          'developer_financial_legacy':('main','fact_developer_fina',None),
          'city_annual':('supplement','city_annual','year'),
          'district_fundamentals':('supplement','district_fundamentals','year'),
          'price_index_70city':('supplement','price_index_70city','month'),
          'planning_events':('supplement','planning_events','published_at'),
          'land_quality':('supplement','land_quality','deal_date'),
          'land_monthly':('supplement','land_monthly','month')}
        if dataset not in allowed:raise ValueError('unsupported context dataset')
        db,table,date_col=allowed[dataset]
        if db=='supplement':
            files=sorted(self.path.parent.glob('supplement_????????.db'))
            if not files:raise ValueError('supplement database unavailable')
            c.execute('ATTACH DATABASE ? AS supplement',(files[-1].resolve().as_uri()+'?mode=ro',))
        columns=[r[1] for r in c.execute(f'PRAGMA {db}.table_info("{table}")')]
        if not columns:raise ValueError('context dataset unavailable')
        aliases={'credit_impulse':'social_financing_ttm_gdp_level_pct','nbs_price_index_mom':'mirrored_secondhand_mom_index','nbs_price_index_yoy':'mirrored_secondhand_yoy_index'} if dataset=='macro' else {}
        fields=','.join('"'+col+'"'+(' AS "'+aliases[col]+'"' if col in aliases else '') for col in columns)
        terms=[];params=[]
        if city:
            if 'city' not in columns:raise ValueError('this national/stock dataset has no city dimension')
            canonical=city_code(city)
            val={'bj':'北京','sh':'上海'}[canonical] if dataset=='price_index_70city' else canonical
            terms.append('city=?');params.append(val)
        for op,val in [('>=',date_from),('<=',date_to)]:
            if val:
                from datetime import date
                date.fromisoformat(val)
                if date_col is None:raise ValueError('context dataset has no supported date filter')
                terms.append('"'+date_col+'"'+op+'?');params.append(int(val[:4]) if date_col=='year' else val)
        sql=f'SELECT {fields} FROM {db}."{table}"'+(' WHERE '+' AND '.join(terms) if terms else '')
        # The legacy primary key/rowid order provides deterministic single-snapshot streaming.
        return sql,params,[aliases.get(col,col) for col in columns]

    def context(self,dataset,city=None,date_from=None,date_to=None,limit=100,offset=0):
        if not isinstance(limit,int) or not 1<=limit<=500 or not isinstance(offset,int) or offset<0:raise ValueError('invalid pagination')
        with self.connect() as c:
            sql,params,cols=self._context_selection(c,dataset,city,date_from,date_to)
            total=c.execute('SELECT COUNT(*) FROM ('+sql+')',params).fetchone()[0]
            rows=[dict(r) for r in c.execute(sql+' LIMIT ? OFFSET ?',(*params,limit,offset))]
        return {'rows':rows,'total':total,'next_offset':offset+len(rows) if offset+len(rows)<total else None,'historical_backtest_allowed':False,'source_limit':'保留原有资料与来源；宏观镜像、土地版本、发布时间与证券历史成分尚需逐项核验','pagination_limit':'每次请求是一致读快照；跨请求期间来源可能更新，完整一致批量数据请使用导出','macro_definitions':'镜像二手住宅指数不是绝对房价；社融/GDP为水平，不是信用脉冲','city_mapping':'bj=北京, sh=上海'}

    def _export_context(self,*,dataset,city,date_from,date_to,format):
        if format not in {'csv','jsonl'}:raise ValueError('unsupported export format')
        self.export_dir.mkdir(parents=True,exist_ok=True);token=uuid.uuid4().hex
        path=self.export_dir/f'{dataset}_{token}.{format}';tmp=path.with_suffix('.tmp');count=0
        try:
            with self.connect() as c:
                sql,params,cols=self._context_selection(c,dataset,city,date_from,date_to)
                total=c.execute('SELECT COUNT(*) FROM ('+sql+')',params).fetchone()[0]
                with tmp.open('w',encoding='utf-8-sig' if format=='csv' else 'utf-8',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=cols) if format=='csv' else None
                    if writer:writer.writeheader()
                    for r in c.execute(sql,params):
                        values=dict(r)
                        if writer:writer.writerow({k:safe_csv(v,k) for k,v in values.items()})
                        else:f.write(dumps(values)+'\n')
                        count+=1
                if count!=total:raise RuntimeError('context export count mismatch')
            tmp.replace(path);quality=path.with_suffix('.quality.json')
            quality.write_text(json.dumps({'dataset':dataset,'row_count':count,'filters':{'city':city,'date_from':date_from,'date_to':date_to},'historical_backtest_allowed':False,'source_limits':'source vintage/publication/membership coverage must be verified before backtesting','sha256':hashlib.sha256(path.read_bytes()).hexdigest()},ensure_ascii=False,indent=2))
            return {'path':str(path),'row_count':count,'quality_path':str(quality)}
        finally:
            if tmp.exists():tmp.unlink()
