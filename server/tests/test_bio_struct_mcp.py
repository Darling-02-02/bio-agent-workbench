import asyncio
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

import httpx
from app import bio_struct_mcp as bio, config, db, main, mcp_manager, seed, env_doctor
from enhancement_support import BackendCase


def pdb_atom(serial,record,resn,chain,resi,x,y,z,b=80):
    return f'{record:<6}{serial:5d}  CA  {resn:>3} {chain}{resi:4d}    {x:8.3f}{y:8.3f}{z:8.3f}{1:6.2f}{b:6.2f}           C  '

PDB='\n'.join([pdb_atom(1,'ATOM','ALA','A',1,0,0,0,90),pdb_atom(2,'ATOM','GLY','A',2,15,0,0,50),pdb_atom(3,'ATOM','SER','B',1,0,3,0,80),pdb_atom(4,'HETATM','ATP','A',10,2,0,0),pdb_atom(5,'HETATM','ATP','A',10,3,0,0),pdb_atom(6,'HETATM','HOH','A',11,0,1,0)])


class StructToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        for key in ('WORKSPACES_DIR','DATA_DIR'):
            p=patch.object(config,key,self.root);p.start();self.addCleanup(p.stop)

    def test_status_missing_and_configured_executables(self):
        with patch.object(bio.shutil,'which',return_value=None),patch.object(bio.importlib.util,'find_spec',return_value=None):
            status=bio.pymol_status()
        self.assertFalse(status['pymol_available'])
        self.assertIn('conda-forge',status['tools']['pymol']['install_hint'])
        self.assertIn('tuna',status['tools']['rdkit_module']['install_hint'])
        exe=self.root/'pymol.exe';exe.touch()
        mcp_manager.save_bio_tools_config({'pymol_path':str(exe),'vina_path':str(exe)})
        self.assertEqual(bio._exe('pymol'),str(exe))
        self.assertEqual(bio._exe('vina'),str(exe))

    def test_generate_all_presets(self):
        for preset in bio.PROPERTIES['pymol_script_generate']['preset']['enum']:
            result=bio.pymol_script_generate({'preset':preset,'input_structure':'1UBQ','second_structure':'2UBQ','mutation_resi':'175','chain':'A','save_script_path':preset+'.pml'})
            self.assertTrue(Path(result['saved_path']).is_file())
            for fragment in ('bg_color white','set antialias, 2','ray 2400, 1800','dpi=300'):
                self.assertIn(fragment,result['pml_script'])
        with self.assertRaises(ValueError): bio.pymol_script_generate({'preset':'mutation_site','input_structure':'1UBQ','mutation_resi':'1; quit'})
        with self.assertRaises(ValueError): bio.pymol_script_generate({'preset':'cartoon_plddt','input_structure':'../outside.pdb'})

    def test_run_fallback_and_success_and_timeout(self):
        with patch.object(bio,'_exe',return_value=None):
            result=bio.pymol_run({'pml_script':'quit'})
        self.assertFalse(result['ok']);self.assertTrue(Path(result['saved_path']).exists())
        self.assertIn('tuna',result['install_instructions'])
        (self.root/'render.png').touch()
        with patch.object(bio,'_exe',return_value='pymol'),patch.object(bio.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'ok','')) as run:
            result=bio.pymol_run({'script_path':result['saved_path'],'timeout':999})
        self.assertTrue(result['ok']);self.assertIn(str(self.root/'render.png'),result['generated_files']);self.assertEqual(run.call_args.kwargs['timeout'],120)
        with patch.object(bio,'_exe',return_value='pymol'),patch.object(bio.subprocess,'run',side_effect=subprocess.TimeoutExpired('pymol',1)):
            self.assertFalse(bio.pymol_run({'pml_script':'quit'})['ok'])
        with self.assertRaises(ValueError): bio.pymol_run({'script_path':str(self.root.parent/'escape.pml')})

    def test_pdb_contacts_and_boxes(self):
        result=bio.pdb_structure_analyze({'pdb_text':PDB})
        self.assertEqual(result['total_atoms'],6);self.assertEqual(result['chains'][0]['residue_count'],2)
        self.assertEqual(len(result['ligands']),1);self.assertEqual(result['contacts'][0]['resseq'],'1')
        self.assertEqual(result['contacts'][0]['min_dist_angstrom'],2)
        self.assertEqual(result['bfactor_plddt']['mean'],220/3)
        result=bio.docking_box_and_config({'pdb_text':PDB,'ligand_resn':'ATP'})
        self.assertEqual(result['box']['center_x'],2.5);self.assertEqual(result['box']['size_x'],13)
        self.assertIn('exhaustiveness = 8',result['vina_config']);self.assertIn('load_cgo',result['pymol_box_snippet'])
        box=bio.docking_box_and_config({'pdb_text':PDB,'residues':['A:1','A:2'],'padding':100})['box']
        self.assertEqual(box['size_x'],40)
        no_lig='\n'.join(l for l in PDB.splitlines() if l.startswith('ATOM'))
        result=bio.pdb_structure_analyze({'pdb_text':no_lig})
        self.assertEqual(result['contact_mode'],'inter_chain');self.assertEqual(len(result['contacts']),2)
        with self.assertRaises(ValueError): bio.docking_box_and_config({'pdb_text':PDB,'residues':['Z:99']})
        path=self.root/'protein.pdb';path.write_text(PDB)
        self.assertEqual(bio.pdb_structure_analyze({'file_path':str(path)})['total_atoms'],6)

    def test_remote_structure_sources(self):
        with patch.object(bio,'_fetch',return_value=PDB) as fetch:
            self.assertEqual(bio.pdb_structure_analyze({'pdb_id':'1UBQ'})['total_atoms'],6)
            self.assertIn('1UBQ.pdb',fetch.call_args.args[0])
        with patch.object(bio,'_fetch',side_effect=[json.dumps([{'pdbUrl':'https://alphafold.ebi.ac.uk/files/test.pdb'}]),PDB]):
            self.assertEqual(bio.pdb_structure_analyze({'pdb_id':'AF-P04637'})['total_atoms'],6)

    def test_physicochem(self):
        result=bio.protein_physicochem({'sequence':'>a\nACDEFGHIKLMNPQRSTVWY\n>b\nWWCCYY'})['sequences']
        self.assertEqual(result[0]['length'],20);self.assertAlmostEqual(result[0]['aromaticity'],.15)
        self.assertAlmostEqual(result[0]['molecular_weight_da'],2395.7,delta=1)
        self.assertEqual(result[1]['extinction_280_reduced'],13980)
        self.assertEqual(result[1]['extinction_280_disulfide'],14105)
        acidic=bio.protein_physicochem({'sequence':'DDDEEE'})['sequences'][0]
        self.assertLess(acidic['theoretical_pi'],4);self.assertLess(acidic['net_charge_ph74'],0)
        with self.assertRaises(ValueError): bio.protein_physicochem({'sequence':'ABX'})

    def test_primers(self):
        f='ACGTTGCAACGTTGCAACGC';r='GCTAGCTAGCTAGCTAGCGC'
        template=f+'AAAAAAA'+r.translate(bio.RC)[::-1]
        result=bio.primer_design_eval({'forward_primer':f,'reverse_primer':r,'template_seq':template})
        self.assertEqual(result['amplicons'][0]['length'],len(template));self.assertEqual(result['binding_coordinates']['forward_starts'],[1])
        self.assertTrue(40<result['primers']['forward_primer']['tm_nn_celsius']<80)
        low=bio.primer_design_eval({'forward_primer':f,'na_mM':10})
        self.assertLess(low['primers']['forward_primer']['tm_nn_celsius'],result['primers']['forward_primer']['tm_nn_celsius'])
        bad=bio.primer_design_eval({'forward_primer':'AAAAAAAAAAAAAAAAAAAA'})
        self.assertFalse(bad['pass']);self.assertEqual(bad['primers']['forward_primer']['max_homopolymer_run'],20)

    def test_vcf(self):
        text='##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n'
        text+='1\t1\t.\tA\tG,C\t20\tPASS\tDP=10;GENE=TP53\n1\t2\t.\tA\tAT\t40\tq10\tDP=20\n2\t3\t.\tAT\tA\t.\tPASS\t.\n2\t4\t.\tAT\tGC\t60\tPASS\tANN=x\n'
        result=bio.vcf_variant_summary({'vcf_text':text})
        self.assertEqual(result['total_variants'],4);self.assertEqual(result['pass_count'],3)
        self.assertEqual(result['variant_types'],{'SNV':2,'insertion':1,'deletion':1,'MNV':1,'other':0})
        self.assertEqual(result['ti_tv_ratio'],1);self.assertEqual(result['qual']['median'],40);self.assertEqual(result['dp']['mean'],15)
        self.assertEqual(result['top_annotated_variants'][0]['pos'],4)

    def test_msa(self):
        result=bio.msa_conservation_summary({'alignment_fasta':'>a\nACG-\n>b\nACT-\n>c\nACG-','conserved_threshold':.8})
        self.assertEqual(result['conserved_positions'],[1,2]);self.assertEqual(result['consensus_sequence'],'ACG-')
        self.assertAlmostEqual(result['column_entropy'][2],.918295834)
        self.assertEqual(result['column_gap_fraction'][-1],1)
        self.assertAlmostEqual(result['pairwise_identity']['mean'],7/9)
        with self.assertRaises(ValueError): bio.msa_conservation_summary({'alignment_fasta':'>a\nAC\n>b\nA'})

    def test_ora_exact_and_bh(self):
        result=bio.enrich_ora_offline({'gene_list':['a','b'],'gene_sets':{'hit':['a','b'],'miss':['c','d']},'background_size':10})
        hit=result['results'][0]
        self.assertAlmostEqual(hit['p_value'],1/45);self.assertAlmostEqual(hit['padj'],2/45)
        self.assertEqual(hit['fold_enrichment'],5);self.assertEqual(hit['overlap_genes'],['a','b'])
        self.assertEqual(bio.enrich_ora_offline({'gene_list':'a,b','gmt_text':'p\tdesc\ta\tb'})['query_size'],2)
        with self.assertRaises(ValueError): bio.enrich_ora_offline({'gene_list':['a'],'gene_sets':{'p':['b']},'background_size':1})

    def test_manager_and_protocol(self):
        self.assertEqual([s['id'] for s in mcp_manager.all_servers() if s['builtin']],['bio','bio-tools','bio-struct'])
        for operation in (lambda:mcp_manager.delete_external_server('bio-struct'),lambda:mcp_manager.add_external_server({'id':'bio-struct','command':'bad'})):
            with self.assertRaises(ValueError): operation()
        self.assertIn('bio-struct',mcp_manager.client_configs()['codex'])
        self.assertTrue(mcp_manager._builtin_command('bio-struct')[0][-1].endswith('bio_struct_mcp.py'))
        with patch.object(sys,'frozen',True,create=True): self.assertIn('--mcp-struct',mcp_manager._builtin_command('bio-struct')[0])
        result=asyncio.run(bio.handle_request({'id':1,'method':'tools/list'}))
        self.assertEqual(len(result['result']['tools']),14)
        failed=asyncio.run(bio.handle_request({'id':2,'method':'tools/call','params':{'name':'protein_physicochem','arguments':{'sequence':'??'}}}))
        self.assertTrue(failed['result']['isError'])
        proc=subprocess.run([sys.executable,"-S",str(Path(bio.__file__))],input='{"jsonrpc":"2.0","id":1,"method":"initialize"}\n',capture_output=True,text=True,timeout=20)
        self.assertEqual(json.loads(proc.stdout)['result']['serverInfo']['name'],'bio-struct')

    def test_install_mirror(self):
        with patch.object(env_doctor.shutil,'which',return_value='conda'):
            cmd,_=env_doctor.resolve_install_command('cli_pymol','tuna')
        self.assertIn(bio.TUNA+'conda-forge',cmd);self.assertIn('pymol-open-source',cmd)


