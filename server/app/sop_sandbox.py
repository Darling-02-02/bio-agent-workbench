"""Controlled remote SOP jobs. Never scan raw/work directories or pull intermediates."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import uuid
from . import config, db, ssh_manager

SOP_BLUEPRINTS={
 'bulk_rnaseq':{'name':'Bulk RNA-seq 标准定量与差异分析 SOP','deliverables':['counts_matrix.tsv','deg_all.tsv','deg_sig.tsv','qc_summary.json']},
 'scrna_seq':{'name':'单细胞转录组标准上游 SOP','deliverables':['qc_metrics.json','markers.tsv','umap_coords.tsv','adata_summary.h5ad']},
 'wgs_vcf':{'name':'WGS/WES 变异检测与注释 SOP','deliverables':['variants_filtered.vcf','variant_summary.tsv','qc_summary.json']},
 'struct_docking':{'name':'蛋白结构与分子对接 SOP','deliverables':['docking_scores.tsv','best_pose.pdb','pocket_contacts.tsv']},
 'custom':{'name':'自定义受控生信 SOP','deliverables':[]}}
FOLDERS=('00_raw','01_env','02_work','03_deliverables','04_logs')
BLOCK_EXT=('.fastq','.fastq.gz','.fq','.fq.gz','.bam','.sam','.cram','.sra','.bcf','.tar','.tar.gz','.tgz','.zip')
# No generic interpreters, shell evaluation, network tools, env mutation or deletion.
COMMANDS=set('samtools bcftools bedtools seqkit fastp fastqc multiqc STAR hisat2 featureCounts salmon kallisto bwa minimap2 mafft muscle iqtree iqtree2 vina obabel pymol plink gatk cut sort uniq head tail wc cat printf echo mkdir test ls find du cd'.split())


def validate_remote_root(path):
    if not isinstance(path,str) or not re.fullmatch(r'/[A-Za-z0-9_.\-/]+',path) or '..' in path.split('/') or path.rstrip('/') in ('','/home','/root') or len(PurePosixPath(path).parts)<3:
        raise ValueError('remote_root 必须是明确的项目绝对路径，禁止根目录、共享上层目录和 shell 元字符')
    return str(PurePosixPath(path))


def validate_sandbox_command(command,remote_root):
    try:
        root=validate_remote_root(remote_root)
        if not isinstance(command,str) or not command.strip() or len(command)>16000:return False,'命令为空或过长'
        if re.search(r'[\n\r`$\\{}()!~\x00]|\.\.|\b(?:tree|rg|eval|exec|source|sudo|bash|sh|python\d*|Rscript|pip|conda|env|xargs|nohup|chmod|chown|rm|mv|cp|ln|tee)\b',command):return False,'禁止逃逸、解释器、环境修改或高 I/O 命令'
        lex=shlex.shlex(command,posix=True,punctuation_chars=';&|<>');lex.whitespace_split=True;lex.commenters=''
        tokens=list(lex); segments=[]; segment=[]
        for t in tokens:
            if t in (';','&&','|'):
                if not segment:return False,'空管道命令'
                segments.append(segment);segment=[]
            elif any(c in t for c in ';&|') and t not in ('>','>>','<'):return False,'不支持的 shell 运算符'
            else:segment.append(t)
        if segment:segments.append(segment)
        for part in segments:
            binary=part[0]
            if binary not in COMMANDS:return False,'命令不在受控生信工具列表：'+binary
            if binary=='find' and ('-maxdepth' not in part or any(x in part for x in ('-exec','-execdir','-delete','-fprint','-fprintf'))):return False,'find 必须限定深度且只读'
            if binary=='find':
                depth=int(part[part.index('-maxdepth')+1])
                if not 0<=depth<=2:return False,'find 深度必须 <=2'
            if binary=='du' and ('--max-depth=1' not in part or any(x.startswith('-') and 's' in x[1:] and not x.startswith('--') for x in part)):return False,'du 只允许 --max-depth=1'
            if binary=='ls' and any(x.startswith('-') and 'R' in x for x in part):return False,'禁止递归 ls'
            for i,t in enumerate(part[1:],1):
                # Arguments may not address paths outside project, even inside option=value.
                for absolute in re.findall(r'(?<![A-Za-z0-9])(/[^\s,;]+)',t):
                    if absolute!=root and not absolute.startswith(root+'/'):return False,'禁止访问项目外路径'
                if t in ('>','>>') and i+1<len(part) and ('00_raw' in part[i+1] or '01_env' in part[i+1] or '04_logs' in part[i+1]):return False,'禁止写入输入、锁定环境或控制日志'
            if binary=='cd' and (len(part)!=2 or (part[1]!=root and not part[1].startswith(root+'/'))):return False,'cd 只能进入项目内绝对路径'
        return True,''
    except (ValueError,IndexError,TypeError):return False,'命令或路径无效'


def is_deliverable_allowed(filename,size_bytes,max_pull_mb):
    return isinstance(filename,str) and bool(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*',filename)) and not filename.lower().endswith(BLOCK_EXT) and isinstance(size_bytes,int) and 0<=size_bytes<=float(max_pull_mb)*1024*1024


def _project(conn,uid,pid):
    row=conn.execute('SELECT * FROM sop_projects WHERE id=? AND user_id=?',(pid,uid)).fetchone()
    if not row:raise KeyError('SOP 项目不存在')
    return dict(row)


def local_path(value, conn=None, uid=None):
    p=Path(value).expanduser().resolve()
    if conn is not None and uid is not None:
        roots=[(config.WORKSPACES_DIR / ('sop-user-'+str(uid))).resolve()]
        for row in conn.execute('SELECT id,work_dir FROM sessions WHERE user_id=?',(uid,)):
            roots.append(Path(row['work_dir']).expanduser().resolve() if row['work_dir'] else (config.WORKSPACES_DIR / ('session-'+row['id'])).resolve())
    else:roots=[config.WORKSPACES_DIR.resolve()]
    if not any(p.is_relative_to(root) for root in roots):raise ValueError('本地路径必须位于当前用户的会话或项目工作区')
    return p


def create_project(conn,uid,data):
    root=validate_remote_root(data.get('remote_root'))
    template=data.get('sop_template','custom');mode=data.get('isolation_mode','conda');spec=data.get('env_spec','')
    if template not in SOP_BLUEPRINTS or mode not in ('conda','singularity','docker','uv'):raise ValueError('无效 SOP 模板或隔离模式')
    if not isinstance(spec,str) or not re.fullmatch(r'[A-Za-z0-9_./:@+-]+',spec) or '..' in spec.split('/') or spec.startswith('-'):raise ValueError('必须锁定明确的环境名或镜像')
    if mode=='conda' and not re.fullmatch(r'[A-Za-z0-9_-]+',spec):raise ValueError('无效 conda 环境名')
    path=local_path(data.get('local_work_dir',str(config.WORKSPACES_DIR / ('sop-user-'+str(uid)))),conn,uid)
    name=str(data.get('name','SOP project')).strip()
    if not 1<=len(name)<=80:raise ValueError('项目名称须为 1–80 字符')
    ssh_manager.require_host(conn,data.get('ssh_host_id',''))
    caps={}
    for key,default,limit in [('max_mem_gb',8,256),('max_threads',4,64),('max_pull_mb',100,1024)]:
        caps[key]=int(data.get(key,default))
        if not 1<=caps[key]<=limit:raise ValueError('资源上限无效：'+key)
    # Lock one root to one project, including across local users.
    if conn.execute('SELECT 1 FROM sop_projects WHERE ssh_host_id=? AND remote_root=?',(data['ssh_host_id'],root)).fetchone():raise ValueError('该远端目录已被另一 SOP 项目锁定')
    p=dict(id='sop-'+uuid.uuid4().hex,user_id=uid,name=name,ssh_host_id=data['ssh_host_id'],remote_root=root,local_work_dir=str(path),sop_template=template,isolation_mode=mode,env_spec=spec,**caps,auto_plot_prompt=str(data.get('auto_plot_prompt',''))[:10000],created_at=db.now(),updated_at=db.now())
    conn.execute('INSERT INTO sop_projects('+','.join(p)+') VALUES('+','.join('?' for _ in p)+')',tuple(p.values()));conn.commit();return p


async def remote_exec(conn,p,command,timeout=30):
    # Deliberately bypass saved host env activation; SOP owns the locked runner.
    result=await ssh_manager.exec_on_host(conn,p['ssh_host_id'],command,timeout,use_environment=False)
    result.setdefault('ok',result.get('exit_code')==0 and not result.get('timed_out',False))
    if not result['ok']:raise ValueError('远端 SOP 操作失败：'+str(result.get('stderr',''))[-1000:])
    return result


def build_fenced_detached_command(project,job_id,user_command):
    p=project;r=validate_remote_root(p['remote_root']);q=shlex.quote
    if not re.fullmatch(r'[A-Za-z0-9_-]+',job_id):raise ValueError('Invalid job id')
    ok,reason=validate_sandbox_command(user_command,r)
    if not ok:raise ValueError(reason)
    mode=p['isolation_mode'];spec=q(p['env_spec']);threads=int(p['max_threads']);mem=int(p['max_mem_gb'])
    caps=f'export OMP_NUM_THREADS={threads} OPENBLAS_NUM_THREADS={threads} MKL_NUM_THREADS={threads} NUMEXPR_NUM_THREADS={threads}; '
    inner=caps+f'cd {q(r)}; '+user_command
    if mode=='docker':runner=f'docker run --rm --memory={mem}g --cpus={threads} --network=none -v {q(r+":"+r)} -v {q(r+"/00_raw:"+r+"/00_raw:ro")} -w {q(r)} {spec} bash -c {q(inner)}'
    elif mode=='singularity':runner=f'singularity exec --containall --bind {q(r+":"+r)} --bind {q(r+"/00_raw:"+r+"/00_raw:ro")} {spec} bash -c {q(inner)}'
    elif mode=='conda':runner=f'conda run --no-capture-output -n {spec} bash -c {q(inner)}'
    elif mode=='uv':runner=f'uv run --project {spec} --frozen --no-sync bash -c {q(inner)}'
    else:raise ValueError('Invalid isolation mode')
    status_path=r+'/04_logs/'+job_id+'.status.json'
    # Only one single-level directory read, after completion; never traverse symlinks.
    status_py="""import os,json,sys,datetime
