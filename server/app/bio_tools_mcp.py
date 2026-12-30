"""Offline bioinformatics and installed software MCP, using only Python stdlib."""
import asyncio
import csv
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, db, ssh_manager, mcp_manager

IUPAC = dict(zip('ACGTRYSWKMBDHVN', ['A','C','G','T','[AG]','[CT]','[GC]','[AT]','[GT]','[AC]','[CGT]','[AGT]','[ACT]','[ACG]','[ACGT]']))
COMPLEMENT = str.maketrans('ACGTRYMKSWBDHVNacgtrymkswbdhvn','TGCAYRKMSWVHDBNtgcayrkmswvhdbn')
CODONS = dict(zip((a+b+c for a in 'TCAG' for b in 'TCAG' for c in 'TCAG'), 'FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG'))
MODULES = {n:n for n in ('FastaStat','FastaExtract','Gff3GeneStructure','FastaTranslate','SeqSubset')}
FALLBACKS = ['fasta_stats','fasta_transform','gff3_summary','motif_scan','gene_set_venn','deg_filter_summary']


def read_input(args, key):
    if args.get(key) is not None:
        text = str(args[key])
    else:
        path = Path(str(args.get('file_path') or '')).expanduser().resolve()
        roots = [config.WORKSPACES_DIR.resolve()]
        roots += [Path(p).expanduser().resolve() for p in os.environ.get('YCFS_BIO_ALLOWED_PATHS','').split(os.pathsep) if p]
        if not any(path.is_relative_to(root) for root in roots):
            raise ValueError('file_path must be inside the workspace or YCFS_BIO_ALLOWED_PATHS')
        if path.stat().st_size > 20_000_000:
            raise ValueError('Input exceeds 20 MB')
        text = path.read_text(encoding='utf-8-sig')
    if len(text) > 20_000_000: raise ValueError('Input exceeds 20 MB')
    return text


def fasta(text):
    records = []; name = None; parts = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(';'): continue
        if line.startswith('>'):
            if name is not None: records.append((name, ''.join(parts).upper()))
            name = line[1:].strip(); parts = []
            if not name: raise ValueError('Empty FASTA identifier')
        else:
            if name is None: raise ValueError('FASTA requires a header')
            parts.append(re.sub(r'\s+', '', line))
    if name is not None: records.append((name, ''.join(parts).upper()))
    return records


def stats(records):
    lengths = sorted((len(s) for _,s in records), reverse=True); total = sum(lengths)
    nx = {}; cumulative = 0
    for i,n in enumerate(lengths,1):
        cumulative += n
        for x in (50,90):
            if total and cumulative >= total*x/100 and f'N{x}' not in nx: nx.update({f'N{x}':n, f'L{x}':i})
    seq = ''.join(s for _,s in records)
    nucleotide = bool(seq) and set(seq) <= set('ACGTURYSWKMBDHVN-.')
    canonical = sum(seq.count(c) for c in 'ACGTU')
    return {'sequence_count':len(records), 'total_bases':total, 'min_length':min(lengths,default=0), 'max_length':max(lengths,default=0), 'mean_length':statistics.mean(lengths) if lengths else 0, 'median_length':statistics.median(lengths) if lengths else 0,
            **{k:nx.get(k,0) for k in ('N50','N90','L50','L90')}, 'gc_percent':100*(seq.count('G')+seq.count('C'))/canonical if nucleotide and canonical else None, 'n_count':seq.count('N'), 'top_longest':[{'id':n.split()[0],'length':len(s)} for n,s in sorted(records,key=lambda r:len(r[1]),reverse=True)[:10]]}


def fasta_stats(args): return stats(fasta(read_input(args,'fasta_text')))


