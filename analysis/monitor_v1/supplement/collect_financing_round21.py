from pathlib import Path
import csv,json,hashlib,datetime,requests
from bs4 import BeautifulSoup
ROOT=Path('/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant')
OUT=ROOT/'data/supplement/rolling/financing/2026-10-11-round21'
for d in ['raw','clean','evidence']: (OUT/d).mkdir(parents=True,exist_ok=True)
now=lambda:datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat()
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def writecsv(p,rows):
 fields=list(dict.fromkeys(k for row in rows for k in row))
 with p.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
url='https://shanghai.chinatax.gov.cn/tax/xwdt/ztzl/grsx/fwjy/csfclsx/202411/t474237.html'
r=requests.get(url,timeout=20);stamp=now();r.raise_for_status();r.encoding=r.apparent_encoding
raw=OUT/'raw/sh_sale_over2.html';raw.write_bytes(r.content)
txt=OUT/'raw/sh_sale_over2.txt';text=BeautifulSoup(r.text,'html.parser').get_text(' ',strip=True);txt.write_text(text,encoding='utf-8')
assert '2026-04-20' in text and '不包括本次转让缴纳的增值税' in text
bjstamp=now();bjurl='https://ghzrzyw.beijing.gov.cn/budongchandengji/bdc_bdcdjbsfw/bsfw_bdcyfsf/'
bjtext='''工具读取证据节选，原始HTML未取得。2026-10-11工具open返回官方页面；直接HTTP403停止。
不动产登记收费标准明细表。依据财税〔2016〕79号、发改价格规〔2016〕2559号、财税〔2019〕45号等。
转移登记 | 住宅类（含平房住宅类、与房屋配套的车库、车位、储藏室等） | 80元/件 | 一本以上，每增加一本证书加收证书工本费10元。
廉租住房、公共租赁住房、经济适用住房和棚户区改造安置住房 | 0元/件 | 一本以上，每增加一本证书加收证书工本费10元。
抵押权登记 | 首次登记、最高额抵押权确定登记、转移登记 | 住宅类 | 80元/件 | 登记证明不收工本费。
不动产登记费按件定额收取。申请人以一个不动产单元提出一个不动产权利事项的登记申请，并完成一次登记的为一件。
按规定需由当事各方共同申请不动产登记的，不动产登记费由登记为不动产权利人的一方缴纳。
不动产抵押权登记，登记费由登记为抵押权人的一方缴纳。
房地产开发企业不得把新建商品房办理首次登记的登记费，以及因提供测绘资料所产生的测绘费等其他费用转嫁给购房人承担。
向购房人提供抵押贷款的商业银行，不得把办理抵押权登记的费用转嫁给购房人承担。
'''
bjp=OUT/'raw/bj_registration_tool_excerpt.txt';bjp.write_text(bjtext,encoding='utf-8')
manifest=[dict(source_id='sh_tax_sale_basis_20260420_round21',source_url=url,local_file=str(raw.relative_to(ROOT)),sha256=sha(raw),text_file=str(txt.relative_to(ROOT)),text_sha256=sha(txt),collected_at=stamp,available_at=stamp,published_at='2026-04-20 13:48',retrieval_method='public_http_html',http_status=200,original_file_obtained=1,is_excerpt=0,historical_release_verified=0,strict_pit_eligible=0),dict(source_id='bj_registry_current_table_round21',source_url=bjurl,local_file=str(bjp.relative_to(ROOT)),sha256=sha(bjp),collected_at=bjstamp,available_at=bjstamp,published_at='',retrieval_method='web_tool_open_text',http_status=403,original_file_obtained=0,is_excerpt=1,historical_release_verified=0,strict_pit_eligible=0)]
rows=[]
def add(city,policy,rule,typ,value,unit,app,evidence,formula='',sup=''):
 m=manifest[0 if city=='sh' else 1]
 rows.append(dict(city=city,policy_id=policy,rule_id=rule,policy_type=typ,published_at=m['published_at'],issued_at='',effective_date='',expiry_date='',collected_at=m['collected_at'],available_at=m['available_at'],historical_release_verified=0,strict_pit_eligible=0,source_id=m['source_id'],source_url=m['source_url'],supporting_source_ids=sup,value=value,unit=unit,applicability=app,status_asof='official_service_guidance_observed_at_collection',verification_note='服务指南现采证据；publication不代替生效日期。非个人核税、审批或真实合同。',evidence_text=evidence,calculation_formula=formula,personal_bank_quote='',personal_eligibility='',vintage='2026-10-11',supersession_note='',retrieval_method=m['retrieval_method'],original_file_obtained=m['original_file_obtained'],is_excerpt=m['is_excerpt'],evidence_path=m.get('text_file',m['local_file'])))