path,root,state,code,started=sys.argv[1:]
files=[]
if state!='running':
 for e in os.scandir(root+'/03_deliverables'):
  if len(files)>=5000:break
  if e.is_file(follow_symlinks=False):files.append({'name':e.name,'size':e.stat(follow_symlinks=False).st_size})
now=datetime.datetime.now(datetime.timezone.utc).isoformat()
data={'status':state,'exit_code':None if state=='running' else int(code),'started_at':started,'updated_at':now,'finished_at':None if state=='running' else now,'deliverables':files}
with open(path+'.tmp','w') as f:json.dump(data,f)
os.replace(path+'.tmp',path)
"""
    status=f'python3 -c {q(status_py)} {q(status_path)} {q(r)}'
    script=f'''cd {q(r)} || exit 1
exec 9>{q(r+'/04_logs/.io.lock')}
flock -x 9
mkdir -p "$HOME/.cache/bio-agent-workbench"
exec 8>"$HOME/.cache/bio-agent-workbench/.io.lock"
flock -x 8
started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
{status} running 0 "$started"
{'' if mode=='docker' else 'ulimit -v '+str(mem*1024*1024)}
if [ -x ~/.local/bin/hdd_run ]; then ~/.local/bin/hdd_run {runner}; else ionice -c 3 nice -n 15 {runner}; fi
code=$?
if [ "$code" -eq 0 ]; then state=done; else state=failed; fi
{status} "$state" "$code" "$started"
exit "$code"
'''
    return f'mkdir -p {q(r+"/04_logs")} {q(r+"/03_deliverables")} {q(r+"/02_work")}; nohup bash -c {q(script)} > {q(r+"/04_logs/"+job_id+".log")} 2>&1 < /dev/null &'


async def initialize(conn,p):
    root=p['remote_root'];q=shlex.quote
    manifest={k:p[k] for k in ('id','sop_template','isolation_mode','env_spec','max_threads','max_mem_gb')}
    # Refuse symlinked control directories and existing mismatched manifests.
    check='; '.join(f'test ! -L {q(root+"/"+d)} || exit 1' for d in FOLDERS)
    content=json.dumps(manifest,ensure_ascii=False,sort_keys=True)
    command=f'test "$(realpath -m -- {q(root)})" = {q(root)} || exit 1; test ! -L {q(root)} || exit 1; mkdir -p '+ ' '.join(q(root+'/'+d) for d in FOLDERS)+f'; {check}; manifest={q(root+"/01_env/sop_manifest.json")}; expected={q(content)}; if [ -f "$manifest" ]; then test "$(cat "$manifest")" = "$expected" || exit 1; else printf "%s" "$expected" > "$manifest"; fi'
    return await remote_exec(conn,p,command)


async def sync_up(conn,p,file_path):
    path=local_path(file_path,conn,p['user_id'])
    if not path.is_file():raise ValueError('输入文件不存在')
    if path.stat().st_size>5*1024**3:raise ValueError('超过 5 GB 的上传需先冒烟并单独审批')
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*',path.name):raise ValueError('输入文件名不安全')
    # Refuse overwriting raw inputs or symlink escapes.
    target=p['remote_root']+'/00_raw'
    await remote_exec(conn,p,f'test -d {shlex.quote(target)} && test ! -L {shlex.quote(target)} && test ! -e {shlex.quote(target+"/"+path.name)}')
    result=await ssh_manager.upload_to_host(conn,p['ssh_host_id'],path,target)
    if not result.get('ok'):raise ValueError('上传失败')
    await remote_exec(conn,p,'chmod a-w '+shlex.quote(target+'/'+path.name))
    return result


async def pull_deliverables(conn,p):
    root=p['remote_root']+'/03_deliverables';q=shlex.quote
    # Numeric uid/gid, ISO timestamps: stable ls parsing; single level only.
    listing=await remote_exec(conn,p,f'test ! -L {q(root)} && LC_ALL=C ls -lan --time-style=long-iso -- {q(root)}')
    dest=local_path(p['local_work_dir'],conn,p['user_id'])/'results'/('from_'+p['id']);dest.mkdir(parents=True,exist_ok=True)
    files=[];total=0
    for line in listing['stdout'].splitlines():
        fields=line.split(None,7)
        if len(fields)!=8 or not fields[0].startswith('-'):continue
        try:size=int(fields[4])
        except ValueError:continue
        name=fields[7]
        if not is_deliverable_allowed(name,size,p['max_pull_mb']):continue
        total+=size
        if total>p['max_pull_mb']*1024*1024 or len(files)>=5000:raise ValueError('交付物总量超出轻量回传上限')
        target=local_path(dest/name,conn,p['user_id'])
        result=await ssh_manager.download_from_host(conn,p['ssh_host_id'],root+'/'+name,target)
        if not result.get('ok'):raise ValueError('下载失败')
        files.append({'name':name,'size':size,'local_path':str(target)})
    return {'files':files,'local_dir':str(dest)}