def fasta_transform(args):
    records = fasta(read_input(args,'fasta_text')); operation = args.get('operation'); output = []
    ids = args.get('ids',[])
    if isinstance(ids,str): ids = re.split(r'[\s,]+',ids)
    minimum = int(args.get('min_len',0)); maximum = int(args.get('max_len',10**12)); frame = int(args.get('frame',1))
    if frame not in (-3,-2,-1,1,2,3): raise ValueError('frame must be ±1, ±2 or ±3')
    for name, seq in records:
        if operation=='extract_ids':
            if name.split()[0] in ids: output.append((name,seq))
        elif operation=='filter_length':
            if minimum<=len(seq)<=maximum: output.append((name,seq))
        elif operation=='reverse_complement': output.append((name,seq.translate(COMPLEMENT)[::-1]))
        elif operation=='translate_dna':
            source = (seq.translate(COMPLEMENT)[::-1] if frame<0 else seq)[abs(frame)-1:].replace('U','T')
            output.append((name,''.join(CODONS.get(source[i:i+3],'X') for i in range(0,len(source)-2,3))))
        elif operation=='find_orfs':
            for strand,source in (('+',seq),('-',seq.translate(COMPLEMENT)[::-1])):
                for offset in range(3):
                    start = None
                    for i in range(offset,len(source)-2,3):
                        codon = source[i:i+3]
                        if start is None and codon=='ATG': start=i
                        if start is not None and codon in ('TAA','TAG','TGA'):
                            piece=source[start:i+3]
                            if minimum<=len(piece)<=maximum:
                                lo,hi = (start+1,i+3) if strand=='+' else (len(seq)-i-2,len(seq)-start)
                                output.append((f'{name.split()[0]}|orf:{lo}-{hi}:{strand}',piece))
                            start=None
        else: raise ValueError('Unknown FASTA operation')
    return {'fasta_text': ''.join('>'+n+'\n'+s+'\n' for n,s in output), 'summary':stats(output)}


def gff3_summary(args):
    counts=Counter(); chrom=Counter(); genes=[]; ids=args.get('gene_ids')
    if isinstance(ids,str): ids=re.split(r'[\s,]+',ids)
    for line in read_input(args,'gff_text').splitlines():
        if line=='##FASTA': break
        if not line or line.startswith('#'): continue
        fields=line.split('\t')
        if len(fields)!=9: raise ValueError('Expected nine GFF3/GTF columns')
        attrs={}
        from urllib.parse import unquote
        for part in fields[8].strip(';').split(';'):
            if '=' in part: key,value=part.strip().split('=',1)
            else:
                kv=part.strip().split(None,1)
                if len(kv)!=2: continue
                key,value=kv
            attrs[key]=unquote(value.strip('"'))
        counts[fields[2]]+=1
        if fields[2]=='gene':
            chrom[fields[0]]+=1
            if not ids or attrs.get('ID',attrs.get('gene_id')) in ids:
                genes.append({'seq_id':fields[0],'start':int(fields[3]),'end':int(fields[4]),'strand':fields[6],'attributes':attrs})
    return {'feature_counts':dict(counts),'chromosome_gene_counts':dict(chrom),'genes':genes}


def motif_scan(args):
    pattern=str(args['pattern'])
    if not pattern or len(pattern)>500: raise ValueError('Pattern length must be 1–500')
    regex=''.join(IUPAC[c] for c in pattern.upper()) if all(c in IUPAC for c in pattern.upper()) else pattern
    compiled=re.compile('(?=('+regex+'))',re.I); matches=[]
    for name,seq in fasta(read_input(args,'fasta_text')):
        for strand,source in [('+',seq)]+([('-',seq.translate(COMPLEMENT)[::-1])] if args.get('both_strands',True) else []):
            for m in compiled.finditer(source):
                hit=m.group(1)
                if not hit: continue
                start=m.start(); end=start+len(hit)
                lo,hi=(start+1,end) if strand=='+' else (len(seq)-end+1,len(seq)-start)
                matches.append({'seq_id':name.split()[0],'start':lo,'end':hi,'strand':strand,'matched_seq':hit})
                if len(matches)>100000: raise ValueError('Too many motif matches')
    return {'matches':matches,'count':len(matches),'coordinate_system':'1-based inclusive'}


def gene_set_venn(args):
    groups={}
    for name,values in args['sets'].items():
        if isinstance(values,str): values=re.split(r'[,\s]+',values)
        groups[name]={str(v).strip().upper() if args.get('case_insensitive') else str(v).strip() for v in values if str(v).strip()}
    sets=list(groups.values()); names=list(groups)
    return {'counts':{k:len(v) for k,v in groups.items()},'union':sorted(set.union(*sets) if sets else set()),'intersection':sorted(set.intersection(*sets) if sets else set()), 'pairwise_overlaps':{a+' & '+b:sorted(groups[a]&groups[b]) for i,a in enumerate(names) for b in names[i+1:]},'unique':{k:sorted(v-set.union(set(),*(s for n,s in groups.items() if n!=k))) for k,v in groups.items()}}