class StructApiTests(BackendCase):
    async def test_profile_validation_and_auth(self):
        result=await self.client.patch('/api/auth/me',json={'name':'  New name  '})
        self.assertEqual(result.status_code,200);self.assertEqual(result.json()['user']['name'],'New name')
        self.assertEqual((await self.client.patch('/api/auth/me',json={'email':'updated@example.test'})).status_code,200)
        for payload in ({'email':'invalid'},{'new_password':'12345678'},{'name':''},{'name':'x'*61},{'name':None}):
            self.assertEqual((await self.client.patch('/api/auth/me',json=payload)).status_code,400)
        self.client.cookies.clear()
        self.assertEqual((await self.client.patch('/api/auth/me',json={'name':'X'})).status_code,401)

    async def test_personal_profile_password_and_uniqueness(self):
        await self.client.post('/api/auth/register',json={'email':'person@example.com','name':'Person','password':'originalpass'})
        db.create_user(self.conn,'taken@example.com','Taken','password123')
        self.assertEqual((await self.client.patch('/api/auth/me',json={'email':'taken@example.com'})).status_code,409)
        for payload in ({'new_password':'short','current_password':'originalpass'},{'new_password':'password123','current_password':'wrong'},{'email':'invalid'}):
            self.assertEqual((await self.client.patch('/api/auth/me',json=payload)).status_code,400)
        result=await self.client.patch('/api/auth/me',json={'name':'Updated','email':'new@example.com','current_password':'originalpass','new_password':'newpassword123'})
        self.assertEqual(result.status_code,200);self.assertEqual(result.json()['user']['email'],'new@example.com')
        self.assertEqual(result.json()['user']['name'],'Updated')
        self.assertEqual((await self.client.post('/api/auth/login',json={'email':'new@example.com','password':'newpassword123'})).status_code,200)
        self.assertEqual((await self.client.post('/api/auth/login',json={'email':'new@example.com','password':'originalpass'})).status_code,401)

    async def test_version_local_and_checked(self):
        self.client.cookies.clear()
        with patch.object(httpx.AsyncClient,'get',side_effect=AssertionError('network forbidden')):
            result=await main.app_version()
        self.assertEqual(result['version'],config.APP_VERSION);self.assertFalse(result['checked'])
        self.assertEqual((await self.client.get('/api/app/version')).status_code,200)
        response=httpx.Response(200,json=[{'tag_name':'v0.4.1','prerelease':False,'html_url':'https://github.com/Darling-02-02/bio-agent-workbench/releases/tag/v0.4.1'}],request=httpx.Request('GET','https://api.github.com'))
        with patch.object(httpx.AsyncClient,'get',new=AsyncMock(return_value=response)):
            checked=await main.app_version(1)
        self.assertTrue(checked['checked']);self.assertTrue(checked['has_update']);self.assertEqual(checked['latest_version'],'0.4.1')
        with patch.object(httpx.AsyncClient,'get',new=AsyncMock(side_effect=httpx.ConnectError('offline'))):
            self.assertFalse((await main.app_version(1))['checked'])

    async def test_prompts_and_migration_preserve_custom(self):
        prompts='\n'.join(p['body'] for p in seed.SEED_PROMPTS)
        for phrase in ('bio-struct','Visual Spec Lock','参考图没有的元素一律不添加','Source: results/','pdf.fonttype=42','viridis'):
            self.assertIn(phrase,prompts)
        self.assertIn('3-step Reference Figure Deconstruction',Path(main.__file__).read_text(encoding='utf-8'))
        self.conn.execute("UPDATE prompts SET body=? WHERE scene='chat' AND key='base'",(seed.LEGACY_DEFAULT_PROMPT_BODIES[0],))
        custom=seed.LEGACY_DEFAULT_PROMPT_BODIES[-1]+'\nMy manual customization'
        self.conn.execute("UPDATE prompts SET body=? WHERE scene='auto' AND key='base'",(custom,));self.conn.commit()
        db.init_db()
        self.assertEqual(seed.LEGACY_DEFAULT_PROMPT_BODIES[0],self.conn.execute("SELECT body FROM prompts WHERE scene='chat' AND key='base'").fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT body FROM prompts WHERE scene='auto' AND key='base'").fetchone()[0],custom)

class StructAgentIntegrationTests(unittest.TestCase):
    def test_agent_mcp_configs_include_struct(self):
        from app import agents
        with tempfile.TemporaryDirectory() as tmp, patch.object(config,'DATA_DIR',Path(tmp)):
            data=json.loads(agents._ensure_claude_mcp_config().read_text(encoding='utf-8'))
            self.assertIn('bio-struct',data['mcpServers'])
            agents._ensure_dsh_bio_mcp(Path(tmp))
            self.assertIn('serverName: bio-struct',(Path(tmp)/'cordis.patch.yml').read_text(encoding='utf-8'))
        session=mcp_manager.McpSession({'id':'bio-struct'})
        session.request=AsyncMock(return_value={'content':[]})
        asyncio.run(session.call_tool('pymol_run',{}))
        self.assertEqual(session.request.call_args.kwargs['timeout'],130)
