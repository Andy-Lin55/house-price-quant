from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request,urllib.error,gzip,json,csv,hashlib,re
from bs4 import BeautifulSoup
from urllib.parse import urljoin
R=Path('/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant'); O=R/'data/supplement/rolling/liquidity/2026-10-12-round34'
for x in ['raw','clean','evidence']: (O/x).mkdir(parents=True,exist_ok=True)
def now(): return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
def rel(p):return str(p.relative_to(R))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def csvout(p,rows,fields=None):
 fs=fields or list(dict.fromkeys(k for r in rows for k in r));
 with p.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fs);w.writeheader();w.writerows(rows)
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args):return None
op=urllib.request.build_opener(NoRedirect)
items=[('sale','https://bj.esf.fang.com/'),('rent_p2','https://zu.fang.com/bj/house/i32-n31/'),('rent_p3','https://zu.fang.com/bj/house/i33-n31/')]
manifest=[];metas=[];current={};old={};summ=[];presence=[];excluded=[]
def register(p,sid,url,at):manifest.append(dict(source_id=sid,source_url=url,local_file=rel(p),sha256=sha(p),available_at=at,historical_release_verified=0,strict_pit_eligible=0,original_file_obtained=1,retrieval_method='public_HTTP_no_login_no_browser_cookies',is_excerpt=0))
def parse(p,typ,url):
 s=BeautifulSoup(p.read_text(),'html.parser'); out={}
 for n,c in enumerate(s.find_all('dl'),1):
  a=c.find('a',href=lambda h:h and ('/chuzu/' if typ=='rent' else '/chushou/') in h)
  if not a:continue
  ident=a['href'].split('/')[-1].replace('.htm','');r=dict(source_listing_id=ident,source_url=urljoin(url,a['href']),community='',district='',layout='',area='',orientation='',floor_info='',address='',rent_type_as_reported='',evidence_locator=f'dl card {n}')
  if typ=='rent':
   z=c.select_one('p.font15');parts=z.get_text('|',strip=True).split('|') if z else []
   parts=[x.strip() for x in parts if x.strip()]
   for x in parts:
    if '租' in x:r['rent_type_as_reported']=x
    elif '室' in x:r['layout']=x
    elif '㎡' in x:r['area']=x.replace('㎡','')
    elif x.startswith('朝'):r['orientation']=x.removeprefix('朝')
   q=c.select_one('p.gray6.mt12');links=q.find_all('a') if q else []
   if links:r['district']=links[0].get_text(strip=True);r['community']=links[-1].get_text(strip=True)
  else:
   q=c.select_one('p.tel_shop');parts=q.get_text('|',strip=True).split('|') if q else [];parts=[x.strip() for x in parts if x.strip()]
   if len(parts)>0:r['layout']=parts[0]
   if len(parts)>1:r['area']=parts[1].replace('㎡','')
   if len(parts)>2:r['floor_info']=parts[2]
   if len(parts)>3:r['orientation']=parts[3]
   q=c.select_one('p.add_shop'); a2=q.find('a') if q else None;sp=q.find('span') if q else None
   if a2:r['community']=a2.get_text(strip=True)
   if sp:r['address']=sp.get_text(strip=True)
  out[ident]=r
 return out