app='上海个人转让住房个税核算；该指南适用购入满2年住房，不替代满五唯一等免征或核定征税条件。'
add('sh','sh_sale_tax_income_basis_20260420','income_excludes_vat','sale_income_tax_basis','excluded','VAT_component',app,'个人转让房屋的个人所得税应税收入不含增值税。','taxable_sale_income=consideration-VAT_included_in_consideration')
add('sh','sh_sale_tax_income_basis_20260420','purchase_vat_in_original_cost','sale_income_tax_original_cost','included','VAT_component',app,'其取得房屋时所支付价款中包含的增值税计入财产原值。')
add('sh','sh_sale_tax_income_basis_20260420','sale_vat_not_double_deducted','sale_income_tax_deductible_taxes','excluded','VAT_component',app,'计算转让所得时可扣除的税费不包括本次转让缴纳的增值税。','deductible_transfer_taxes excludes transfer_VAT; do not subtract VAT again')
add('sh','sh_sale_tax_income_basis_20260420','deductible_cost_receipts_evidence','sale_income_tax_documentation','documented','rule',app+'具体扣除额须税务认可，不自动把中介或装修估算值算成扣除。','原购房发票、合同及契税等相关税费凭证；住房装修费用发票、装修合同装修清单；银行贷款合同、银行贷款利息结算清单；转让过程中实际支付的手续费、公证费等费用凭证和税单。')
add('bj','bj_registration_current_service','residential_transfer_fee','title_transfer_registration_fee',80,'CNY_per_completed_registration_item','北京住宅类不动产转移登记；普通适用80元/件。政策保障住房等免收费类型另判，不是每次交易固定总费用。一个不动产单元+一个权利事项+完成一次登记为一件。','转移登记住宅类80元/件；廉租、公租、经济适用及棚改安置住房0元/件。')
add('bj','bj_registration_current_service','extra_certificate_cost','title_registration_extra_certificate_fee',10,'CNY_per_extra_certificate','北京住宅转移登记，超过一本每增加一本证书；非对第一本再收费。','一本以上，每增加一本证书加收证书工本费10元。','extra_certificate_fee=10*max(certificate_count-1,0)')
add('bj','bj_registration_current_service','joint_transfer_right_holder_pays','title_registration_fee_payer','registered_right_holder','party','北京按规定由各方共同申请的转移登记，登记为权利人的一方缴纳。','按规定需由当事各方共同申请不动产登记的，不动产登记费由登记为不动产权利人的一方缴纳。')
add('bj','bj_registration_current_service','mortgage_fee_not_buyer','mortgage_registration_fee_payer','mortgagee_no_bank_pass_through','party','北京抵押权登记费由抵押权人支付；商业银行不得转嫁给购房人。未新增80元到购房人资产配置成本。','不动产抵押权登记，登记费由登记为抵押权人的一方缴纳；商业银行不得把办理抵押权登记费用转嫁给购房人承担。')
add('bj','bj_registration_current_service','developer_first_registration_not_buyer','developer_first_registration_fee_payer','developer_no_pass_through','party','新建商品房开发企业首次登记费及提供测绘资料等费用不得转嫁给购房人，不影响购房人自己转移登记的适用收费。','房地产开发企业不得把新建商品房办理首次登记的登记费，以及因提供测绘资料所产生的测绘费等其他费用转嫁给购房人承担。')
old=list(csv.DictReader((ROOT/'data/monitor/synced_financing_policies.csv').open(encoding='utf-8-sig')))
oldkeys={(x['city'],x['policy_id'],x['rule_id']) for x in old}
assert not any((x['city'],x['policy_id'],x['rule_id']) in oldkeys for x in rows)
writecsv(OUT/'clean/financing_policies.csv',rows);writecsv(OUT/'SOURCE_MANIFEST.csv',manifest)
writecsv(OUT/'evidence/existing_rules_dedup.csv',[dict(existing_count=len(old),new_count=len(rows),exact_key_overlap=0,existing_rates_not_repeated='20% actual_profit;1% assessed_gross;0% five_year_only_home')])
(OUT/'raw/fetch_results.json').write_text(json.dumps([dict(url=url,status=200,bytes=len(r.content),collected_at=stamp),dict(url=bjurl,status=403,bytes=2471,observed_at='',observed_date='2026-10-11',time_precision='date_only_exact_request_timestamp_not_retained',limitation='prior direct HTTP403; stopped; no bypass; tool excerpt only')],ensure_ascii=False,indent=2),encoding='utf-8')
(OUT/'README.md').write_text('''# 融资税费补充 round21
新增9条结构化规则：上海4条个税计算与凭证定义，北京5条登记收费及承担方规则。原91条20%/1%/免征等税率不重复。
上海2026-04-20指南原HTML+全文提取200；该URL目录202411不能当发布日期，采用正文日期。北京官方动态办事收费表工具可读，直接HTTP403停止，只存工具节选，不冒充原HTML。工具读取日不能当规则生效日。已存来源均SHA256。
北京80元按一不动产单元一权利事项完成登记为一件，保障住房等减免须另判；增加证书10元。银行抵押登记费、开发商首次登记费不可自动转嫁给购房人，不计入其固定成本。
上海个税应税收入不含VAT；购买价款所含VAT计入原值；转让VAT不得再作扣除。凭证列表说明所需资料，并未批准任何家庭扣除额。满2年路径通常VAT免征，不把定义误作仍需缴VAT。
印花税2008条款与2022衔接附件、个人土地增值税及更详尽合理费用限额仍待后续专项核验；本轮未结构化这些旧法规则。没有家庭资料/银行审批报价。未设个人资格或数值；历史发布版本均0，available_at用采集时刻。动态服务表未独立证明历史不可变版本或未来不修订。
''',encoding='utf-8')
(OUT/'VALIDATION.json').write_text(json.dumps(dict(new_rules=len(rows),by_city={'sh':4,'bj':5},existing_count=len(old),exact_key_overlap=0,all_manifest_sha_pass=all(sha(ROOT/m['local_file'])==m['sha256'] for m in manifest),original_html_sources=1,tool_excerpt_sources=1,strict_pit_rows=0,personal_values_filled=0,effective_dates_inferred=0),ensure_ascii=False,indent=2),encoding='utf-8')
print(OUT);print('new rules',len(rows));print(json.dumps(manifest,ensure_ascii=False))
