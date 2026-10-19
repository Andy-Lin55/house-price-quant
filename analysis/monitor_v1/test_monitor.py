import csv, importlib.util, json, sqlite3, tempfile, unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('monitor',Path(__file__).with_name('monitor.py'))
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class MonitorTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
  (self.root/'db').mkdir(); (self.root/'data/raw/bj').mkdir(parents=True)
  clean=self.root/'data/supplement/base/clean'; clean.mkdir(parents=True)
  names=['真实成交标签','房屋与小区统一标识','历史时点可见性','家庭配置与约束','可比整租和净租金','区域人口收入就业','竞争住宅供应','规划与通勤','小区和房屋质量','流动性历史','真实融资与税费','学区及公共服务','地产股因子历史版本']
  m.write_csv(clean/'model_data_gap_register.csv',[dict(priority='P0',data=n,status='缺失',evidence='',requirement='required',model_use='',owner='test') for n in names])
  self.db=self.root/'db/house.db'
  c=sqlite3.connect(self.db); c.execute('CREATE TABLE transaction_observation (city TEXT, community_id TEXT, transaction_date TEXT, price REAL, source_url TEXT)'); c.commit(); c.close()
 def tearDown(self): self.temp.cleanup()
 def test_national_aggregate_is_inventoried_but_not_household_gap_evidence(self):
  national=self.root/'data/raw/paid/community_listing_2007_2023_national.csv'
  national.parent.mkdir(parents=True)
  m.write_csv(national,[{'city':'更多数据，尽在“马克数据网”','area':'80','bedrooms':'2','build_year':'2001','floor':'3','period':'2020','available_at':'2026','vintage':'v','source':'export'}])
  listing=self.root/'data/raw/bj/listing.csv'
  m.write_csv(listing,[dict(city='bj',area='80',bedrooms='2',build_year='2001',floor='3',source_listing_id='a')])
  raw=national.read_bytes()
  m.run(self.root)
  result=m.load(self.root/'data/monitor/latest.json',{})
  for domain in ['physical','liquidity']:
   gap=next(g for g in result['gaps'] if g['domain']==domain)
   self.assertEqual(gap['evidence_cities'],'bj')
   self.assertEqual(gap['evidence_sources'],1)
   self.assertEqual(gap['minimum_field_checks']['basic_physical_fields'],1)
  vintage=next(g for g in result['gaps'] if g['domain']=='vintage')
  self.assertEqual(vintage['evidence_sources'],0)
  inventory=m.load(self.root/'data/monitor/state.json',{})['files']
  self.assertEqual(inventory['data/raw/paid/community_listing_2007_2023_national.csv']['profiles'][0]['rows'],1)
  self.assertEqual(national.read_bytes(),raw)
 def test_baseline_no_change_and_sources_untouched(self):
  p=self.root/'data/raw/bj/listing.csv'; m.write_csv(p,[dict(city='bj',hhid='1',community='A',area='100',total_price='300')])
  before=(p.read_bytes(),self.db.read_bytes(),p.stat().st_mtime_ns)
  first=m.run(self.root); second=m.run(self.root)
  self.assertTrue(first['baseline']); self.assertEqual(second['changed_files'],0)
  self.assertEqual(before,(p.read_bytes(),self.db.read_bytes(),p.stat().st_mtime_ns))
 def test_same_row_count_update_detected_in_csv_and_sqlite(self):
  p=self.root/'data/raw/bj/listing.csv'; m.write_csv(p,[dict(city='bj',community='A',price='300')]); m.run(self.root)
  m.write_csv(p,[dict(city='bj',community='A',price='290')])
  c=sqlite3.connect(self.db); c.execute("INSERT INTO transaction_observation VALUES ('bj','C','2020-01-01',300,'official')"); c.commit(); c.close(); m.run(self.root)
  c=sqlite3.connect(self.db); c.execute('UPDATE transaction_observation SET price=280'); c.commit(); c.close()
  result=m.run(self.root); self.assertEqual(result['changed_files'],1)
  event=m.load(self.root/'data/monitor/latest.json',{})['events'][0]
  self.assertEqual(event['changes'][0]['delta_rows'],0)
 def test_empty_transaction_table_not_evidence(self):
  m.run(self.root); gaps=m.load(self.root/'data/monitor/latest.json',{})['gaps']
  g=next(g for g in gaps if g['domain']=='transaction')
  self.assertEqual(g['evidence_sources'],0); self.assertFalse(g['auto_closed'])
 def test_malformed_csv_deferred_not_accepted(self):
  p=self.root/'data/raw/bj/bad.csv'; p.write_text('city,price\nbj,1,extra\n')
  result=m.run(self.root); self.assertEqual(result['status'],'partial')
  state=m.load(self.root/'data/monitor/state.json',{})
  self.assertEqual(state['files']['data/raw/bj/bad.csv']['status'],'deferred')
 def test_vintage_union_preserves_conflicts_and_lineage(self):
  row=dict(city='sh',district='浦东',year=2023,metric='population',value='100',unit='万人',vintage='2024')
  a=self.root/'data/supplement/a/clean'; b=self.root/'data/supplement/b/clean'; a.mkdir(parents=True); b.mkdir(parents=True)
  m.write_csv(a/'d.csv',[row]); m.write_csv(b/'d.csv',[row,{**row,'value':'101'},{**row,'value':'99','vintage':'2023'}])
  result=m.run(self.root); self.assertEqual(result['sync']['district_rows'],3)
  self.assertEqual(result['sync']['district_value_conflicts'],2)
  with (self.root/'data/monitor/synced_district_fundamentals.csv').open(encoding='utf-8-sig') as f: rows=list(csv.DictReader(f))
  same=next(r for r in rows if r['value']=='100'); self.assertEqual(len(json.loads(same['lineage_files'])),2)
 def test_deleted_sources_and_secrets_excluded(self):
  secret=self.root/'data/raw/bj/cookies.json'; secret.write_text('[{"password":"private"}]')
  p=self.root/'data/raw/bj/listing.csv'; m.write_csv(p,[dict(city='bj',price='1')]); m.run(self.root)
  p.unlink(); result=m.run(self.root); self.assertEqual(result['changed_files'],1)
  state=m.load(self.root/'data/monitor/state.json',{}); self.assertNotIn('data/raw/bj/cookies.json',state['files'])
 def test_attempt_cooldown(self):
  m.record_attempt(self.root,'planning','blocked','temporarily unavailable'); m.run(self.root)
  task=next(t for t in m.load(self.root/'data/monitor/supplement_tasks.json',[]) if t['task_id']=='planning')
  self.assertFalse(task['due'])
 def test_wal_reader_sees_only_committed_rows(self):
  writer=sqlite3.connect(self.db); writer.execute('PRAGMA journal_mode=WAL')
  writer.execute("INSERT INTO transaction_observation VALUES ('bj','C','2020-01-01',300,'official')"); writer.commit()
  writer.execute("INSERT INTO transaction_observation VALUES ('bj','D','2020-01-02',400,'official')")
  m.run(self.root)
  state=m.load(self.root/'data/monitor/state.json',{})
  self.assertEqual(state['files']['db/house.db']['profiles'][0]['rows'],1)
  writer.commit(); m.run(self.root); writer.close()
  state=m.load(self.root/'data/monitor/state.json',{})
  self.assertEqual(state['files']['db/house.db']['profiles'][0]['rows'],2)
  c=sqlite3.connect((self.root/'db/portable/house_latest.db').resolve().as_uri()+'?mode=ro',uri=True)
  self.assertEqual(c.execute('PRAGMA journal_mode').fetchone()[0],'delete')
  self.assertEqual(c.execute('SELECT COUNT(*) FROM transaction_observation').fetchone()[0],2);c.close()
 def test_manifest_mismatch_flagged(self):
  d=self.root/'data/supplement/provenance'; d.mkdir(parents=True); p=d/'evidence.htm'; p.write_text('official content')
  m.write_csv(d/'SOURCE_MANIFEST.csv',[dict(source_id='official',local_file=str(p),sha256='wrong')])
  result=m.run(self.root); self.assertEqual(result['status'],'partial')
  checks=m.load(self.root/'data/monitor/source_integrity.json',{})
  self.assertFalse(checks['checks'][0]['passed'])
 def test_nested_lowercase_manifest_relative_path(self):
  d=self.root/'data/supplement/nested'; (d/'raw').mkdir(parents=True); p=d/'raw/page.html'; p.write_text('official content')
  m.write_csv(d/'source_manifest.csv',[dict(source_id='official',local_file='raw/page.html',sha256=m.sha(p.read_bytes()))])
  result=m.run(self.root); self.assertEqual(result['status'],'ok')
  checks=m.load(self.root/'data/monitor/source_integrity.json',{})
  self.assertTrue(checks['checks'][0]['passed']); self.assertEqual(checks['verified_source_ids'],['official'])
 def test_only_prices_external_all_nonprice_collection_owned(self):
  m.run(self.root); tasks=m.load(self.root/'data/monitor/supplement_tasks.json',[])
  self.assertEqual([t['task_id'] for t in tasks if t['action']=='external_collection'],['transaction'])
  for domain in ('rent','community','liquidity','physical','financing','supply'):
   task=next(t for t in tasks if t['task_id']==domain)
   self.assertEqual(task['action'],'public_research'); self.assertIn('本工作流',task['owner'])
 def test_json_manifest_sources_shape(self):
  d=self.root/'data/supplement/json';d.mkdir(parents=True);p=d/'page.html';p.write_text('evidence')
  m.write_json(d/'source_manifest.json',{'sources':[dict(source_id='page',local_file='page.html',local_fileSHA256=m.sha(p.read_bytes()))]})
  m.run(self.root);checks=m.load(self.root/'data/monitor/source_integrity.json',{})
  self.assertEqual(checks['verified_source_ids'],['page'])
 def test_monthly_supply_periods_not_false_value_conflicts(self):
  d=self.root/'data/supplement/supply/clean';d.mkdir(parents=True)
  row=dict(city='sh',district='全市',year='2025',metric='supply',unit='万平方米',vintage='2026')
  m.write_csv(d/'supply.csv',[{**row,'period':'2025-02','value':'10'},{**row,'period':'2025-03','value':'20'}])
  result=m.run(self.root);self.assertEqual(result['sync']['district_value_conflicts'],0)
 def test_recorded_fetch_failure_not_manifest_path_error(self):
  d=self.root/'data/supplement/blocked';d.mkdir(parents=True)
  m.write_csv(d/'SOURCE_MANIFEST.csv',[dict(source_id='blocked',local_file='',sha256='',error='HTTP 403')])
  result=m.run(self.root);self.assertEqual(result['status'],'ok')
  checks=m.load(self.root/'data/monitor/source_integrity.json',{});self.assertEqual(checks['checks'][0]['status'],'recorded_fetch_failure')
  self.assertEqual(checks['verified_source_ids'],[])
 def test_public_financing_and_release_evidence_kept_separate(self):
  d=self.root/'data/supplement/policies/clean';d.mkdir(parents=True)
  m.write_csv(d/'policies.csv',[dict(city='sh',policy_id='deed-tax',policy_type='tax',rule_id='first-small',value='1',unit='%',effective_date='2024-12-01',source_id='official',published_at='2024-11-13',available_at='2026-10-10',historical_release_verified='0',period='2024-12',vintage='2026-10-10')])
  m.write_csv(d/'releases.csv',[dict(city='sh',release_id='release',metric='population',value='100',unit='万人',period='2023',published_at='2024-03-01',available_at='2026-10-10',historical_release_verified='0',vintage='2026-10-10')])
  result=m.run(self.root)
  self.assertEqual(result['sync']['financing_policy_rows'],1);self.assertEqual(result['sync']['historical_release_rows'],1)
  self.assertEqual(result['sync']['planning_rows'],0);self.assertEqual(result['sync']['district_rows'],0)
  gaps=m.load(self.root/'data/monitor/latest.json',{})['gaps'];g=next(g for g in gaps if g['domain']=='financing')
  self.assertEqual(g['evidence_sources'],1);self.assertNotEqual(g['current_status'],'待个人输入或实际报价')
  self.assertFalse(g['auto_closed']);self.assertIn('银行审批报价',g['next_required'])
  vintage=next(g for g in gaps if g['domain']=='vintage');self.assertEqual(vintage['minimum_field_checks']['verified_release'],0)

 def test_physical_and_services_do_not_become_identity_or_planning(self):
  d=self.root/'data/supplement/physical/clean';d.mkdir(parents=True)
  row=dict(city='sh',community='A',entity_level='community',verification_scope='source_reported',elevator_as_reported='',parking_as_reported='100',tenure_as_reported='70年',address='A路',build_year='2000',source_id='page',vintage='2026-10-10')
  m.write_csv(d/'physical_attributes.csv',[row,row])
  m.write_csv(d/'services_rules.csv',[dict(city='bj',service_record_id='policy',service_type='education',academic_year='2026',rule_type='occupancy',conditions='六年一个学位',source_id='official',vintage='2026-10-10')])
  result=m.run(self.root)
  self.assertEqual(result['sync']['physical_attribute_rows'],1);self.assertEqual(result['sync']['services_rule_rows'],1)
  self.assertEqual(result['sync']['community_attribute_rows'],0);self.assertEqual(result['sync']['planning_rows'],0)
  gaps=m.load(self.root/'data/monitor/latest.json',{})['gaps']
  s=next(g for g in gaps if g['domain']=='services');self.assertEqual(s['evidence_sources'],1);self.assertFalse(s['auto_closed'])
  self.assertIn('门牌',s['next_required'])

 def test_draft_station_relations_not_extra_announcement_events(self):
  d=self.root/'data/supplement/planning/clean';d.mkdir(parents=True)
  event=dict(city='sh',project_id='phase1',event_id='draft',event_type='draft_route_consultation',event_date='2020-12-16',vintage='2026-10-10')
  m.write_csv(d/'transit_events.csv',[event])
  m.write_csv(d/'transit_planned_stations.csv',[dict(city='sh',project_id='phase1',event_id='draft',station_order=str(i),station_name_temporary='Station'+str(i),latitude='',longitude='',coordinate_system='',vintage='2026-10-10') for i in range(3)])
  result=m.run(self.root)
  self.assertEqual(result['sync']['planning_rows'],1);self.assertEqual(result['sync']['planned_station_rows'],3)

 def test_rental_exposure_not_merged_as_sale_history(self):
  d=self.root/'data/supplement/liquidity/clean';d.mkdir(parents=True)
  rows=[dict(city='sh',community='A',address='A路',build_year='2000',source_listing_id='same-platform-id',source_snapshot_at='2026-10-11',listing_type=kind,source_id=kind,vintage='2026-10-11') for kind in ('rent','sale','unknown')]
  m.write_csv(d/'listing_nonprice_observations.csv',rows)
  result=m.run(self.root)
  self.assertEqual(result['sync']['listing_nonprice_rows'],2);self.assertEqual(result['sync']['rental_exposure_rows'],1)
  self.assertEqual(result['sync']['community_attribute_rows'],0)
  with (self.root/'data/monitor/synced_rental_exposure_observations.csv').open(encoding='utf-8-sig') as f:r=list(csv.DictReader(f))
  self.assertEqual(r[0]['listing_type'],'rent')

 def test_platform_community_summary_remains_separate(self):
  d=self.root/'data/supplement/liquidity/clean';d.mkdir(parents=True)
  m.write_csv(d/'community_liquidity_observations.csv',[dict(city='sh',community='A',metric='platform_90d_deals',value='4',source_snapshot_at='2026-10-11',source_id='platform',vintage='2026-10-11')])
  result=m.run(self.root)
  self.assertEqual(result['sync']['community_liquidity_rows'],1)
  self.assertEqual(result['sync']['district_rows'],0)
  self.assertEqual(result['sync']['listing_nonprice_rows'],0)

 def test_developer_versions_not_housing_macro_or_verified_vintage(self):
  d=self.root/'data/supplement/developer/clean';d.mkdir(parents=True)
  m.write_csv(d/'developer_financial_versions.csv',[dict(ts_code='600048.SH',statement='income',ann_date='2024-04-01',f_ann_date=ann,end_date='2023-12-31',report_type='1',update_flag=flag,available_at='2026-10-11',historical_release_verified='0',vintage='2026-10-11',revenue=value) for ann,flag,value in [('2024-04-01','0','100'),('2025-04-01','1','90')]])
  result=m.run(self.root)
  self.assertEqual(result['sync']['developer_financial_rows'],2)
  self.assertEqual(result['sync']['district_rows'],0)
  self.assertEqual(result['sync']['historical_release_rows'],0)
  with (self.root/'data/monitor/synced_developer_financial_versions.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
  self.assertEqual({r['revenue'] for r in rows},{'100','90'})
  self.assertTrue(all(r['historical_release_verified']=='0' and r['available_at']=='2026-10-11' for r in rows))

 def test_source_reported_date_conflict_survives_union(self):
  d=self.root/'data/supplement/planning/clean';d.mkdir(parents=True)
  m.write_csv(d/'transit_events.csv',[dict(city='sh',project_id='station',event_id='opening',event_type='actual_opening',event_date='2024-09-28',value_conflict='1',conflict_resolution_scope='source body also reports 2024-09-30',available_at='2026-10-11')])
  result=m.run(self.root)
  with (self.root/'data/monitor/synced_planning_events.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
  self.assertEqual(rows[0]['value_conflict'],'1')
  self.assertIn('2024-09-30',rows[0]['conflict_resolution_scope'])

 def test_permits_remain_separate_from_supply_stock_and_preserve_versions(self):
  a=self.root/'data/supplement/permit/clean';b=self.root/'data/supplement/export/clean'
  a.mkdir(parents=True);b.mkdir(parents=True)
  row=dict(city='sh',permit_id='license1',project_name='Example',issued_at='2026-10-10',source_id='official',vintage='2026-10-11',residential_scope_verification='unknown',approved_units='',historical_release_verified='0')
  m.write_csv(a/'permits.csv',[row,{**row,'vintage':'2026-10-12','residential_scope_verification':'explicit_residential_project_name'}])
  m.write_csv(b/'permits.csv',[row])
  result=m.run(self.root)
  self.assertEqual(result['sync']['presale_permit_rows'],2)
  self.assertEqual(result['sync']['district_rows'],0);self.assertEqual(result['sync']['planning_rows'],0)
  with (self.root/'data/monitor/synced_presale_permits.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
  old=next(x for x in rows if x['vintage']=='2026-10-11')
  self.assertEqual(old['residential_scope_verification'],'unknown');self.assertEqual(old['approved_units'],'')
  self.assertEqual(len(json.loads(old['lineage_files'])),2)
  self.assertIn('获批许可不是在售住房或待售库存',(self.root/'data/monitor/LATEST.md').read_text())

 def test_verified_audit_corrects_derived_vintage_without_editing_source(self):
  d=self.root/'data/supplement/source/clean';d.mkdir(parents=True)
  p=d/'annual.csv';m.write_csv(p,[dict(city='sh',year='2023',metric='income',value='10',unit='元',source_id='old',available_at='2024-03-01',historical_release_verified='1',vintage='old')]);before=p.read_bytes()
  a=self.root/'data/supplement/audit/evidence';a.mkdir(parents=True);f=a/'strict_pit_admission.csv'
  m.write_csv(f,[dict(source_file=str(p.relative_to(self.root)),source_file_sha256=m.sha(before),city='sh',year='2023',metric='income',source_id='old',strict_pit_eligible='0',actual_evidence_collected_at='2026-10-10T14:00:00+08:00',gate_reason='no historical snapshot')])
  m.write_csv(a.parent/'SOURCE_MANIFEST.csv',[dict(source_id='audit',local_file='evidence/strict_pit_admission.csv',sha256=m.sha(f.read_bytes()))])
  result=m.run(self.root);self.assertEqual(result['sync']['audited_historical_rows'],1);self.assertEqual(p.read_bytes(),before)
  with (self.root/'data/monitor/synced_audited_city_annual.csv').open(encoding='utf-8-sig') as h:row=list(csv.DictReader(h))[0]
  self.assertEqual(row['historical_release_verified'],'0');self.assertEqual(row['available_at'],'2026-10-10T14:00:00+08:00')
  self.assertEqual(row['historical_release_verified_as_reported'],'1');self.assertEqual(row['available_at_as_reported'],'2024-03-01')
  m.write_csv(p,[dict(city='sh',year='2023',metric='income',value='11',unit='元',source_id='old',available_at='2024-03-01',historical_release_verified='1',vintage='old')])
  stale=m.run(self.root);self.assertEqual(stale['status'],'partial');self.assertIn('re-audit required',stale['sync']['errors'][0]['error'])

if __name__=='__main__': unittest.main()