def deg_filter_summary(args):
    text=read_input(args,'table_text')
    if not text.strip(): raise ValueError('DEG table is empty')
    rows=list(csv.DictReader(io.StringIO(text),delimiter='\t' if '\t' in text.splitlines()[0] else ','))
    headers=list(rows[0]) if rows else []
    def column(key,options):
        selected=args.get(key) or next((h for h in headers if h.lower() in options),None)
        if selected not in headers: raise ValueError('Missing '+key)
        return selected
    gene=column('gene_col',('gene','gene_id','geneid','id','symbol','genes'))
    fc=column('log2fc_col',('log2foldchange','logfc','log2fc','log2_fold_change'))
    padj=column('padj_col',('padj','fdr','adj.p.val','qvalue','p_adj','adjusted_p_value'))
    up=[]; down=[]; ns=invalid=0
    cutoff=float(args.get('fc_cutoff',1)); pcut=float(args.get('padj_cutoff',.05))
    if cutoff<0 or not 0<=pcut<=1: raise ValueError('Invalid DEG thresholds')
    for row in rows:
        try:
            f=float(row[fc]); p=float(row[padj])
            if not math.isfinite(f) or not math.isfinite(p): raise ValueError()
        except (ValueError,TypeError): ns+=1; invalid+=1; continue
        item={'gene':row[gene],'log2fc':f,'padj':p}
        if p<=pcut and f>=cutoff and f>0: up.append(item)
        elif p<=pcut and f<=-cutoff and f<0: down.append(item)
        else: ns+=1
    n=max(0,min(int(args.get('top_n',20)),1000))
    return {'total':len(rows),'up':len(up),'down':len(down),'ns':ns,'invalid':invalid,'top_upregulated':sorted(up,key=lambda r:-r['log2fc'])[:n],'top_downregulated':sorted(down,key=lambda r:r['log2fc'])[:n]}


def tbtools_status(args=None):
    settings=mcp_manager.get_bio_tools_config(); java=settings.get('java_path') or shutil.which('java') or ''
    version=''; available=False
    if java:
        try:
            res=subprocess.run([java,'-version'],capture_output=True,text=True,timeout=10)
            version=(res.stderr or res.stdout).strip(); available=res.returncode==0
        except (OSError,subprocess.TimeoutExpired): pass
    jar=os.environ.get('YCFS_TBTOOLS_JAR') or settings.get('tbtools_jar') or ''
    if not jar:
        roots=[Path.home(),Path('/opt'),*[Path(d+':/') for d in 'CDF']]
        for root in roots:
            if not root.is_dir(): continue
            for directory in root.glob('TBtools*'):
                candidates=[directory] if directory.is_file() else list(directory.glob('*.jar'))+list(directory.glob('*/*.jar'))
                jar=next((str(p) for p in candidates if p.suffix.lower()=='.jar'),'')
                if jar: break
            if jar: break
    return {'java_available':available,'java_path':java,'java_version':version,'tbtools_found':bool(jar and Path(jar).is_file()),'tbtools_jar':jar,'known_cli_modules':[*MODULES,'Custom'],'builtin_python_fallbacks':FALLBACKS}


def tbtools_run(args):
    status=tbtools_status()
    if not status['tbtools_found'] or not status['java_available']:
        return {'ok':False,'message':'Install Java and configure tbtools_jar via PUT /api/mcp/bio-tools/config or YCFS_TBTOOLS_JAR. Offline equivalents are available.','suggested_tools':FALLBACKS,**status}
    module=args.get('module','FastaStat'); klass=args.get('class_name') if module=='Custom' else MODULES.get(module)
    if not klass or not re.fullmatch(r'[A-Za-z0-9_.]+',klass): raise ValueError('Invalid module class')
    if module != 'Custom':
        # TBtools releases package their CLI classes differently. Resolve the
        # class from the installed JAR instead of assuming the default package.
        try:
            with zipfile.ZipFile(status['tbtools_jar']) as jar:
                classes=[n[:-6].replace('/','.') for n in jar.namelist() if n.endswith('.class') and '$' not in n]
        except (OSError,zipfile.BadZipFile) as exc:
            raise ValueError('TBtools JAR is unreadable: '+str(exc))
        candidates=[c for c in classes if c.rsplit('.',1)[-1].lower()==klass.lower()]
        if len(candidates)!=1:
            return {'ok':False,'message':'This TBtools release does not expose an unambiguous '+module+' class. Use Custom with its documented fully qualified CLI class, or the offline equivalent.', 'candidate_classes':[c for c in classes if module.lower() in c.lower()][:20], 'suggested_tools':FALLBACKS}
        klass=candidates[0]
    options=args.get('args',[])
    if not isinstance(options,list) or not all(isinstance(v,str) and '\x00' not in v for v in options): raise ValueError('args must be strings')
    res=subprocess.run([status['java_path'],'-Xmx2g','-cp',status['tbtools_jar'],klass,*options],capture_output=True,text=True,timeout=120)
    return {'ok':res.returncode==0,'exit_code':res.returncode,'stdout':res.stdout[-20000:],'stderr':res.stderr[-20000:]}


