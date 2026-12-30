"""Structural biology MCP. Analysis needs only the Python standard library.

PML execution is a trusted local code operation, like the workbench code runner.
Input/output paths are confined to configured workspaces; scripts themselves are
executable Python/PyMOL code and must only be run from trusted authors.
"""
import asyncio
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter, defaultdict

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, mcp_manager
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




TUNA = 'https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/'
PYMOL_INSTALL = 'conda install -c ' + TUNA + 'conda-forge pymol-open-source'


def allowed_path(value, base=None):
    path = Path(value).expanduser()
    if not path.is_absolute(): path = Path(base or config.WORKSPACES_DIR) / path
    path = path.resolve()
    roots = [config.WORKSPACES_DIR.resolve()] + [Path(p).expanduser().resolve() for p in os.environ.get('YCFS_BIO_ALLOWED_PATHS', '').split(os.pathsep) if p]
    if not any(path.is_relative_to(root) for root in roots):
        raise ValueError('Path must be inside allowed workspaces')
    return path


def _exe(name, aliases=()):
    settings = mcp_manager.get_bio_tools_config()
    custom = settings.get(name + '_path')
    if custom and Path(custom).is_file(): return str(Path(custom).resolve())
    search = os.pathsep.join([*settings.get('extra_bio_dirs', []), os.environ.get('PATH', '')])
    return next((p for n in (name, *aliases) if (p := shutil.which(n, path=search))), None)


def pymol_status(args=None):
    tools = {}
    for name, aliases, pkg, channel in [('pymol', ('pymol.exe',), 'pymol-open-source', 'conda-forge'), ('chimerax', (), 'chimerax', None), ('vina', (), 'vina', 'conda-forge'), ('obabel', (), 'openbabel', 'conda-forge'), ('mafft', (), 'mafft', 'bioconda'), ('iqtree2', ('iqtree',), 'iqtree', 'bioconda'), ('muscle', (), 'muscle', 'bioconda'), ('bcftools', (), 'bcftools', 'bioconda'), ('bedtools', (), 'bedtools', 'bioconda')]:
        path = _exe(name, aliases)
        hint = f'conda install -c {TUNA}conda-forge -c {TUNA}{channel} {pkg}' if channel else 'Install UCSF ChimeraX from https://www.cgl.ucsf.edu/chimerax/ (no supported conda package)'
        tools[name] = {'available': bool(path), 'path': path, 'install_hint': '' if path else hint}
    for name in ('pymol', 'rdkit', 'biotite', 'py3Dmol'):
        try: spec = importlib.util.find_spec(name)
        except (ValueError, ImportError): spec = None
        tools[name + '_module'] = {'available': spec is not None, 'path': spec.origin if spec else None, 'install_hint': '' if spec else (PYMOL_INSTALL if name == 'pymol' else f'python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple {name}')}
    return {'tools': tools, 'pymol_available': tools['pymol']['available']}


def _token(value):
    if not re.fullmatch(r'[A-Za-z0-9_+.-]+', str(value)): raise ValueError('Invalid PyMOL selection token')
    return str(value)


def _load_structure(source, name):
    if re.fullmatch(r'[0-9][A-Za-z0-9]{3}', source): return f'fetch {source.lower()}, {name}, async=0'
    if re.fullmatch(r'AF-[A-Za-z0-9]+', source):
        return f'load {json.dumps(_structure_url(source))}, {name}'
    return f'load {json.dumps(str(allowed_path(source)), ensure_ascii=False)}, {name}'


