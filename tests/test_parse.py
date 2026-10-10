import importlib.util
import pytest

def test_public_parser_available():
    assert importlib.util.find_spec('housequant.parse'), 'Missing shared public listing/rent parser'

def parser():
    from housequant import parse
    return parse

LISTING='''<ul class="sellListContent"><li class="extra LOGCLICKDATA clear"><div class="title"><a data-housecode="001" href="/ershoufang/001.html">测试公开房源</a></div><div class="positionInfo"><a href="/xiaoqu/c1/">小区A</a><a href="/ershoufang/area/">板块A</a></div><div class="houseInfo">2室1厅 | 100平米 | 南 | 精装</div><div class="totalPrice"><span>500</span>万</div><div class="unitPrice" data-price="50000"></div></li></ul><div class="page-box" page-data='{"totalPage":2,"curPage":1}'></div>'''
RENT='''<div class="content__list"><div data-house_code="R001" class="other content__list--item"><p class="content__list--item--title"><a href="/zufang/R001.html">整租·小区A 2室1厅</a></p><p class="content__list--item--des"><a href="/zufang/district/">区A</a><a href="/zufang/area/">板块A</a><a href="/xiaoqu/c1/">小区A</a>100㎡ / 南 / 2室1厅</p><span class="content__list--item-price"><em>3000-4000</em>元/月</span></div></div><div class="content__pg" data-totalpage="2" data-curpage="1"></div>'''

def test_reordered_attributes_and_classes_preserve_card():
    p=parser().parse_page(LISTING,'https://bj.lianjia.com/ershoufang/','listing','bj')
    assert p.state=='LIST' and p.total_pages==2 and p.current_page==1
    r=p.records[0]
    assert (r['source_listing_id'],r['community_id'],r['bedrooms'],r['price_low'])==('001','c1',2,500)
    assert r['source_url']=='https://bj.lianjia.com/ershoufang/001.html'

def test_rent_range_not_converted_to_midpoint():
    p=parser().parse_page(RENT,'https://sh.lianjia.com/zufang/','rent','sh')
    r=p.records[0]
    assert (r['price_low'],r['price_high'],r['price_type'])==(3000,4000,'range_monthly_yuan')
    assert r['rent_type']=='整租' and r['community_id']=='c1'

@pytest.mark.parametrize('html,url,state',[
 ('<div>人机验证 Click to verify</div>','https://hip.lianjia.com/captcha/','ACTION_REQUIRED'),
 ('<form><input type="password">请登录</form>','https://clogin.lianjia.com/','LOGIN_REQUIRED'),
 ('<ul class="sellListContent"></ul><div class="m-noresult">没有找到相关房源</div>','https://bj.lianjia.com/ershoufang/','EMPTY'),
 ('<html><h1>Something changed</h1></html>','https://bj.lianjia.com/ershoufang/','PARSER_CHANGED'),
])
def test_page_state_cannot_be_empty_success(html,url,state):
    assert parser().parse_page(html,url,'listing','bj').state==state

def test_missing_pagination_is_unknown_not_one():
    html=LISTING.split('<div class="page-box"')[0]
    assert parser().parse_page(html,'https://bj.lianjia.com/ershoufang/','listing','bj').total_pages is None

def test_incomplete_card_flags_parser_change():
    html=LISTING.replace('<span>500</span>','<span>未知价格</span>')
    assert parser().parse_page(html,'https://bj.lianjia.com/ershoufang/','listing','bj').state=='PARSER_CHANGED'

def test_stored_evidence_omits_account_header():
    html='<header>手机号13800000000 Cookie=private</header>'+LISTING
    p=parser().parse_page(html,'https://bj.lianjia.com/ershoufang/','listing','bj')
    assert '13800000000' not in p.public_evidence and 'private' not in p.public_evidence

def test_legacy_rent_unknown_interval_not_invented():
    x=parser().normalize_record({'hhid':'R1','title':'公寓A','rent_price':'3500','area':'50'},'rent','sh')
    assert x['price_type']=='undisclosed' and x['price_low'] is None

def test_relative_legacy_rent_link_has_canonical_city():
    x=parser().normalize_record({'hhid':'R1','link':'/zufang/R1.html','rent_type':'整租','rent_price':'3000','area':'80'},'rent','sh')
    assert x['source_url']=='https://sh.lianjia.com/zufang/R1.html'

@pytest.mark.parametrize('url',[
 'https://sh.lianjia.com/ershoufang/pg1/',
 'https://bj.lianjia.com/zufang/pg1/',
])
def test_page_import_rejects_wrong_city_or_channel(url):
    from housequant.parse import parse_page
    assert parse_page(LISTING,url,'listing','bj').state=='PARSER_CHANGED'