async def ssh_hosts_list(args):
    conn=db.connect()
    try: return {'hosts':[{k:v for k,v in h.items() if k!='identity_file'} for h in ssh_manager.list_hosts(conn)['hosts']]}
    finally: conn.close()


async def ssh_host_probe(args):
    conn=db.connect()
    try: return await ssh_manager.probe_host(conn,args.get('ssh_host_id') or args.get('host_id'))
    finally: conn.close()


async def biosoft_discover(args):
    if args.get('ssh_host_id'): return await ssh_host_probe(args)
    settings=mcp_manager.get_bio_tools_config()
    search=os.pathsep.join([*settings.get('extra_bio_dirs',[]),os.environ.get('PATH','')])
    return {'tools':[{'name':n,'available':bool(shutil.which(n,path=search)),'path':shutil.which(n,path=search) or ''} for n in ssh_manager.BIO_PROGRAMS], 'tbtools':tbtools_status()}



def _sop_actor(args):
    # Stdio has no HTTP session: identity is supplied only by the trusted launcher,
    # never by tool arguments. Explicit local execution must also be enabled.
    if os.environ.get('YCFS_ENABLE_LOCAL_EXECUTION') != '1' or not os.environ.get('YCFS_SOP_USER_ID','').isdigit():
        raise ValueError('SOP stdio requires trusted launcher YCFS_SOP_USER_ID and YCFS_ENABLE_LOCAL_EXECUTION=1; use authenticated /api/sop endpoints otherwise')
    return int(os.environ['YCFS_SOP_USER_ID'])


async def sop_project_list(args):
    from app import sop_sandbox
    uid=_sop_actor(args);conn=db.connect()
    try:return {'projects':[dict(r) for r in conn.execute('SELECT * FROM sop_projects WHERE user_id=?',(uid,))],'blueprints':sop_sandbox.SOP_BLUEPRINTS}
    finally:conn.close()


async def sop_sync_to_remote(args):
    from app import sop_sandbox
    uid=_sop_actor(args);conn=db.connect()
    try:return await sop_sandbox.sync_up(conn,sop_sandbox._project(conn,uid,args['project_id']),args['file_path'])
    finally:conn.close()


async def sop_pull_deliverables(args):
    from app import sop_sandbox
    uid=_sop_actor(args);conn=db.connect()
    try:return await sop_sandbox.pull_deliverables(conn,sop_sandbox._project(conn,uid,args['project_id']))
    finally:conn.close()


def _bridge_request(method, path, payload=None):
    import urllib.request
    from urllib.parse import urlsplit
    from app import agent_bridge
    url = agent_bridge.base_url()
    parsed = urlsplit(url)
    if parsed.hostname not in ('127.0.0.1', '::1', 'localhost') or parsed.scheme != 'http':
        raise ValueError('BIO_BRIDGE_URL must be a loopback HTTP URL')
    token = os.environ.get('BIO_BRIDGE_TOKEN') or agent_bridge.get_bridge_token()
    request = urllib.request.Request(url + '/api/bridge' + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'X-Bridge-Token': token, 'Content-Type': 'application/json'}, method=method)
    # Never send local credentials through a proxy or follow a remote redirect.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=310) as response:
        return json.load(response)


def workbench_list_sessions(args):
    return _bridge_request('GET', '/sessions')


def workbench_create_session(args):
    return _bridge_request('POST', '/sessions', args)


def workbench_send_message(args):
    from urllib.parse import quote
    return _bridge_request('POST', '/sessions/' + quote(args['session_id'], safe='') + '/message', args)


def external_agent_spawn(args):
    return _bridge_request('POST', '/outbound/spawn', args)