def pymol_script_generate(args):
    preset = args['preset']
    notes = {
        'cartoon_plddt': 'B-factor spectrum assumes AlphaFold pLDDT; experimental B factors are not confidence scores.',
        'ligand_pocket': 'Organic ligand contacts within 4.5 A; polar contacts are geometric candidates.',
        'interface_view': 'Inter-chain contacts within 4.5 A.',
        'align_super': 'PyMOL super performs structure alignment with outlier rejection.',
        'mutation_site': 'Highlights the requested residue; does not model the mutation.',
        'surface_electrostatic': 'Qualitative vacuum Coulomb coloring only; not an APBS solvent electrostatic calculation.'}
    if preset not in notes: raise ValueError('Unknown preset')
    width, height, dpi = [int(args.get(k, d)) for k, d in [('width',2400),('height',1800),('dpi',300)]]
    if not (100 <= width <= 8000 and 100 <= height <= 8000 and 72 <= dpi <= 1200): raise ValueError('Invalid image dimensions or dpi')
    output = allowed_path(args.get('output_png', 'results/pymol_render.png'))
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = ['reinitialize', _load_structure(args['input_structure'], 'protein'), 'remove solvent', 'hide everything', 'bg_color white', 'set ray_opaque_background, 1', 'set antialias, 2', 'set ray_trace_mode, 1', 'set cartoon_fancy_helices, 1', 'show cartoon, protein', 'color slate, protein']
    scope = 'protein' + (' and chain ' + _token(args['chain']) if args.get('chain') else '')
    ligand = 'resn ' + _token(args['ligand_resn']) if args.get('ligand_resn') else 'organic'
    if preset == 'cartoon_plddt': lines += ['spectrum b, red_yellow_cyan_blue, protein, minimum=0, maximum=100']
    elif preset == 'ligand_pocket': lines += [f'select ligand, protein and ({ligand})', 'select pocket, byres (polymer.protein within 4.5 of ligand)', 'show sticks, ligand or pocket', 'color orange, ligand', 'distance hbonds, ligand, pocket, 3.6, 2', 'set dash_color, gray40', 'hide labels, hbonds', 'zoom ligand, 8']
    elif preset == 'interface_view':
        lines += ['util.cbc protein', 'select interface, none', 'python', 'from pymol import cmd', 'for c in cmd.get_chains("protein and polymer.protein"):', '    cmd.select("interface", "interface or byres ((protein and polymer.protein and chain %s) within 4.5 of (protein and polymer.protein and not chain %s))" % (c,c))', 'python end', 'show sticks, interface']
    elif preset == 'align_super':
        if not args.get('second_structure'): raise ValueError('second_structure is required')
        lines += [_load_structure(args['second_structure'], 'reference'), 'super protein, reference', 'show cartoon, reference', 'color gray70, reference']
    elif preset == 'mutation_site':
        if not args.get('mutation_resi'): raise ValueError('mutation_resi is required')
        lines += [f'select mutation, ({scope}) and resi {_token(args["mutation_resi"])}', 'show sticks, mutation', 'color firebrick, mutation', 'label mutation and name CA, "%s%s" % (resn,resi)', 'zoom mutation, 12']
    else: lines += ['show surface, protein', 'set transparency, 0.15', 'h_add protein', 'util.protein_vacuum_esp("protein", mode=2)']
    if preset not in ('ligand_pocket', 'mutation_site'): lines += ['orient protein', 'zoom all, 4']
    lines += [f'ray {width}, {height}', f'png {json.dumps(str(output), ensure_ascii=False)}, dpi={dpi}']
    script = '\n'.join(lines) + '\n'
    saved = None
    if args.get('save_script_path'):
        path = allowed_path(args['save_script_path'])
        if path.suffix.lower() != '.pml': raise ValueError('save_script_path must end in .pml')
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text(script, encoding='utf-8'); saved = str(path)
    return {'pml_script': script, 'saved_path': saved, 'run_command': f'pymol -cq "{saved or "script.pml"}"', 'preset_notes': notes[preset]}


def pymol_run(args):
    work = allowed_path(args.get('work_dir', str(config.WORKSPACES_DIR)))
    work.mkdir(parents=True, exist_ok=True)
    if args.get('pml_script'):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.pml', dir=work, encoding='utf-8', delete=False) as f: f.write(read_input(args,'pml_script')); path = Path(f.name)
    elif args.get('script_path'):
        path = allowed_path(args['script_path'], work)
        read_input({'file_path':str(path)}, 'pml_script')
    else: raise ValueError('pml_script or script_path is required')
    exe = _exe('pymol', ('pymol.exe',))
    if not exe: return {'ok': False, 'pymol_available': False, 'saved_path': str(path), 'install_instructions': PYMOL_INSTALL}
    timeout = max(1, min(120, float(args.get('timeout',120))))
    try:
        result = subprocess.run([exe, '-cq', str(path)], cwd=work, capture_output=True, text=True, errors='replace', timeout=timeout)
        code, out, err = result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired as exc:
        code, out, err = None, '', f'PyMOL timed out after {timeout}s: {exc}'
    # Bounded, nonrecursive discovery, including explicitly referenced output files.
    candidates = list(itertools.islice(work.iterdir(), 5000)) + list(itertools.islice(path.parent.iterdir(), 5000))
    for match in re.finditer(r'(?:png|save)\s+("[^"]+"|[^,\n]+)', path.read_text(encoding='utf-8'), re.I):
        try: candidates.append(allowed_path(match.group(1).strip().strip('"'), work))
        except ValueError: pass
    files = sorted({str(p) for p in candidates if p.suffix.lower() in ('.png','.pse') and p.is_file()})
    return {'ok': code == 0, 'pymol_available':True, 'exit_code':code, 'stdout':out[-20000:], 'stderr':err[-20000:], 'saved_path':str(path), 'generated_files':files}


def _fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent':'bio-agent-workbench/0.3'}), timeout=10) as response:
        data = response.read(20_000_001)
    if len(data)>20_000_000: raise ValueError('Remote input exceeds 20 MB')
    return data.decode('utf-8')


