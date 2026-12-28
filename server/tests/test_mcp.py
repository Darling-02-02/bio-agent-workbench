import unittest
import tempfile
import json
import zipfile
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, AsyncMock

from app import mcp_manager, bio_tools_mcp as bio, bio_mcp, config


class BuiltinMcpServer(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await mcp_manager.shutdown()

    async def test_lists_bioinformatics_tools(self):
        tools = await mcp_manager.list_tools("bio")
        names = {t["name"] for t in tools}
        self.assertGreaterEqual(len(names), 19)
        for expected in ("pubmed_search", "geo_search", "ensembl_lookup", "uniprot_search", "pdb_entry", "alphafold_prediction", "kegg_find", "gprofiler_enrichment"):
            self.assertIn(expected, names)
        tool = next(t for t in tools if t["name"] == "pubmed_search")
        self.assertEqual(tool["inputSchema"]["type"], "object")
        self.assertIn("query", tool["inputSchema"]["properties"])

    async def test_rejects_unknown_tool(self):
        result = await mcp_manager.call_tool("bio", "not-a-real-tool", {})
        self.assertTrue(result["is_error"])
        self.assertIn("Unknown tool", result["text"])

    async def test_bio_tools_stdio_and_offline_call(self):
        tools=await mcp_manager.list_tools('bio-tools')
        self.assertEqual({t['name'] for t in tools},set(bio.HANDLERS))
        result=await mcp_manager.call_tool('bio-tools','fasta_stats',{'fasta_text':'>a\nACGT\n'})
        self.assertTrue(result['ok']); self.assertEqual(json.loads(result['text'])['gc_percent'],50)
        result=await mcp_manager.call_tool('bio-tools','missing',{})
        self.assertTrue(result['is_error'])

    async def test_database_sequence_and_pathway_parsing(self):
        with patch.object(bio_mcp,'_get_json',new=AsyncMock(return_value={'id':'ENSG1','seq':'ACGT'})):
            result=await bio_mcp.tool_ensembl_sequence({'ensembl_id':'ENSG1','format':'fasta'})
            self.assertEqual(result['fasta_text'],'>ENSG1\nACGT\n')
        fixture='ENTRY       hsa00010\nNAME        Glycolysis\nDESCRIPTION Glucose metabolism\nCLASS       Metabolism\nGENE        1 geneA\n            2 geneB\n///\n'
        with patch.object(bio_mcp,'_get_text',new=AsyncMock(return_value=fixture)):
            result=await bio_mcp.tool_kegg_get_pathway({'pathway_id':'hsa00010'})
        self.assertEqual(result['genes_count'],2); self.assertEqual(result['name'],'Glycolysis')


class OfflineBio(unittest.TestCase):
    def test_tbtools_real_jar_class_resolution_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar=Path(tmp)/'TBtools.jar'
            with zipfile.ZipFile(jar,'w') as archive: archive.writestr('toolkit/FastaStat.class',b'fixture')
            status={'tbtools_found':True,'java_available':True,'tbtools_jar':str(jar),'java_path':'java'}
            with patch.object(bio,'tbtools_status',return_value=status), patch.object(bio.subprocess,'run') as run:
                run.return_value.returncode=0; run.return_value.stdout='stats'; run.return_value.stderr=''
                result=bio.tbtools_run({'module':'FastaStat','args':['-in','input.fa']})
                self.assertTrue(result['ok']); self.assertIn('toolkit.FastaStat',run.call_args.args[0])
                self.assertEqual(run.call_args.args[0][-2:],['-in','input.fa'])
                with self.assertRaises(ValueError): bio.tbtools_run({'module':'Custom','class_name':'bad;id'})
            with patch.object(bio,'tbtools_status',return_value={'tbtools_found':False,'java_available':False}):
                result=bio.tbtools_run({}); self.assertIn('fasta_stats',result['suggested_tools'])

    def test_all_stdio_entrypoints(self):
        root=Path(bio.__file__).resolve().parent.parent
        for args in (['-m','app.bio_tools_mcp'],['app/bio_tools_mcp.py'],['run_server.py','--mcp-tools']):
            with self.subTest(args=args):
                result=subprocess.run([sys.executable,*args],cwd=root,input='{"jsonrpc":"2.0","id":1,"method":"initialize"}\n',capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(result.stdout)['result']['serverInfo']['name'],'bio-tools')

    def test_exact_assembly_statistics(self):
        result=bio.fasta_stats({'fasta_text':'>long\nACGTACGTNN\n>mid\nGGCCAA\n>short\nAT\n'})
        for key,value in {'sequence_count':3,'total_bases':18,'min_length':2,'max_length':10,'mean_length':6,'median_length':6,'N50':10,'N90':2,'L50':1,'L90':3,'n_count':2,'gc_percent':50}.items():
            self.assertEqual(result[key],value,key)
        self.assertEqual(result['top_longest'][0]['id'],'long')
        self.assertIsNone(bio.fasta_stats({'fasta_text':'>protein\nMKWVTF\n'})['gc_percent'])
        self.assertEqual(bio.fasta_stats({'fasta_text':''})['N50'],0)

    def test_transform_biological_outputs(self):
        source='>a\nATGAAATAG\n>b\nACGTRYN\n'
        self.assertEqual(bio.fasta_transform({'fasta_text':source,'operation':'extract_ids','ids':['b']})['fasta_text'],'>b\nACGTRYN\n')
        self.assertEqual(bio.fasta_transform({'fasta_text':'>a\nACGTRYN','operation':'reverse_complement'})['fasta_text'],'>a\nNRYACGT\n')
        translated=bio.fasta_transform({'fasta_text':'>a\nATGAAATAG','operation':'translate_dna'})
        self.assertEqual(translated['fasta_text'],'>a\nMK*\n')
        self.assertEqual(bio.fasta_transform({'fasta_text':source,'operation':'filter_length','min_len':8})['summary']['sequence_count'],1)
        orfs=bio.fasta_transform({'fasta_text':'>a\nCCCATGAAATAGCCC','operation':'find_orfs','min_len':9})
        self.assertIn('orf:4-12:+\nATGAAATAG',orfs['fasta_text'])

    def test_gff_and_gtf(self):
        text='chr1\tx\tgene\t1\t100\t.\t+\t.\tID=g1;Name=first\nchr1\tx\tmRNA\t1\t100\t.\t+\t.\tID=t1;Parent=g1\nchr1\tx\texon\t1\t20\t.\t+\t.\tParent=t1\nchr2\tx\tgene\t3\t8\t.\t-\t.\tgene_id "g2"; gene_name "second";\n'
        result=bio.gff3_summary({'gff_text':text,'gene_ids':['g2']})
        self.assertEqual(result['feature_counts'],{'gene':2,'mRNA':1,'exon':1})
        self.assertEqual(result['chromosome_gene_counts'],{'chr1':1,'chr2':1})
        self.assertEqual(result['genes'][0]['attributes']['gene_name'],'second')
        self.assertEqual(result['genes'][0]['start'],3)

    def test_motif_overlaps_iupac_and_reverse_coordinates(self):
        result=bio.motif_scan({'fasta_text':'>a\nAAAGCTT','pattern':'AGY'})
        self.assertIn({'seq_id':'a','start':3,'end':5,'strand':'+','matched_seq':'AGC'},result['matches'])
        self.assertIn({'seq_id':'a','start':4,'end':6,'strand':'-','matched_seq':'AGC'},result['matches'])
        self.assertEqual(bio.motif_scan({'fasta_text':'>a\nAAAA','pattern':'AA','both_strands':False})['count'],3)
        self.assertEqual(bio.motif_scan({'fasta_text':'>a\nACGT','pattern':'A.G','both_strands':False})['count'],1)

    def test_gene_sets_and_deg(self):
        result=bio.gene_set_venn({'sets':{'a':['g1','g2','g2'],'b':'G2,g3'},'case_insensitive':True})
        self.assertEqual(result['counts'],{'a':2,'b':2}); self.assertEqual(result['intersection'],['G2']); self.assertEqual(result['unique']['a'],['G1'])
        text='gene,log2FoldChange,padj\nup,2,0.01\ndown,-3,0.02\nsmall,0.5,0.001\nmissing,NA,NA\n'
        result=bio.deg_filter_summary({'table_text':text})
        self.assertEqual([result[k] for k in ('total','up','down','ns','invalid')],[4,1,1,2,1])
        self.assertEqual(result['top_downregulated'][0]['gene'],'down')

    def test_config_crud_status_and_allowed_paths(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config,'DATA_DIR',Path(tmp)), patch.dict('os.environ',{'YCFS_MCP_CONFIG':str(Path(tmp)/'mcp.json'),'YCFS_TBTOOLS_JAR':''}):
            mcp_manager.add_external_server({'id':'demo','command':'python','args':['-m','demo']})
            self.assertEqual(mcp_manager._external_servers()[0]['id'],'demo')
            mcp_manager.delete_external_server('demo'); self.assertEqual(mcp_manager._external_servers(),[])
            with self.assertRaises(ValueError): mcp_manager.delete_external_server('bio-tools')
            jar=Path(tmp)/'TBtools.jar'; jar.touch()
            mcp_manager.save_bio_tools_config({'tbtools_jar':str(jar),'java_path':'java'})
            with patch.object(bio.subprocess,'run') as run:
                run.return_value.returncode=0; run.return_value.stderr='java 21'; run.return_value.stdout=''
                status=bio.tbtools_status()
            self.assertTrue(status['tbtools_found']); self.assertTrue(status['java_available'])
            with patch.object(config,'WORKSPACES_DIR',Path(tmp)):
                path=Path(tmp)/'a.fa'; path.write_text('>a\nGC')
                self.assertEqual(bio.fasta_stats({'file_path':str(path)})['gc_percent'],100)
                with self.assertRaises(ValueError): bio.fasta_stats({'file_path':str(Path(tmp).parent/'escape.fa')})
            configs=mcp_manager.client_configs()
            self.assertIn('bio-tools',configs['codex']); self.assertIn('bio-tools',configs['dsh'])


if __name__ == "__main__":
    unittest.main()
