import unittest, tempfile, importlib.util, hashlib
from pathlib import Path
spec=importlib.util.spec_from_file_location('positional_monitor',Path(__file__).with_name('monitor.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class PositionalCsvTests(unittest.TestCase):
 def fixture(self,text):
  temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
  root=Path(temporary.name);p=root/'data/raw/paid/community_listing_2007_2023_national.csv';p.parent.mkdir(parents=True);p.write_text(text,encoding='utf-8');return root,p
 def test_empty_columns_preserve_both_values_and_original_header(self):
  root,p=self.fixture(',城市,区域,\n17,上海,长宁,tail\n18,上海,长宁,\n');before=p.read_bytes()
  try:result=m.inspect_file(p,root)
  except ValueError as e:self.fail('unlabeled positional columns must be retained: '+str(e))
  profile=result['profiles'][0];cols=profile['columns']
  self.assertEqual(profile['rows'],2);self.assertEqual(len(cols),4);self.assertEqual(len(set(cols)),4)
  self.assertEqual(profile['header_mapping']['original'],['','城市','区域',''])
  expected=[dict(zip(cols,['17','上海','长宁','tail'])),dict(zip(cols,['18','上海','长宁','']))]
  self.assertEqual(profile['content_hash'],m.profile_rows('expected',cols,expected)['content_hash'])
  self.assertEqual(result['sha256'],hashlib.sha256(before).hexdigest());self.assertEqual(before,p.read_bytes())
 def test_named_duplicate_and_bad_width_still_rejected(self):
  for text in ['城市,城市\n上海,上海\n',',城市,\n17,上海,tail,extra\n',',城市,\n17,上海\n']:
   root,p=self.fixture(text)
   with self.assertRaises(ValueError):m.inspect_file(p,root)
 def test_stream_matches_list_including_empty_input(self):
  rows=[{'city':'sh','area':'0'},{'city':'bj','area':''}]
  self.assertEqual(m.profile_rows('same',['city','area'],rows),m.profile_rows('same',['city','area'],iter(rows)))
  self.assertEqual(m.profile_rows('empty',['city'],[]),m.profile_rows('empty',['city'],iter([])))
if __name__=='__main__':unittest.main()