def _structure_url(identifier):
    if re.fullmatch(r'[0-9][A-Za-z0-9]{3}',identifier): return f'https://files.rcsb.org/download/{identifier.upper()}.pdb'
    if not re.fullmatch(r'AF-[A-Za-z0-9]+', identifier): raise ValueError('Invalid PDB or AF-UniProt ID')
    entries = json.loads(_fetch('https://alphafold.ebi.ac.uk/api/prediction/' + identifier[3:]))
    url = entries[0]['pdbUrl']
    if not url.startswith('https://alphafold.ebi.ac.uk/files/'): raise ValueError('Unexpected AlphaFold structure URL')
    return url


def _atoms(args):
    text = _fetch(_structure_url(args['pdb_id'])) if args.get('pdb_id') and not (args.get('pdb_text') or args.get('file_path')) else read_input(args,'pdb_text')
    atoms=[]
    for line in text.splitlines():
        if line.startswith('ENDMDL'): break  # first model only
        if line[:6].strip() not in ('ATOM','HETATM'): continue
        if line[16:17] not in (' ','A'): continue
        try:
            xyz=tuple(float(line[i:i+8]) for i in (30,38,46)); b=float(line[60:66].strip() or 0)
            if not all(math.isfinite(v) for v in (*xyz,b)): raise ValueError()
            atoms.append({'record':line[:6].strip(),'chain':line[21:22].strip(), 'resname':line[17:20].strip(),'resseq':line[22:26].strip()+line[26:27].strip(),'xyz':xyz,'b':b})
        except ValueError: raise ValueError('Malformed PDB coordinates/B-factor')
    if not atoms: raise ValueError('No PDB atoms found')
    return atoms


def _bbox(atoms, padding=0):
    lo=[min(a['xyz'][i] for a in atoms) for i in range(3)]; hi=[max(a['xyz'][i] for a in atoms) for i in range(3)]
    return {**{'center_'+axis:(lo[i]+hi[i])/2 for i,axis in enumerate('xyz')}, **{'size_'+axis:hi[i]-lo[i]+2*padding for i,axis in enumerate('xyz')}}


def _ligand(atoms, name=None):
    groups=defaultdict(list)
    for a in atoms:
        if a['record']=='HETATM' and a['resname'] not in ('HOH','WAT','DOD'): groups[(a['chain'],a['resname'],a['resseq'])].append(a)
    matches=[v for k,v in groups.items() if not name or k[1]==name.upper()]
    if name and not matches: raise ValueError('Requested ligand not found')
    return groups, max(matches,key=len) if matches else []


def pdb_structure_analyze(args):
    atoms=_atoms(args); protein=[a for a in atoms if a['record']=='ATOM']; groups,ligand=_ligand(atoms,args.get('ligand_resn'))
    cutoff=float(args.get('contact_cutoff',4.5))
    if not 0<cutoff<=30: raise ValueError('contact_cutoff must be in (0,30]')
    chains=defaultdict(set)
    for a in protein: chains[a['chain']].add((a['resseq'],a['resname']))
    # Spatial cells avoid O(N squared) full atom-pair scans.
    grid=defaultdict(list)
    for a in (ligand or protein): grid[tuple(math.floor(x/cutoff) for x in a['xyz'])].append(a)
    contacts={}
    for a in protein:
        cell=tuple(math.floor(x/cutoff) for x in a['xyz'])
        for delta in itertools.product((-1,0,1),repeat=3):
            for b in grid.get(tuple(cell[i]+delta[i] for i in range(3)),[]):
                if not ligand and a['chain']==b['chain']: continue
                distance=math.dist(a['xyz'],b['xyz'])
                key=(a['chain'],a['resname'],a['resseq'])
                if distance<=cutoff: contacts[key]=min(contacts.get(key,float('inf')),distance)
    bvals=[a['b'] for a in protein or atoms]
    return {'total_atoms':len(atoms),'chains':[{'chain':k,'residue_count':len(v)} for k,v in sorted(chains.items())], 'ligands':[{'chain':k[0],'resname':k[1],'resseq':k[2],'atom_count':len(v)} for k,v in groups.items()], 'bfactor_plddt':{'mean':statistics.mean(bvals),'min':min(bvals),'max':max(bvals),'high_confidence_fraction':sum(b>=70 for b in bvals)/len(bvals),'very_high_confidence_fraction':sum(b>=90 for b in bvals)/len(bvals)}, 'confidence_note':'B factors only represent pLDDT for predicted structures explicitly using that convention.', 'contact_mode':'ligand' if ligand else 'inter_chain', 'contacts':[dict(chain=k[0],resname=k[1],resseq=k[2],min_dist_angstrom=round(d,4)) for k,d in sorted(contacts.items(),key=lambda item:item[1])], 'bounding_box':_bbox(atoms),'ligand_bounding_box':_bbox(ligand) if ligand else None}


