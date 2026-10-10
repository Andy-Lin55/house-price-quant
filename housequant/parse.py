"""Parse public list cards; never infer undisclosed prices or missing pagination."""
from __future__ import annotations
import json
import re
from dataclasses import dataclass,field
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from .store import city_code,number,public_url

@dataclass
class ParsedPage:
    state:str
    records:list=field(default_factory=list)
    total_pages:int|None=None
    current_page:int|None=None
    next_url:str|None=None
    public_evidence:str=''
    error:str|None=None

RAW_FIELDS={'hhid','city','title','link','community','community_id','bizcircle','district','area','layout','orientation','fitment','floor_info','build_year','follow_text','follow_count','days_on_market','rent_type','rent_price','rent_price_low','rent_price_high','total_price','unit_price','crawl_ts','tags','tax_status'}

def normalize_record(raw,dataset,city):
    city=city_code(city)
    if raw.get('city') and city_code(raw['city'])!=city:raise ValueError('record city mismatch')
    title=raw.get('title') or ''
    bedrooms=re.search(r'(\d+)室',raw.get('layout') or title)
    rent_type=raw.get('rent_type') or ('整租' if title.startswith('整租') else '合租' if title.startswith('合租') else None)
    if dataset=='listing':
        lo=hi=number(raw.get('total_price'));kind='asking_total_wan' if lo is not None else 'undisclosed'
    else:
        lo=number(raw.get('rent_price_low'));hi=number(raw.get('rent_price_high'))
        if lo is None and rent_type in {'整租','合租'}:lo=hi=number(raw.get('rent_price'))
        kind='range_monthly_yuan' if lo is not None and hi is not None and hi!=lo else 'asking_monthly_yuan' if lo is not None else 'undisclosed'
    link=raw.get('link')
    if link and str(link).startswith('/'):link=urljoin(f'https://{city}.lianjia.com/',str(link))
    return {'source_listing_id':str(raw.get('hhid') or ''),'source_url':public_url(link),
            'community_id':raw.get('community_id') or None,'community':raw.get('community') or None,
            'district':raw.get('district') or None,'bizcircle':raw.get('bizcircle') or None,
            'area':number(raw.get('area')),'bedrooms':int(bedrooms.group(1)) if bedrooms else None,
            'fitment':raw.get('fitment') or None,'price_low':lo,'price_high':hi,'price_type':kind,'rent_type':rent_type,
            'raw':{k:v for k,v in raw.items() if k in RAW_FIELDS}}

def _text(element):return element.get_text(' ',strip=True) if element else ''
def _amount(text):
    m=re.search(r'([\d,]+(?:\.\d+)?)\s*(?:[-~–—]\s*([\d,]+(?:\.\d+)?))?',text)
    return (number(m.group(1)),number(m.group(2)) if m.group(2) else number(m.group(1))) if m else (None,None)
def _pagination(soup,dataset):
    for e in soup.select('[page-data]'):
        try:
            j=json.loads(e.get('page-data'));t=int(j['totalPage']);cur=int(j['curPage']) if j.get('curPage') else None
            if t>0:return t,cur
        except (ValueError,KeyError,TypeError):pass
    e=soup.select_one('.content__pg[data-totalpage]')
    if e:
        try:return int(e['data-totalpage']),int(e.get('data-curpage',1))
        except (TypeError,ValueError):pass
    return None,None

