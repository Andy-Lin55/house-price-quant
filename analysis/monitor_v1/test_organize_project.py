import csv, hashlib, json, os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPT=Path(__file__).with_name('organize_project.py')
CLEANER=Path(__file__).with_name('clean_daily.py')
OUT='00_项目导航'

class OrganizerTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def file(self,name,data='sample'):
  p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(data);return p
 def run_catalog(self):
  r=subprocess.run([sys.executable,str(SCRIPT),'--root',str(self.root)],capture_output=True,text=True)
  self.assertEqual(r.returncode,0,r.stdout+r.stderr)
  return json.loads((self.root/OUT/'catalog.json').read_text())
 def test_sources_preserved_and_relative_links_survive_project_move(self):
  p=self.file('data/raw/sh/房屋 A.csv','x\n1\n');before=(p.read_bytes(),p.stat().st_mtime_ns)
  catalog=self.run_catalog();row=next(r for r in catalog['files'] if r['path']==p.relative_to(self.root).as_posix())
  self.assertEqual(row['category'],'原始数据');self.assertEqual(row['sha256'],hashlib.sha256(b'x\n1\n').hexdigest())
  self.assertEqual((p.read_bytes(),p.stat().st_mtime_ns),before)
  self.assertFalse(row['href'].startswith(('/', 'file:', 'http:')))
  self.assertEqual((self.root/OUT/row['href']).resolve(),p.resolve()) if '%' not in row['href'] else None
  from urllib.parse import unquote
  self.assertEqual((self.root/OUT/unquote(row['href'])).resolve(),p.resolve())
  self.assertNotIn(str(self.root),json.dumps(catalog,ensure_ascii=False))
 def test_byte_duplicates_reported_without_merging_versions(self):
  self.file('data/raw/sh/a.csv','a\n1\n');self.file('data/raw/sh/b.csv','a\n1\n');self.file('data/raw/sh/c.csv','a\n2\n')
  self.run_catalog()
  with (self.root/OUT/'重复文件.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
  self.assertEqual({r['path'] for r in rows},{'data/raw/sh/a.csv','data/raw/sh/b.csv'})
  self.assertTrue((self.root/'data/raw/sh/c.csv').exists());self.assertEqual(len(rows),2)
 def test_credentials_profiles_symlinks_wal_and_own_outputs_excluded(self):
  self.file('.profiles/lianjia/data.json','private');self.file('data/raw/cookies.json','private');self.file('db/house.db-wal','private');self.file('data/raw/public.csv','ok')
  outside=Path(self.tmp.name).parent/(Path(self.tmp.name).name+'-outside');outside.write_text('not in project');self.addCleanup(outside.unlink)
  (self.root/'data/raw/link.csv').symlink_to(outside)
  paths={r['path'] for r in self.run_catalog()['files']}
  self.assertEqual(paths,{'data/raw/public.csv'})
  paths2={r['path'] for r in self.run_catalog()['files']};self.assertEqual(paths2,paths)
 def test_active_database_metadata_only_and_manual_handoff_preserved(self):
  p=self.root/'db/house.db';p.parent.mkdir();c=sqlite3.connect(p);c.execute('create table t(x)');c.commit()
  self.addCleanup(c.close);before=p.read_bytes()
  note=self.file(OUT+'/Agent交接/my_task.json','{"task":"human note"}');catalog=self.run_catalog()
  row=next(r for r in catalog['files'] if r['path']=='db/house.db')
  self.assertEqual(row['sha256'],'');self.assertEqual(row['hash_status'],'active_database_metadata_only')
  self.assertEqual(p.read_bytes(),before);self.assertEqual(note.read_text(),'{"task":"human note"}')
 def test_new_changed_deleted_files_and_unknowns_are_reflected(self):
  p=self.file('data/raw/sh/a.csv','first');self.file('loose.txt','unknown');first=self.run_catalog()
  self.assertEqual(next(r for r in first['files'] if r['path']=='loose.txt')['category'],'待归类')
  p.write_text('second');self.file('data/cleaned/daily/b.csv','b\n2');second=self.run_catalog()
  self.assertEqual(next(r for r in second['files'] if r['path']=='data/raw/sh/a.csv')['sha256'],hashlib.sha256(b'second').hexdigest())
  p.unlink();third=self.run_catalog();self.assertNotIn('data/raw/sh/a.csv',{r['path'] for r in third['files']})
 def test_html_escapes_untrusted_filenames_and_embedded_json(self):
  self.file('data/raw/sh/<img onerror=bad>.csv','data');self.run_catalog()
  html=(self.root/OUT/'首页.html').read_text()
  self.assertNotIn('<img onerror=bad>',html);self.assertNotIn('https://',html)
 def test_category_markdown_does_not_embed_filename_html(self):
  self.file('data/raw/sh/<img onerror=bad>.csv','data');self.run_catalog()
  md=(self.root/OUT/'02_原始数据/README.md').read_text()
  self.assertNotIn('<img onerror=bad>',md)
  self.assertIn('&lt;img',md)
 @unittest.skipUnless(os.name=='posix','fcntl local lock test')
 def test_second_local_writer_skips_without_overwriting_catalog(self):
  import fcntl
  self.file('data/raw/a.csv','a');self.run_catalog();p=self.root/OUT/'catalog.json';before=p.read_bytes()
  with (self.root/OUT/'._run.lock').open('a+b') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   r=subprocess.run([sys.executable,str(SCRIPT),'--root',str(self.root)],capture_output=True,text=True)
   self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['status'],'skipped')
   self.assertEqual(p.read_bytes(),before)
 def test_cleaning_entrypoint_refreshes_catalog_after_success(self):
  self.file('data/monitor/synced_example.csv','city,source_id,area,source_evidence_integrity\nsh,a,80,sha256_verified\n')
  code="import importlib.util;from pathlib import Path;s=importlib.util.spec_from_file_location('c',%r);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m.run(Path(%r))" % (str(CLEANER),str(self.root))
  r=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True)
  self.assertEqual(r.returncode,0,r.stdout+r.stderr)
  self.assertTrue((self.root/OUT/'catalog.json').exists(),'successful cleaning must refresh the organizer in the supplied root')
  catalog=json.loads((self.root/OUT/'catalog.json').read_text())
  self.assertIn('data/cleaned/daily/QUALITY.json',{r['path'] for r in catalog['files']})
  self.assertTrue((self.root/'data/cleaned/daily/synced_example.csv').exists())
if __name__=='__main__':unittest.main()