def docking_box_and_config(args):
    atoms=_atoms(args)
    if args.get('residues'):
        wanted=set(args['residues']); selected=[a for a in atoms if a['chain']+':'+a['resseq'] in wanted]
        if {a['chain']+':'+a['resseq'] for a in selected} != wanted: raise ValueError('Some requested residues were not found')
    else: _,selected=_ligand(atoms,args.get('ligand_resn'))
    if not selected: raise ValueError('Provide a ligand or residues to define the search box')
    padding=float(args.get('padding',6))
    if not math.isfinite(padding) or padding<0: raise ValueError('Invalid padding')
    box=_bbox(selected,padding)
    for axis in 'xyz': box['size_'+axis]=min(40,max(12,box['size_'+axis]))
    exhaustiveness=int(args.get('exhaustiveness',8)); modes=int(args.get('num_modes',9))
    if exhaustiveness<1 or modes<1: raise ValueError('exhaustiveness and num_modes must be positive')
    lines=[]
    for key,default in [('receptor_pdbqt','receptor.pdbqt'),('ligand_pdbqt','ligand.pdbqt')]:
        value=str(args.get(key,default))
        if '\n' in value or '\r' in value: raise ValueError('Invalid PDBQT path')
        lines.append(key.split('_')[0]+' = '+value)
    lines += [f'{k} = {v:.3f}' for k,v in box.items()]+[f'exhaustiveness = {exhaustiveness}',f'num_modes = {modes}']
    corners=list(itertools.product((-1,1),repeat=3)); vertices=[]
    for i,a in enumerate(corners):
        for b in corners[i+1:]:
            if sum(x!=y for x,y in zip(a,b))==1:
                for c in (a,b): vertices += [box['center_'+axis]+c[j]*box['size_'+axis]/2 for j,axis in enumerate('xyz')]
    snippet='python\nfrom pymol.cgo import BEGIN, LINES, COLOR, VERTEX, END\nfrom pymol import cmd\nobj = [BEGIN, LINES, COLOR, 0.2, 0.5, 0.7]\n'
    snippet+=f'coords = {vertices!r}\nfor i in range(0,len(coords),3): obj.extend([VERTEX]+coords[i:i+3])\nobj.append(END)\ncmd.load_cgo(obj,"docking_box")\npython end\n'
    return {'box':box,'vina_config':'\n'.join(lines)+'\n','vina_command':'vina --config vina_config.txt --out docking_out.pdbqt','pymol_box_snippet':snippet,'notes':'Box dimensions are clamped to 12–40 A; verify large ligands fit before docking. PDBQT preparation is separate.'}

AA='ACDEFGHIKLMNPQRSTVWY'
MASS=dict(zip(AA,[89.0935,121.159,133.1032,147.1299,165.19,75.0669,155.1552,131.1736,146.1882,131.1736,149.2124,132.1184,115.131,146.1451,174.2017,105.093,119.1197,117.1469,204.2262,181.1894]))
HYDRO=dict(zip(AA,[1.8,2.5,-3.5,-3.5,2.8,-.4,-3.2,4.5,-3.9,3.8,1.9,-3.5,-1.6,-3.5,-4.5,-.8,-.7,4.2,-.9,-1.3]))


def _records(text):
    return fasta(text) if text.lstrip().startswith('>') else [('sequence',re.sub(r'\s+','',text).upper())]


