#!/usr/bin/env python3
"""Read-only project catalog; writes only 00_项目导航. No source moves or deletions."""
import argparse, collections, csv, hashlib, html, io, json, os, re, tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

OUT='00_项目导航'
ROOT=Path(__file__).resolve().parents[2]
SKIP={'backups','migration_archive','build','node_modules','__pycache__','venv'}
SENSITIVE=re.compile(r'cookie|credential|password|secret|token|session|auth|browser.?profile',re.I)
CATEGORIES={'原始数据':'02_原始数据','清洗与合并':'03_清洗与合并','补充证据':'04_补充证据','报告与验收':'05_报告与验收','数据库与导出':'06_数据库与导出','程序与协作':'07_程序与协作','待归类':'08_待归类'}
TOPICS=[('rent','租金'),('physical','房屋属性'),('community','小区与身份'),('liquidity','属性与流动性'),('district','区域需求'),('supply','住宅供应'),('presale','住宅供应'),('transit','规划交通'),('planning','规划交通'),('metro','规划交通'),('financing','融资税费'),('services','公共服务'),('vintage','历史版本'),('developer','开发商'),('macro','宏观'),('transaction','挂牌成交'),('listing','挂牌成交'),('anjuke','挂牌成交'),('fang','挂牌成交')]

def atomic(path,text):
 path.parent.mkdir(parents=True,exist_ok=True)
 fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='._')
 try:
  with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(text);f.flush();os.fsync(f.fileno())
  os.replace(tmp,path)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def load(path,default):
 try:return json.loads(path.read_text(encoding='utf-8'))
 except (FileNotFoundError,ValueError):return default
def csv_text(rows,fields):
 s=io.StringIO();s.write('\ufeff');w=csv.DictWriter(s,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows);return s.getvalue()
def category(rel):
 if rel.startswith(('data/raw/','data/evidence/')):return '原始数据'
 if rel.startswith(('data/cleaned/','data/processed/','data/monitor/synced_')):return '清洗与合并'
 if rel.startswith('data/supplement/'):return '补充证据'
 if rel.startswith(('db/','exports/')):return '数据库与导出'
 if rel.startswith(('data/monitor/','docs/')) or rel.endswith(('.md','.html','.htm','.pdf','.xlsx','.xls','.ipynb')) or '/audits/' in rel or '/qa/' in rel:return '报告与验收'
 if rel.startswith(('analysis/','crawler/','housequant/','tests/')) or Path(rel).suffix in {'.py','.toml','.ini','.lock'}:return '程序与协作'
 return '待归类'
def topic(rel):
 n=rel.lower();return next((v for k,v in TOPICS if k in n),'通用')
def manifest_for(path,root):
 if not path.relative_to(root).as_posix().startswith('data/supplement/'):return ''
 for parent in path.parents:
  if parent==root:break
  p=parent/'SOURCE_MANIFEST.csv'
  if p.is_file() and not p.is_symlink():return p.relative_to(root).as_posix()
 return ''
def discover(root):
 for base,dirs,files in os.walk(root,followlinks=False):
  dirs[:]=sorted(d for d in dirs if d!=OUT and d not in SKIP and not d.startswith('.') and not d.endswith('.egg-info') and not SENSITIVE.search(d) and not (Path(base)/d).is_symlink())
  for name in sorted(files):
   p=Path(base)/name
   if name.startswith('.') or SENSITIVE.search(name) or name.endswith(('-wal','-shm','-journal','.pyc','.tmp','.lock')) or p.is_symlink():continue
   if p.is_file():yield p
@contextmanager
def lock(out):
 with (out/'._run.lock').open('a+b') as f:
  if os.name=='nt':
   import msvcrt
   f.seek(0);f.write(b'0');f.flush();f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
  else:
   import fcntl
   fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  yield