HANDLERS={f.__name__:f for f in (workbench_list_sessions,workbench_create_session,workbench_send_message,external_agent_spawn,tbtools_status,tbtools_run,fasta_stats,fasta_transform,gff3_summary,motif_scan,gene_set_venn,deg_filter_summary,biosoft_discover,ssh_hosts_list,ssh_host_probe,sop_project_list,sop_sync_to_remote,sop_pull_deliverables)}
COMMON={'fasta_text':{'type':'string'},'file_path':{'type':'string'}}
PROPERTIES={
 'workbench_list_sessions': {},
 'workbench_create_session': {**{k:{'type':'string'} for k in ('title','model','compute','work_dir','caller','peer_ref','prompt')}, 'wait':{'type':'boolean'}, 'auto':{'type':'boolean'}, 'timeout_s':{'type':'integer'}},
 'workbench_send_message': {**{k:{'type':'string'} for k in ('session_id','prompt','model')}, 'wait':{'type':'boolean'}, 'timeout_s':{'type':'integer'}, 'attachments':{'type':'array','items':{'type':'string'}}},
 'external_agent_spawn': {**{k:{'type':'string'} for k in ('target','title','task','work_dir','session_id','mode')}, 'callback_to_session':{'type':'boolean'}, 'wait':{'type':'boolean'}},
 'sop_project_list':{}, 'sop_sync_to_remote':{'project_id':{'type':'string'},'file_path':{'type':'string'}}, 'sop_pull_deliverables':{'project_id':{'type':'string'}},
 'tbtools_status':{}, 'tbtools_run':{'module':{'type':'string','enum':[*MODULES,'Custom']},'class_name':{'type':'string'},'args':{'type':'array','items':{'type':'string'}}},
 'fasta_stats':COMMON,
 'fasta_transform':{**COMMON,'operation':{'type':'string','enum':['extract_ids','reverse_complement','translate_dna','filter_length','find_orfs']},'ids':{'type':'array','items':{'type':'string'}},'min_len':{'type':'integer'},'max_len':{'type':'integer'},'frame':{'type':'integer','default':1}},
 'gff3_summary':{'gff_text':{'type':'string'},'file_path':{'type':'string'},'gene_ids':{'type':'array','items':{'type':'string'}}},
 'motif_scan':{**COMMON,'pattern':{'type':'string'},'both_strands':{'type':'boolean','default':True}},
 'gene_set_venn':{'sets':{'type':'object','additionalProperties':{'oneOf':[{'type':'array','items':{'type':'string'}},{'type':'string'}]}},'case_insensitive':{'type':'boolean'}},
 'deg_filter_summary':{'table_text':{'type':'string'},'file_path':{'type':'string'},**{k:{'type':'string'} for k in ('gene_col','log2fc_col','padj_col')},'fc_cutoff':{'type':'number','default':1},'padj_cutoff':{'type':'number','default':.05},'top_n':{'type':'integer','default':20}},
 'biosoft_discover':{'ssh_host_id':{'type':'string'}},'ssh_hosts_list':{},'ssh_host_probe':{'ssh_host_id':{'type':'string'}}}
REQUIRED={'workbench_send_message':['session_id','prompt'],'external_agent_spawn':['target','task'],'fasta_transform':['operation'],'motif_scan':['pattern'],'gene_set_venn':['sets'],'ssh_host_probe':['ssh_host_id']}
TOOLS=[{'name':n,'description':n.replace('_',' ')+'; file input is restricted to workspaces; coordinates are 1-based inclusive.', 'inputSchema':{'type':'object','properties':PROPERTIES[n], 'required':REQUIRED.get(n,[])}} for n in HANDLERS]


async def handle_request(msg):
    rid=msg.get('id'); method=msg.get('method'); params=msg.get('params') or {}
    if method and method.startswith('notifications/'): return None
    if method=='initialize': result={'protocolVersion':'2024-11-05','capabilities':{'tools':{}},'serverInfo':{'name':'bio-tools','version':'1.0.0'}}
    elif method=='ping': result={}
    elif method=='tools/list': result={'tools':TOOLS}
    elif method=='tools/call':
        try:
            name=params.get('name'); handler=HANDLERS.get(name)
            if not handler: raise ValueError('Unknown tool: '+str(name))
            args=params.get('arguments') or {}
            data=await handler(args) if asyncio.iscoroutinefunction(handler) else await asyncio.to_thread(handler,args)
            result={'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}],'isError':False}
        except Exception as exc: result={'content':[{'type':'text','text':str(exc)}],'isError':True}
    else: return {'jsonrpc':'2.0','id':rid,'error':{'code':-32601,'message':'Unknown method'}}
    return {'jsonrpc':'2.0','id':rid,'result':result}


async def serve():
    for stream in (sys.stdin,sys.stdout):
        if hasattr(stream,'reconfigure'): stream.reconfigure(encoding='utf-8')
    while True:
        line=await asyncio.to_thread(sys.stdin.readline)
        if not line: break
        try: response=await handle_request(json.loads(line))
        except Exception: response={'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}
        if response is not None:
            print(json.dumps(response,ensure_ascii=False),flush=True)


def main(): asyncio.run(serve())
if __name__=='__main__': main()