def protein_physicochem(args):
    records=_records(read_input(args,'sequence'))
    if not 1<=len(records)<=50: raise ValueError('Provide 1–50 sequences')
    result=[]
    for name,seq in records:
        if not seq or set(seq)-set(AA): raise ValueError('Protein sequence must contain only the 20 standard amino acids')
        c=Counter(seq); n=len(seq)
        def charge(ph):
            nt={'A':7.59,'M':7,'S':6.93,'P':8.36,'T':6.82,'V':7.44,'E':7.7}.get(seq[0],7.5)
            ct={'D':4.55,'E':4.75}.get(seq[-1],3.55)
            return 1/(1+10**(ph-nt))+sum(c[a]/(1+10**(ph-p)) for a,p in [('K',10),('R',12),('H',5.98)])-1/(1+10**(ct-ph))-sum(c[a]/(1+10**(p-ph)) for a,p in [('D',4.05),('E',4.45),('C',9),('Y',10)])
        lo,hi=0.,14.
        for _ in range(60):
            mid=(lo+hi)/2
            if charge(mid)>0: lo=mid
            else: hi=mid
        mw=sum(MASS[a]*v for a,v in c.items())-(n-1)*18.0153; extinction=5500*c['W']+1490*c['Y']
        result.append({'id':name,'length':n,'molecular_weight_da':mw,'molecular_weight_kda':mw/1000,'theoretical_pi':(lo+hi)/2,'gravy':sum(HYDRO[a]*v for a,v in c.items())/n,'aromaticity':sum(c[a] for a in 'FWY')/n,'net_charge_ph74':charge(7.4),'extinction_280_reduced':extinction,'extinction_280_disulfide':extinction+125*(c['C']//2),'acidic_percent':100*sum(c[a] for a in 'DE')/n,'basic_percent':100*sum(c[a] for a in 'KRH')/n,'hydrophobic_percent':100*sum(c[a] for a in 'AVILMFWY')/n,'amino_acid_composition':{a:{'count':c[a],'percent':100*c[a]/n} for a in AA}})
    return {'sequences':result,'method':'Average isotopic masses; Bjellqvist terminal/side-chain pKa; Kyte-Doolittle GRAVY.'}

NN={'AA':(-7.9,-22.2),'TT':(-7.9,-22.2),'AT':(-7.2,-20.4),'TA':(-7.2,-21.3),'CA':(-8.5,-22.7),'TG':(-8.5,-22.7),'GT':(-8.4,-22.4),'AC':(-8.4,-22.4),'CT':(-7.8,-21),'AG':(-7.8,-21),'GA':(-8.2,-22.2),'TC':(-8.2,-22.2),'CG':(-10.6,-27.2),'GC':(-9.8,-24.4),'GG':(-8,-19.9),'CC':(-8,-19.9)}
RC=str.maketrans('ACGT','TGCA')

def _dna(text):
    records=_records(text)
    if len(records)!=1 or not records[0][1] or set(records[0][1])-set('ACGT'): raise ValueError('Provide one unambiguous A/C/G/T sequence')
    return records[0][1]


def _complement_run(a,b):
    b=b.translate(RC)[::-1]; best=0
    for offset in range(-len(b)+1,len(a)):
        run=0
        for i in range(max(0,offset),min(len(a),offset+len(b))):
            run=run+1 if a[i]==b[i-offset] else 0; best=max(best,run)
    return best


def primer_design_eval(args):
    salt=float(args.get('na_mM',50))
    if not math.isfinite(salt) or salt<=0: raise ValueError('na_mM must be positive')
    primers={}; warnings=[]
    for label in ('forward_primer','reverse_primer'):
        if not args.get(label): continue
        seq=_dna(args[label]); n=len(seq)
        if not 2<=n<=200: raise ValueError('Primer length must be 2–200')
        dh=.2; ds=-5.7
        for end in (seq[0],seq[-1]):
            if end in 'AT': dh+=2.2; ds+=6.9
        for i in range(n-1): h,s=NN[seq[i:i+2]]; dh+=h; ds+=s
        symmetric=seq==seq.translate(RC)[::-1]
        if symmetric: ds-=1.4
        ds+=.368*(n-1)*math.log(salt/1000)
        tm=1000*dh/(ds+1.987*math.log(250e-9/(1 if symmetric else 4)))-273.15
        run=max(len(list(g)) for _,g in itertools.groupby(seq)); selfscore=_complement_run(seq,seq)
        hairpin=max((_complement_run(seq[:i],seq[j:]) for i in range(1,n) for j in range(i+3,n)),default=0)
        gc=100*(seq.count('G')+seq.count('C'))/n
        clamp=seq[-1] in 'GC' and sum(c in 'GC' for c in seq[-5:])<=3
        if not 18<=n<=30: warnings.append(label+': length outside 18–30')
        if not 35<=gc<=65: warnings.append(label+': GC outside 35–65%')
        if not clamp: warnings.append(label+': missing or excessive 3-prime GC clamp')
        if run>=5 or selfscore>=5 or hairpin>=4: warnings.append(label+': homopolymer or secondary-structure risk')
        primers[label]={'sequence':seq,'length':n,'gc_percent':gc,'tm_nn_celsius':tm,'tm_wallace_celsius':2*(seq.count('A')+seq.count('T'))+4*(seq.count('G')+seq.count('C')),'gc_clamp_3prime':clamp,'max_homopolymer_run':run,'self_complementarity_score':selfscore,'hairpin_risk_score':hairpin}
    if 'forward_primer' not in primers: raise ValueError('forward_primer is required')
    dimer=None; amplicons=[]
    f=primers['forward_primer']['sequence']; r=primers.get('reverse_primer',{}).get('sequence')
    if r:
        dimer=_complement_run(f,r)
        if dimer>=5: warnings.append('Primer-dimer risk: complementary run >= 5')
        if abs(primers['forward_primer']['tm_nn_celsius']-primers['reverse_primer']['tm_nn_celsius'])>5: warnings.append('Primer Tm difference exceeds 5 C')
    bindings={}
    if args.get('template_seq'):
        template=_dna(args['template_seq'])
        def positions(s): return [m.start()+1 for m in re.finditer('(?='+s+')',template)]
        fs=positions(f); rs=positions(r.translate(RC)[::-1]) if r else []
        bindings={'forward_starts':fs,'reverse_starts':rs,'coordinate_system':'1-based inclusive; reverse binds reverse-complement on plus template'}
        if r:
            amplicons=[{'start':a,'end':b+len(r)-1,'length':b+len(r)-a} for a in fs for b in rs if b>=a+len(f)]
            if not amplicons: warnings.append('No exact inward-facing primer pair found')
        elif not fs: warnings.append('Forward primer has no exact template binding site')
    return {'primers':primers,'primer_dimer_score':dimer,'binding_coordinates':bindings,'amplicons':amplicons,'warnings':warnings,'pass':not warnings,'method':'SantaLucia 1998 NN; monovalent salt entropy correction; 250 nM total strand concentration. Structure scores are screening heuristics, not thermodynamic predictions.'}


def _summary(values):
    return {'mean':statistics.mean(values) if values else None,'median':statistics.median(values) if values else None,'min':min(values) if values else None,'max':max(values) if values else None}


def vcf_variant_summary(args):
    text=read_input(args,'vcf_text'); counts=Counter(); chroms=Counter(); quals=[]; depths=[]; top=[]; ti=tv=total=passed=0
    if not any(l.startswith('#CHROM\t') for l in text.splitlines()): raise ValueError('VCF #CHROM header required')
    for line in text.splitlines():
        if not line or line.startswith('#'): continue
        fields=line.split('\t')
        if len(fields)<8: raise ValueError('VCF needs at least 8 columns')
        chrom,pos,vid,ref,alts,qual,filt,info=fields[:8]; total+=1; chroms[chrom]+=1; passed+=filt=='PASS'
        annotation=dict(s.split('=',1) if '=' in s else (s,True) for s in info.split(';') if s!='.')
        for value,target in [(qual,quals),(annotation.get('DP','.'),depths)]:
            try:
                number=float(value)
                if math.isfinite(number): target.append(number)
            except (ValueError,TypeError): pass
        for alt in alts.split(','):
            if alt.startswith('<') or alt in ('.','*') or '[' in alt or ']' in alt: counts['other']+=1; continue
            if len(ref)==len(alt)==1:
                counts['SNV']+=1
                if ref+alt in ('AG','GA','CT','TC'): ti+=1
                elif ref in 'ACGT' and alt in 'ACGT' and ref!=alt: tv+=1
            elif len(ref)==len(alt): counts['MNV']+=1
            elif len(ref)<len(alt): counts['insertion']+=1
            else: counts['deletion']+=1
        if any(k in annotation for k in ('ANN','CSQ','GENE')):
            top.append({'chrom':chrom,'pos':int(pos),'id':vid,'ref':ref,'alt':alts,'qual':None if qual=='.' else float(qual),'annotations':{k:annotation[k] for k in ('ANN','CSQ','GENE') if k in annotation}})
    top.sort(key=lambda v:v['qual'] if v['qual'] is not None else -math.inf,reverse=True)
    return {'total_variants':total,'pass_count':passed,'variant_types':{k:counts[k] for k in ('SNV','insertion','deletion','MNV','other')},'transitions':ti,'transversions':tv,'ti_tv_ratio':ti/tv if tv else None,'chromosome_counts':dict(chroms),'qual':_summary(quals),'dp':_summary(depths),'top_annotated_variants':top[:20],'count_note':'total/PASS count records; variant_types count alternate alleles; DP uses INFO DP.'}


def msa_conservation_summary(args):
    records=fasta(read_input(args,'alignment_fasta'))
    if not records or not records[0][1] or len({len(s) for _,s in records})!=1: raise ValueError('Alignment must contain equal nonzero length sequences')
    threshold=float(args.get('conserved_threshold',.8))
    if not 0<=threshold<=1: raise ValueError('Invalid conservation threshold')
    n=len(records); length=len(records[0][1]); consensus=[]; entropy=[]; gaps=[]; conserved=[]
    for i,col in enumerate(zip(*(s for _,s in records)),1):
        c=Counter(x for x in col if x not in '-.'); non=sum(c.values()); residue,count=c.most_common(1)[0] if c else ('-',0)
        consensus.append(residue); gaps.append(1-non/n); entropy.append(-sum((v/non)*math.log2(v/non) for v in c.values()) if non else 0)
        if count/n>=threshold: conserved.append(i)
    # Exact pairwise summary without retaining a large NxN matrix.
    matrix=[[1. if i==j else None for j in range(n)] for i in range(n)] if n<=20 else None
    pairs=[]
    if n>500: raise ValueError('At most 500 sequences for exact pairwise identity')
    for i,(_,a) in enumerate(records):
        for j in range(i+1,n):
            b=records[j][1]; valid=[(x,y) for x,y in zip(a,b) if x not in '-.' and y not in '-.']
            identity=sum(x==y for x,y in valid)/len(valid) if valid else None
            if identity is not None: pairs.append(identity)
            if matrix is not None: matrix[i][j]=matrix[j][i]=identity
    return {'sequence_count':n,'alignment_length':length,'consensus_sequence':''.join(consensus),'column_entropy':entropy,'column_gap_fraction':gaps,'entropy_summary':_summary(entropy),'gap_fraction_summary':_summary(gaps),'conserved_count':len(conserved),'conserved_positions':conserved,'pairwise_identity':{**_summary(pairs),'matrix':matrix,'sequence_ids':[name for name,_ in records]},'method':'Conservation denominator includes gaps; entropy and pairwise identity exclude gaps; all-gap identity is null.'}


def enrich_ora_offline(args):
    genes=args['gene_list']; genes=set(filter(None,re.split(r'[,\s]+',genes))) if isinstance(genes,str) else set(genes)
    sets=args.get('gene_sets')
    if sets is None:
        sets={}
        for line in args.get('gmt_text','').splitlines():
            fields=line.split('\t')
            if len(fields)<3: raise ValueError('GMT needs name, description and genes')
            sets[fields[0]]=fields[2:]
    sets={k:set(v) for k,v in sets.items()}; union=set().union(*sets.values()) if sets else set()
    background=int(args.get('background_size',max(20000,len(union|genes))))
    if not genes or not sets or background<len(union|genes): raise ValueError('Require genes, gene sets and background covering their union')
    cutoff=float(args.get('padj_cutoff',.05))
    if not 0<=cutoff<=1: raise ValueError('Invalid padj_cutoff')
    def lc(n,k): return math.lgamma(n+1)-math.lgamma(k+1)-math.lgamma(n-k+1) if 0<=k<=n else -math.inf
    rows=[]; N=background; n=len(genes)
    for name,values in sets.items():
        K=len(values); overlap=sorted(genes&values); k=len(overlap); low=max(k,0,n-(N-K)); high=min(K,n)
        logs=[lc(K,x)+lc(N-K,n-x)-lc(N,n) for x in range(low,high+1)]
        peak=max(logs,default=-math.inf); p=min(1.,math.exp(peak)*sum(math.exp(v-peak) for v in logs)) if logs else 0.
        b=n-k; c=K-k; d=N-K-n+k
        rows.append({'pathway':name,'set_size':K,'overlap_count':k,'overlap_genes':overlap,'p_value':p,'odds_ratio':k*d/(b*c) if b*c else None,'fold_enrichment':k*N/(n*K) if K else 0})
    rows.sort(key=lambda r:r['p_value']); running=1.
    for i in range(len(rows)-1,-1,-1):
        running=min(running,rows[i]['p_value']*len(rows)/(i+1)); rows[i]['padj']=running; rows[i]['significant']=running<=cutoff
    return {'results':rows,'background_size':N,'query_size':n,'significant_count':sum(r['significant'] for r in rows),'method':'Hypergeometric upper tail with log-gamma combinations; BH across all gene sets; undefined odds ratio is null.'}

def extract_reference_visual_spec(args):
    path = allowed_path(args['file_path'])
    # Keep stdlib-only MCP discovery/initialization working without site packages.
    from app import plot_critic
    return plot_critic.extract_reference_visual_spec(path)


def audit_generated_figure(args):
    generated = allowed_path(args['generated_path'])
    reference = allowed_path(args['reference_path']) if args.get('reference_path') else None
    from app import plot_critic
    return plot_critic.audit_generated_figure(generated, reference)


def list_bio_pipelines(args=None):
    from app import bio_pipelines
    return {'pipelines': bio_pipelines.PIPELINE_CATALOG}


def run_bio_pipeline(args):
    if not isinstance(args.get('work_dir'), str) or not args['work_dir'].strip():
        raise ValueError('work_dir is required')
    work_dir = allowed_path(args['work_dir'])
    if not work_dir.is_dir():
        raise ValueError('work_dir must be an existing allowed workspace')
    params = args.get('params')
    if params is not None and not isinstance(params, dict):
        raise ValueError('params must be an object')
    from app import bio_pipelines
    result = bio_pipelines.run_pipeline(str(args.get('pipeline_id') or ''), work_dir, params or {})
    return {'ok': True, **result}


HANDLERS={f.__name__:f for f in (pymol_status,pymol_script_generate,pymol_run,pdb_structure_analyze,docking_box_and_config,protein_physicochem,primer_design_eval,vcf_variant_summary,msa_conservation_summary,enrich_ora_offline,extract_reference_visual_spec,audit_generated_figure,list_bio_pipelines,run_bio_pipeline)}
S={'type':'string'}; N={'type':'number'}; I={'type':'integer'}
PDB={'pdb_text':S,'file_path':S}
PROPERTIES={
 'list_bio_pipelines':{},
 'run_bio_pipeline':{'pipeline_id':S,'work_dir':S,'params':{'type':'object'}},
 'extract_reference_visual_spec':{'file_path':S},
 'audit_generated_figure':{'generated_path':S,'reference_path':S},
 'pymol_status':{},
 'pymol_script_generate':{'preset':{'type':'string','enum':['cartoon_plddt','ligand_pocket','interface_view','align_super','mutation_site','surface_electrostatic']},**{k:S for k in ('input_structure','second_structure','ligand_resn','chain','mutation_resi','output_png','save_script_path')},'width':{'type':'integer','default':2400},'height':{'type':'integer','default':1800},'dpi':{'type':'integer','default':300}},
 'pymol_run':{**{k:S for k in ('pml_script','script_path','work_dir')},'timeout':{'type':'number','maximum':120,'default':120}},
 'pdb_structure_analyze':{**PDB,'pdb_id':S,'contact_cutoff':{'type':'number','default':4.5},'ligand_resn':S},
 'docking_box_and_config':{**PDB,'ligand_resn':S,'residues':{'type':'array','items':S},'padding':{'type':'number','default':6},'exhaustiveness':{'type':'integer','default':8},'num_modes':{'type':'integer','default':9},'receptor_pdbqt':S,'ligand_pdbqt':S},
 'protein_physicochem':{'sequence':S,'file_path':S},
 'primer_design_eval':{'forward_primer':S,'reverse_primer':S,'template_seq':S,'na_mM':{'type':'number','default':50}},
 'vcf_variant_summary':{'vcf_text':S,'file_path':S},
 'msa_conservation_summary':{'alignment_fasta':S,'file_path':S,'conserved_threshold':{'type':'number','default':.8}},
 'enrich_ora_offline':{'gene_list':{'oneOf':[S,{'type':'array','items':S}]},'gene_sets':{'type':'object','additionalProperties':{'type':'array','items':S}},'gmt_text':S,'background_size':I,'padj_cutoff':{'type':'number','default':.05}}}
REQUIRED={'pymol_script_generate':['preset','input_structure'],'primer_design_eval':['forward_primer'],'enrich_ora_offline':['gene_list'],'extract_reference_visual_spec':['file_path'],'audit_generated_figure':['generated_path'],'run_bio_pipeline':['pipeline_id','work_dir']}
DESCRIPTIONS={
 'list_bio_pipelines':'List standardized bioinformatics SOPs, required inputs, output artifacts and default parameters.',
 'run_bio_pipeline':'Run a deterministic bioinformatics SOP inside an allowed workspace; return QC, figures and a reproducibility manifest.',
 'extract_reference_visual_spec':'Extract exact sampled hex palette, aspect ratio, figsize and estimated panel layout from a workspace reference image, offline.',
 'audit_generated_figure':'Audit a workspace figure for publication risks and optional reference similarity; return issues and Chinese code revision instructions.',
 'pymol_status':'Detect structural biology CLIs and Python modules; return China mirror installation hints.',
 'pymol_script_generate':'Generate publication-grade PML for pLDDT, pocket, interface, alignment, mutation or qualitative electrostatics.',
 'pymol_run':'Execute trusted local PyMOL code (not sandboxed) inside an allowed workspace, timeout <=120s; preserve script if unavailable.',
 'pdb_structure_analyze':'Analyze first-model PDB atoms, chains, ligands, confidence, geometric contacts and bounding boxes.',
 'docking_box_and_config':'Compute ligand/residue-centered Vina search box, config and PyMOL CGO visualization.',
 'protein_physicochem':'Offline standard amino-acid physicochemistry for up to 50 sequences.',
 'primer_design_eval':'SantaLucia NN primer Tm, GC clamp, heuristic secondary structure and exact template binding.',
 'vcf_variant_summary':'Offline VCF record/allele counts, Ti/Tv, QUAL/INFO DP and annotation summary.',
 'msa_conservation_summary':'Aligned FASTA consensus, entropy, gaps and exact pairwise identity.',
 'enrich_ora_offline':'Offline hypergeometric ORA and BH FDR with supplied gene sets/GMT.'}
TOOLS=[{'name':name,'description':DESCRIPTIONS[name], 'inputSchema':{'type':'object','properties':PROPERTIES[name],'required':REQUIRED.get(name,[])}} for name in HANDLERS]
async def handle_request(msg):
    rid=msg.get('id'); method=msg.get('method'); params=msg.get('params') or {}
    if method and method.startswith('notifications/'): return None
    if method=='initialize': result={'protocolVersion':'2024-11-05','capabilities':{'tools':{}},'serverInfo':{'name':'bio-struct','version':config.APP_VERSION}}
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