def build_html(catalog):
 # JSON is data, not source HTML; no document-supplied scripts are evaluated.
 data=json.dumps(catalog['files'],ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
 at=html.escape(catalog['at']);count=len(catalog['files']);duplicates=catalog['duplicate_groups'];review=catalog['review_count']
 return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>房产研究 · 项目导航</title>
<style>*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#15283c;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1400px;margin:auto;padding:36px 28px}h1{font-size:30px;margin:5px 0}p{color:#526477}.tag{font-size:12px;letter-spacing:2px;color:#52708f}.cards{display:flex;flex-wrap:wrap;gap:12px;margin:25px 0}.card{background:white;border:1px solid #dce3eb;padding:16px 22px;border-radius:12px;min-width:180px}.card strong{font-size:25px;display:block}.links a{display:inline-block;margin:0 18px 12px 0;color:#1766a8}input,select,button{font:inherit;border:1px solid #c6d1dd;border-radius:7px;background:white;padding:10px 12px}input{width:min(480px,100%)}.filters{display:flex;flex-wrap:wrap;gap:10px;margin:22px 0}.table{overflow:auto;border:1px solid #dbe2eb;border-radius:10px;background:white}table{border-collapse:collapse;width:100%;min-width:850px}th,td{text-align:left;padding:12px 15px;border-bottom:1px solid #e7ecf1;vertical-align:top}th{background:#eaf0f6;font-size:13px;white-space:nowrap}td a{color:#155f9b;text-decoration:none;word-break:break-word}td small{display:block;color:#718092;word-break:break-all;max-width:620px}footer{display:flex;align-items:center;gap:14px;margin-top:18px}.muted{font-size:13px;color:#697a8d}.notice{border-left:3px solid #c58a35;padding-left:14px}button:disabled{opacity:.4}a:focus-visible,button:focus-visible{outline:3px solid #6a9dcd}@media(max-width:650px){main{padding:22px 14px}.card{min-width:130px;flex:1}h1{font-size:25px}}</style>
<main><div class="tag">HOUSE PRICE QUANT / ONEDRIVE</div><h1>房产研究 · 项目导航</h1><p>一个入口查看各 Agent 的数据、证据、清洗结果与报告。刷新时间：'''+at+'''</p>
<div class="cards"><div class="card"><strong>'''+str(count)+'''</strong>索引文件</div><div class="card"><strong>'''+str(duplicates)+'''</strong>字节重复组</div><div class="card"><strong>'''+str(review)+'''</strong>目录整理提示</div></div>
<div class="links"><a href="../data/monitor/LATEST.md">最新进展与缺口</a><a href="../data/cleaned/daily/LATEST.md">清洗验收</a><a href="../data/cleaned/daily/">清洗数据文件夹</a><a href="../db/portable/">便携数据库</a><a href="Agent交接/README.md">Agent交接规范</a><a href="重复文件.csv">重复文件清单</a><a href="待整理.csv">待整理清单</a><a href="文件总表.csv">下载文件总表</a></div>
<p class="muted notice">这里按现有路径建立导航，不搬移或删除原件。字节重复不等于业务重复；SHA用于文件识别，不证明数据真实、住房身份或历史可见性。活动数据库与大文件仅登记元数据。</p>
<div class="filters"><input id="q" aria-label="搜索文件、主题或路径" placeholder="搜索：梅园、租金、2026-10-21、SOURCE_MANIFEST…"><select id="cat" aria-label="按分类筛选"><option value="">全部分类</option></select><select id="topic" aria-label="按主题筛选"><option value="">全部主题</option></select><select id="order" aria-label="排序"><option value="new">最近修改优先</option><option value="path">按路径排序</option></select></div>
<div class="table"><table><thead><tr><th>文件 / 原路径</th><th>分类 / 主题</th><th>大小</th><th>修改时间</th><th>索引提示</th></tr></thead><tbody id="rows"></tbody></table></div><noscript>启用JavaScript可搜索，或打开文件总表.csv。</noscript><footer><button id="prev">上一页</button><span id="page" class="muted"></span><button id="next">下一页</button></footer></main>
<script>const files='''+data+''';let page=0,filtered=[];const size=100,$=id=>document.getElementById(id);for(const [id,key]of[['cat','category'],['topic','topic']])for(const value of [...new Set(files.map(f=>f[key]))].sort()){const o=document.createElement('option');o.value=value;o.textContent=value;$(id).append(o)}function render(){const q=$('q').value.toLowerCase(),cat=$('cat').value,topic=$('topic').value;filtered=files.filter(f=>(!cat||f.category===cat)&&(!topic||f.topic===topic)&&(!q||(f.path+' '+f.topic+' '+f.category+' '+f.review_reason).toLowerCase().includes(q)));filtered.sort($('order').value==='path'?(a,b)=>a.path.localeCompare(b.path):(a,b)=>b.mtime_ns-a.mtime_ns);page=Math.min(page,Math.max(0,Math.ceil(filtered.length/size)-1));$('rows').replaceChildren();for(const f of filtered.slice(page*size,(page+1)*size)){const tr=document.createElement('tr');const cell=document.createElement('td'),a=document.createElement('a'),small=document.createElement('small');a.href=f.href;a.textContent=f.path.split('/').pop();small.textContent=f.path;cell.append(a,small);tr.append(cell);for(const text of [f.category+' / '+f.topic,(f.bytes/1024/1024).toFixed(2)+' MB',f.modified_at.replace('T',' '),f.review_reason||'已登记；业务证据请查来源清单']){const td=document.createElement('td');td.textContent=text;tr.append(td)}$('rows').append(tr)}$('page').textContent=filtered.length+' 个匹配文件 · 第 '+(page+1)+' / '+Math.max(1,Math.ceil(filtered.length/size))+' 页';$('prev').disabled=page===0;$('next').disabled=(page+1)*size>=filtered.length}for(const id of ['q','cat','topic','order'])$(id).addEventListener('input',()=>{page=0;render()});$('prev').onclick=()=>{page--;render();window.scrollTo(0,0)};$('next').onclick=()=>{page++;render();window.scrollTo(0,0)};render();</script></html>'''

def run(root=ROOT,max_hash_mb=64):
 root=Path(root).resolve();out=root/OUT;out.mkdir(parents=True,exist_ok=True)
 try:
  with lock(out):return organize(root,out,max_hash_mb)
 except (BlockingIOError,PermissionError):return {'status':'skipped','reason':'organizer lock unavailable; retry after other local writer finishes'}

def organize(root,out,max_hash_mb):
 prior=load(out/'._state.json',{});cache=prior.get('hashes',{});next_cache={};rows=[];errors=[]
 for p in discover(root):
  rel=p.relative_to(root).as_posix()
  try:
   st=p.stat();stamp=[st.st_size,st.st_mtime_ns,st.st_ctime_ns];old=cache.get(rel,{})
   digest='';status='hashed';reason=[]
   if p.suffix.lower() in {'.db','.sqlite','.sqlite3'} and not rel.startswith('db/portable/'):status='active_database_metadata_only'
   elif st.st_size>max_hash_mb*1024*1024:status='large_file_metadata_only'
   elif old.get('stamp')==stamp and old.get('sha256'):digest=old['sha256'];status='cached'
   else:
    h=hashlib.sha256()
    with p.open('rb') as f:
     for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    after=p.stat()
    if stamp!=[after.st_size,after.st_mtime_ns,after.st_ctime_ns]:status='changed_during_scan';reason.append('正在写入，哈希稍后重试')
    else:digest=h.hexdigest()
   cat=category(rel);manifest=manifest_for(p,root)
   if cat=='待归类':reason.append('未匹配现有目录规范；请人工确定归属')
   if rel.startswith('data/supplement/') and not manifest:reason.append('未找到伴随来源清单（目录提示，不等于证据不存在）')
   if status=='active_database_metadata_only':reason.append('活动数据库：仅元数据，未读取内容判重')
   if status=='large_file_metadata_only':reason.append('大文件：仅元数据，未作字节判重')
   row=dict(path=rel,href='../'+quote(rel,safe='/'),category=cat,topic=topic(rel),file_type=p.suffix.lower(),bytes=st.st_size,mtime_ns=st.st_mtime_ns,modified_at=datetime.fromtimestamp(st.st_mtime,ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),sha256=digest,hash_status=status,source_manifest=manifest,review_reason='；'.join(reason));rows.append(row)
   if digest:next_cache[rel]={'stamp':stamp,'sha256':digest}
  except OSError as e:errors.append({'path':rel,'error':type(e).__name__})
 groups=collections.defaultdict(list)
 for r in rows:
  if r['sha256']:groups[r['sha256']].append(r)
 duplicates=[]
 for digest,rs in groups.items():
  if len(rs)>1:
   for r in rs:duplicates.append({'group_sha256':digest,'group_files':len(rs),'path':r['path'],'bytes':r['bytes'],'action':'仅提示字节相同；保留所有原件，不自动合并或删除'})
 reviews=[r for r in rows if r['review_reason'] and r['hash_status'] not in {'active_database_metadata_only','large_file_metadata_only'}]
 at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
 catalog={'version':1,'at':at,'status':'partial' if errors else 'ok','files':rows,'duplicate_groups':sum(len(rs)>1 for rs in groups.values()),'review_count':len(reviews),'errors':errors,'scope':'relative project catalog only; no moves/deletions/source edits; file hashes do not grant business eligibility','excluded':'hidden paths, credentials, browser profiles, symlinks, WAL/SHM, caches, backups and migration archives; databases and files >64MB are metadata-only'}
 fields=list(rows[0]) if rows else ['path','category','topic','sha256','review_reason']
 atomic(out/'catalog.json',json.dumps(catalog,ensure_ascii=False,indent=2)+'\n');atomic(out/'文件总表.csv',csv_text(rows,fields));atomic(out/'重复文件.csv',csv_text(duplicates,['group_sha256','group_files','path','bytes','action']));atomic(out/'待整理.csv',csv_text(reviews,fields));atomic(out/'首页.html',build_html(catalog))
 for cat,folder in CATEGORIES.items():
  rs=[r for r in rows if r['category']==cat];lines=['# '+cat,'',f'自动索引 {len(rs)} 个文件；原件保留在项目原目录。','', '| 主题 | 文件 | 修改时间 |','|---|---|---|']
  for r in rs:lines.append('| '+r['topic']+' | ['+html.escape(r['path']).replace('|','\\|').replace('[','\\[').replace(']','\\]')+'](../../'+quote(r['path'],safe='/')+') | '+r['modified_at']+' |')
  atomic(out/folder/'README.md','\n'.join(lines)+'\n')
 common=['# 常用入口','','- [最新进展与缺口](../../data/monitor/LATEST.md)','- [清洗质量报告](../../data/cleaned/daily/LATEST.md)','- [清洗数据](../../data/cleaned/daily/)','- [合并表与任务队列](../../data/monitor/)','- [便携数据库](../../db/portable/house_latest.db)','- [候选名称列表](../../data/monitor/community_candidates.csv)','- [历史备份（未扫描）](../../backups/)','- [迁移归档（未扫描）](../../migration_archive/)']
 atomic(out/'01_常用入口/README.md','\n'.join(common)+'\n')
 atomic(out/'README.md',f'''# 统一项目导航

更新时间：{at}。已索引{len(rows)}个文件，字节重复{catalog['duplicate_groups']}组，目录整理提示{len(reviews)}项。

先打开[首页.html](首页.html)，可按文件名、路径、主题和日期搜索/筛选。也可用[文件总表.csv](文件总表.csv)、[常用入口](01_常用入口/README.md)、[重复文件](重复文件.csv)、[待整理](待整理.csv)。分类文件夹内README均链接原件，采用相对路径，随整个OneDrive项目同步。

每天09:00研究更新中的clean_daily.py成功后自动刷新。Agent落盘完成后也可在项目根运行 `python3 analysis/monitor_v1/organize_project.py --root .`；Python需3.11+。首次会计算64MB以内文件的字节哈希，后续按稳定文件元数据缓存；正在写入的文件延期核验，活动数据库仅登记元数据。本机锁防止本机整理程序同时写导航，多设备仍须等OneDrive同步完成后切换写入。

原始目录、原库及来源清单保持不变。重复只是字节一致，可能是必要镜像；不自动删除或合并。隐藏目录、凭据、浏览器资料、符号链接、缓存、历史备份及迁移归档不扫描；大文件及活动数据库不参与字节判重。文件分类按目录推定，不代表模型可用或证据已核验。

[Agent交接规范](Agent交接/README.md)供各工作流统一落盘；手工交接文件不会被整理程序覆盖。
''')
 handoff=out/'Agent交接';handoff.mkdir(exist_ok=True)
 instructions='''# Agent交接与落盘约定

每个任务使用独立的主题/日期-任务目录，避免多个Agent写同一CSV或同一SQLite。价格原库及crawler/housequant遵循各自既有工作流；非价格补充写 data/supplement/rolling/<主题>/<日期-任务ID>/，保留raw、clean、README、SOURCE_MANIFEST.csv。

来源清单local_file使用项目相对路径，附SHA256、来源URL、真实获取时间和未核验限制。不要移动其他Agent的源文件，不按名称或广告ID合并物理住房，不把空白补零或提升历史/身份准入。完成后运行整理脚本刷新导航。

在本文件夹新建 <agent或任务ID>.json，按模板记录任务、状态、负责目录、输出路径和待办；一个任务一个文件。程序不会覆盖这些手工交接文件。旧任务保留自己的记录，不能将计划或访问失败写成完成采集。
'''
 if not (handoff/'README.md').exists():atomic(handoff/'README.md',instructions)
 if not (handoff/'模板.json').exists():atomic(handoff/'模板.json',json.dumps({'task_id':'填写唯一任务ID','owner':'填写Agent/工作流','status':'in_progress|completed|blocked','owned_directory':'data/supplement/rolling/主题/日期-任务ID','outputs':[],'source_manifest':'','limitations':[],'next_steps':[]},ensure_ascii=False,indent=2)+'\n')
 atomic(out/'._state.json',json.dumps({'hashes':next_cache},ensure_ascii=False))
 return {k:v for k,v in catalog.items() if k!='files'}|{'file_count':len(rows),'output_directory':OUT}

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--max-hash-mb',type=int,default=64);a=p.parse_args()
 if not a.root.is_dir():p.error('Project root must exist')
 if a.max_hash_mb<1:p.error('max-hash-mb must be positive')
 print(json.dumps(run(a.root,a.max_hash_mb),ensure_ascii=False))