def parse_page(html,url,dataset,city):
    city=city_code(city)
    if dataset not in {'listing','rent'}:raise ValueError('unsupported dataset')
    soup=BeautifulSoup(html,'html.parser');body=soup.get_text(' ',strip=True)
    host=urlsplit(url).hostname or ''
    if 'hip.lianjia.com'==host or '/captcha' in urlsplit(url).path or (soup.select_one('.captcha,.geetest_panel,[id*=captcha]') and not soup.select_one('.sellListContent,.content__list')) or ('人机验证' in body and 'Click to verify' in body):
        return ParsedPage('ACTION_REQUIRED',error='CAPTCHA')
    if host=='clogin.lianjia.com' or (soup.select_one('input[type=password]') and not soup.select_one('.sellListContent,.content__list')):
        return ParsedPage('LOGIN_REQUIRED',error='LOGIN')
    public_url(url)
    prefix='/ershoufang/' if dataset=='listing' else '/zufang/'
    if host!=f'{city}.lianjia.com' or not urlsplit(url).path.startswith(prefix):
        return ParsedPage('PARSER_CHANGED',error='CITY_OR_CHANNEL_MISMATCH')
    container=soup.select_one('.sellListContent' if dataset=='listing' else '.content__list')
    if container is None:return ParsedPage('PARSER_CHANGED',error='MISSING_LIST_CONTAINER')
    empty=soup.select_one('.m-noresult,.content__empty,.content__list--empty')
    total,current=_pagination(soup,dataset)
    if empty and re.search('没有找到|暂无|无相关|没有相关',_text(empty)):
        return ParsedPage('EMPTY',total_pages=total,current_page=current,public_evidence=str(container)+str(empty))
    cards=container.select('li') if dataset=='listing' else container.select('.content__list--item')
    records=[]
    for card in cards:
        raw={'city':city}
        if dataset=='listing':
            a=card.select_one('.title a[data-housecode],a[data-housecode]')
            if not a:
                if card.select_one('.title'):return ParsedPage('PARSER_CHANGED',error='MISSING_LISTING_ID')
                continue
            raw.update(hhid=a.get('data-housecode'),title=_text(a),link=urljoin(url,a.get('href','')))
            pos=card.select('.positionInfo a');community=next((a for a in pos if '/xiaoqu/' in a.get('href','')),None)
            if community:
                raw['community']=_text(community);m=re.search(r'/xiaoqu/([^/]+)/?',community.get('href',''));raw['community_id']=m.group(1) if m else None
            if pos:raw.setdefault('community',_text(pos[0]))
            if len(pos)>1:raw['bizcircle']=_text(pos[-1])
            info=_text(card.select_one('.houseInfo'));raw['layout']=info
            m=re.search(r'([\d.]+)\s*(?:平米|㎡)',info);raw['area']=m.group(1) if m else None
            parts=[p.strip() for p in info.split('|')];raw['fitment']=parts[3] if len(parts)>3 else None
            lo,hi=_amount(_text(card.select_one('.totalPrice')));raw['total_price']=lo if lo==hi else None
            unit=card.select_one('.unitPrice');raw['unit_price']=unit.get('data-price') if unit else None
            raw['follow_text']=_text(card.select_one('.followInfo'))
            if not (raw['total_price'] and raw['area']):return ParsedPage('PARSER_CHANGED',error='INVALID_LISTING_FIELDS')
        else:
            a=card.select_one('.content__list--item--title a');ident=card.get('data-house_code')
            if not a or not ident:return ParsedPage('PARSER_CHANGED',error='MISSING_RENT_ID')
            raw.update(hhid=ident,title=_text(a),link=urljoin(url,a.get('href','')))
            des=card.select_one('.content__list--item--des');info=_text(des);raw['layout']=info
            m=re.search(r'([\d.]+)\s*(?:㎡|平米)',info);raw['area']=m.group(1) if m else None
            anchors=des.select('a') if des else []
            if len(anchors)>=3:raw.update(district=_text(anchors[0]),bizcircle=_text(anchors[1]),community=_text(anchors[2]))
            for ca in anchors:
                match=re.search(r'/xiaoqu/([^/]+)/?',ca.get('href',''))
                if match:raw['community_id']=match.group(1);raw['community']=_text(ca)
            lo,hi=_amount(_text(card.select_one('.content__list--item-price')))
            raw.update(rent_price_low=lo,rent_price_high=hi)
            if not(lo and raw['area']):return ParsedPage('PARSER_CHANGED',error='INVALID_RENT_FIELDS')
        try:records.append(normalize_record(raw,dataset,city))
        except ValueError:return ParsedPage('PARSER_CHANGED',error='INVALID_SOURCE_URL')
    if not records:return ParsedPage('PARSER_CHANGED',error='UNRECOGNIZED_CARDS')
    for e in container.select('script,form,input,iframe,button'):e.decompose()
    for e in container.find_all(True):
        for attr in list(e.attrs):
            if attr.lower().startswith('on'):del e[attr]
    next_link=soup.select_one('a[rel=next]') or next((a for a in soup.select('.page-box a,.content__pg a') if '下一页' in _text(a)),None)
    next_url=None
    if next_link and next_link.get('href'):
        try:next_url=public_url(urljoin(url,next_link['href']))
        except ValueError:pass
    return ParsedPage('LIST',records,total,current,next_url,str(container))