for key,url in items:
 typ='sale' if key=='sale' else 'rent';sid='fang_bj_'+key+'_round34';m=dict(source_id=sid,source_url=url,listing_type=typ,city='bj',provider='fang',request_started_at=now(),capture_method='public_HTTP_no_login_no_browser_cookies',redirects_followed=False)
 body=O/'raw'/f'{sid}.http-body'
 try:
  with op.open(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept-Encoding':'gzip'}),timeout=18) as f:
   b=f.read();m.update(http_status=f.status,final_url=f.geturl(),content_type=f.headers.get('Content-Type'),content_encoding=f.headers.get('Content-Encoding',''),source_snapshot_at=now());body.write_bytes(b)
   if f.status==200 and 'text/html' in (m['content_type'] or ''):
    b=gzip.decompress(b) if m['content_encoding']=='gzip' else b;p=O/'raw'/f'{sid}.html';p.write_text(b.decode('utf-8',errors='replace'));current[key]=parse(p,typ,url);m['source_status']='fetched';register(p,sid,url,m['source_snapshot_at']);tp=p.with_suffix('.txt');tp.write_text(BeautifulSoup(p.read_text(),'html.parser').get_text('\n',strip=True));register(tp,sid+'_derived_text',url,m['source_snapshot_at'])
   else:m['source_status']='non_200_or_non_html_stop'
 except Exception as e:
  m.update(source_status='fetch_failed_stop',error_type=type(e).__name__,error=str(e),source_snapshot_at=now());body.write_bytes(b'')
 if body.exists():register(body,sid+'_body',url,m['source_snapshot_at'])
 mp=O/'raw'/f'{sid}.metadata.json';mp.write_text(json.dumps(m,ensure_ascii=False,indent=2));register(mp,sid+'_metadata',url,m['source_snapshot_at']);metas.append(m)
 # previous original, not old parsed derived
 prev=R/f'data/supplement/rolling/liquidity/2026-10-11-round27/raw/fang_bj_{key}_round27.html'
 pm=json.loads(prev.with_suffix('.metadata.json').read_text());old[key]=parse(prev,typ,url)
 old[key]={i:{**r,'prior_source_file':rel(prev),'prior_source_snapshot_at':pm['source_snapshot_at'],'prior_page':key} for i,r in old[key].items()};register(prev,sid+'_prior',url,pm['source_snapshot_at'])
 summ.append(dict(source_id=sid,source_url=url,listing_type=typ,http_status=m.get('http_status',''),fetch_status=m['source_status'],old_page_count=len(old[key]),new_page_count=len(current.get(key,{})) if key in current else '',scope='specified single page only; failure is not zero inventory',observed_at=m['source_snapshot_at']))
compare=['community','district','layout','area','orientation','floor_info','address','rent_type_as_reported']; rows={'sale':[],'rent':[]}
for typ,keys in [('sale',['sale']),('rent',['rent_p2','rent_p3'])]:
 if any(k not in current for k in keys):continue
 oldunion={i:r for k in keys for i,r in old[k].items()};newunion={i:{**r,'page':k} for k in keys for i,r in current[k].items()}
 for i,r in newunion.items():
  key=r['page'];m=next(x for x in metas if x['source_id']=='fang_bj_'+key+'_round34');p=O/'raw'/f"{m['source_id']}.html"
  base=dict(city='bj',provider='fang',listing_type=typ,source_snapshot_at=m['source_snapshot_at'],source_snapshot_basis='live_public_HTTP_response',available_at=m['source_snapshot_at'],vintage='2026-10-12 observed snapshot',historical_release_verified=0,strict_pit_eligible=0,source_id=m['source_id'],source_list_url=m['source_url'],source_file=rel(p),status='list_advertisement_observed',status_definition='Specified public list advertisement only; current validity unverified',sale_status='unknown',physical_identity_verified=0,identity_status='platform advertisement ID only; physical-home identity unverified',house_market_type_as_reported='unknown',area_definition='source list reported area; building/use definition unverified',follow_count='',view_count='',days_on_market='',first_listing_at_as_reported='',source_updated_at_as_reported='',original_file_obtained=1,retrieval_method='public_HTTP_no_login_no_browser_cookies',is_excerpt=0,**{k:v for k,v in r.items() if k!='page'})
  if i in oldunion:
   pr=oldunion[i];ch=[x for x in compare if r[x]!=pr[x]];base.update(prior_source_snapshot_at=pr['prior_source_snapshot_at'],prior_source_file=pr['prior_source_file'],prior_nonprice_payload_equal=int(not ch),comparison_fields=';'.join(compare),changed_fields=';'.join(ch),comparison_definition='same provider/city/type/platform advertisement ID; not physical home or continuous activity; excludes prices',prior_page=pr['prior_page'],current_page=key);rows[typ].append(base)
  else:excluded.append(base)
 for i in oldunion.keys()-newunion.keys():presence.append(dict(city='bj',listing_type=typ,source_listing_id=i,change_type='not_seen_in_current_specified_pages',prior_source_file=oldunion[i]['prior_source_file'],definition='not withdrawal/sale/rented or inventory evidence'))
 for i in newunion.keys()-oldunion.keys():presence.append(dict(city='bj',listing_type=typ,source_listing_id=i,change_type='newly_seen_in_current_specified_pages',prior_source_file='',definition='not first listing or inventory evidence'))
for typ,n in [('sale','listing_nonprice_observations.csv'),('rent','rent_exposure_observations.csv')]:
 if rows[typ]:csvout(O/'clean'/n,rows[typ])
csvout(O/'evidence/fetch_comparison_summary.csv',summ);csvout(O/'evidence/page_presence_changes.csv',presence,['city','listing_type','source_listing_id','change_type','prior_source_file','definition'])
if excluded:csvout(O/'evidence/excluded_new_page_ids.csv',excluded)
csvout(O/'SOURCE_MANIFEST.csv',manifest)
vals=dict(created_at=now(),sale_repeat_rows=len(rows['sale']),rent_repeat_rows=len(rows['rent']),newly_seen=len(excluded),presence_changes=len(presence),sha_all_ok=all(sha(R/m['local_file'])==m['sha256'] for m in manifest),history_flags_zero=all(r['strict_pit_eligible']==0 and r['historical_release_verified']==0 for rr in rows.values() for r in rr),key_unique=all(len(rr)==len({(r['source_listing_id'],r['source_snapshot_at']) for r in rr}) for rr in rows.values()),prices_excluded=True,strict_pit_eligible=0)
vals['page_union_counts']={typ:dict(card_rows=sum(len(current.get(k,{})) for k in keys),unique_advertisement_ids=len({i for k in keys for i in current.get(k,{})}),duplicate_card_excess=sum(len(current.get(k,{})) for k in keys)-len({i for k in keys for i in current.get(k,{})})) for typ,keys in [('sale',['sale']),('rent',['rent_p2','rent_p3'])]};vals['rent_page_moves']=sum(r['prior_page']!=r['current_page'] for r in rows['rent']);vals['all_prior_times_before_current']=all(r['prior_source_snapshot_at']<r['source_snapshot_at'] for rr in rows.values() for r in rr);vals['sale_all_nonprice_unchanged']=all(r['prior_nonprice_payload_equal']==1 for r in rows['sale']);vals['rent_all_nonprice_unchanged']=all(r['prior_nonprice_payload_equal']==1 for r in rows['rent']);(O/'VALIDATION.json').write_text(json.dumps(vals,ensure_ascii=False,indent=2))
(O/'README.md').write_text('# 流动性公开连续曝光 round34\n\n真实普通公开 HTTP 无登录观察，不跟随重定向、不重试失败或限制路径；不读取浏览器资料、凭据，不执行网页代码。SmartClip 当前无可用工具。仅本目录写入。\n\n出售路线与北京整租第2/3页分别与旧原件比较，租赁先按两页联合广告 ID，对照跨页移动。clean 仅保存重复 ID 的真实新版本，单次新见与未见保存 evidence。未见不推断撤牌、成交或出租；新见不是首挂，首次观察不是首次挂牌，广告 ID 不是物理住房 ID。重复内容也不证明中间持续展示或当前有效，可能有上游缓存。出售路线广告可能为新盘营销，全部类型 unknown，不能当已核验二手现房。\n\n非价格比较仅限 community/district/layout/area/orientation/floor_info/address/rent_type_as_reported；无报价、成交或租金字段。原文自然含平台报价。关注、带看、真正首挂、销期及真实成交未知留空。只有指定页，非全市场库存；失败页面没有当前计数，不能当零库存。本次为同日连续观察，目前观察横跨两日，仍不是连续期间内活动证明。\n\n' + json.dumps(vals,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(vals));print(json.dumps(summ,ensure_ascii=False))
