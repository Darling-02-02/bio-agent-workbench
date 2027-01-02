import json
import os
import subprocess
import unittest
from unittest.mock import patch,AsyncMock
from urllib.parse import urlsplit,parse_qs
import httpx
from app import github_auth as gh,sop_sandbox as sop,db,main,bio_tools_mcp
from enhancement_support import BackendCase

IDENTITY={'login':'scientist','name':'Scientist','email':'s@example.com','avatar_url':'https://avatars.githubusercontent.com/u/1'}

class Guards(unittest.TestCase):
    def test_roots_commands(self):
        for path in ('/','/home','/root','~','/a/../b','/tmp/a;id','relative'):
            with self.assertRaises(ValueError):sop.validate_remote_root(path)
        for command in ('find /','find ~','find .','du -sh .','du -s .','du .','tree','grep -r foo .','grep -R foo .','rg foo','ls -R .','cp -r / 02_work','rm -rf /','cd /','cat ../secret','conda create -n evil','pip install x','samtools view /etc/passwd','bash -c id','echo $(id)','find . -maxdepth 1 -delete'):
            self.assertFalse(sop.validate_sandbox_command(command,'/home/lab/project')[0],command)
        for command in ('samtools sort 00_raw/a.bam -o 02_work/a.bam','bcftools stats 00_raw/x.vcf > 03_deliverables/qc.tsv','find . -maxdepth 1 -type f','du --max-depth=1 03_deliverables','cd /home/lab/project/02_work && echo done'):
            self.assertTrue(sop.validate_sandbox_command(command,'/home/lab/project')[0],command)

    def test_files_and_wrappers(self):
        for name in ('a.fastq.gz','a.bam','a.zip','../escape','a.sam','a.tar.gz'):
            self.assertFalse(sop.is_deliverable_allowed(name,100,1))
        self.assertFalse(sop.is_deliverable_allowed('a.tsv',2*1024*1024,1))
        for ext in ('tsv','csv','json','png','pdb'):self.assertTrue(sop.is_deliverable_allowed('a.'+ext,100,1))
        for mode in ('conda','docker','singularity','uv'):
            p=dict(remote_root='/home/lab/project',isolation_mode=mode,env_spec='locked_env',max_threads=4,max_mem_gb=8)
            result=sop.build_fenced_detached_command(p,'job-abc','samtools --version')
            for value in ('flock -x','ionice -c 3 nice -n 15','hdd_run','OMP_NUM_THREADS=4','job-abc.status.json','nohup','os.replace'):
                self.assertIn(value,result)
            self.assertIn({'conda':'conda run','docker':'--memory=8g --cpus=4','singularity':'singularity exec','uv':'--frozen --no-sync'}[mode],result)

class GithubSopAPI(BackendCase):
    async def test_config_status_cache(self):
        gh._gh_cache=(0,False,'')
        with patch.object(gh.shutil,'which',return_value='gh'),patch.object(gh.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'scientist\n','')) as run:
            self.assertEqual(gh.public_status()['local_gh_login'],'scientist');gh.public_status();self.assertEqual(run.call_count,1)
        payload={'client_id':'client','client_secret':'secret','redirect_uri':gh.DEFAULT_REDIRECT}
        self.assertEqual((await self.client.put('/api/auth/github/config',json=payload)).status_code,403)
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1'}):
            result=await self.client.put('/api/auth/github/config',json=payload)
            self.assertEqual(result.status_code,200,result.text);self.assertNotIn('client_secret',result.json());self.assertTrue(result.json()['client_secret_set'])
            await self.client.put('/api/auth/github/config',json={'client_secret':''})
        self.assertEqual(gh.get_oauth_config()['client_secret'],'secret')
        self.client.cookies.clear();self.assertEqual((await self.client.get('/api/auth/github/status')).status_code,200)

    async def test_oauth_callback_state_and_replay(self):
        gh.save_config({'client_id':'id','client_secret':'secret'})
        start = await self.client.get('/api/auth/github/start')
        self.assertEqual(start.status_code, 307)
        dest = urlsplit(start.headers['location'])
        self.assertEqual((dest.scheme, dest.netloc, dest.path), ('https', 'github.com', '/login/oauth/authorize'))
        state = parse_qs(dest.query)['state'][0]
        self.assertEqual((await self.client.get('/api/auth/github/callback',params={'state':'bad','code':'x'})).status_code,400)
        original_get=httpx.AsyncClient.get
        async def provider_get(client,url,*a,**kw):
            if str(url).startswith('https://api.github.com'):
                data=[{'email':IDENTITY['email'],'verified':True,'primary':True}] if str(url).endswith('/emails') else IDENTITY
                return httpx.Response(200,json=data,request=httpx.Request('GET',url))
            return await original_get(client,url,*a,**kw)
        token=httpx.Response(200,json={'access_token':'ephemeral'},request=httpx.Request('POST','https://github.com/login/oauth/access_token'))
        with patch.object(httpx.AsyncClient,'post',new=AsyncMock(return_value=token)),patch.object(httpx.AsyncClient,'get',new=provider_get):
            result=await self.client.get('/api/auth/github/callback',params={'state':state,'code':'code'})
        self.assertEqual(result.status_code,307,result.text)
        self.assertEqual(result.headers['location'], '/?github_login=ok')
        user=(await self.client.get('/api/auth/me')).json()['user'];self.assertTrue(user['is_admin']);self.assertEqual(user['github_login'],'scientist')
        self.assertEqual((await self.client.get('/api/auth/github/callback',params={'state':state,'code':'code'})).status_code,400)
        self.assertIsNone(self.conn.execute("SELECT id FROM users WHERE email='demo@local'").fetchone())
        with patch.object(gh.time,'monotonic',return_value=10):old=gh.new_state()
        with patch.object(gh.time,'monotonic',return_value=611):self.assertFalse(gh.consume_state(old,old))
        for _ in range(205):gh.new_state()
        self.assertEqual(len(gh._states),200)

    async def test_cli_and_bootstrap_once(self):
        self.assertEqual((await self.client.post('/api/auth/github/local-cli')).status_code,403)
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1'}),patch.object(gh.shutil,'which',return_value='gh'),patch.object(gh.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(IDENTITY),'')) as run:
            result=await self.client.post('/api/auth/github/local-cli')
        self.assertEqual(result.status_code,200,result.text);self.assertTrue(result.json()['user']['is_admin']);self.assertEqual(run.call_args.kwargs['timeout'],8)
        second=gh.upsert_github_user(self.conn,'second','Second','second@example.com','',True);self.assertFalse(second['is_admin'])
        again=gh.upsert_github_user(self.conn,'SCIENTIST','Renamed',None,'avatar',False)
        self.assertEqual(again['id'],result.json()['user']['id']);self.assertEqual(again['name'],'Renamed')

    async def test_pat_no_token_persistence(self):
        original_get=httpx.AsyncClient.get
        async def provider_get(client,url,*a,**kw):
            if str(url).startswith('https://api.github.com'):
                data=[{'email':IDENTITY['email'],'verified':True}] if str(url).endswith('/emails') else IDENTITY
                return httpx.Response(200,json=data,request=httpx.Request('GET',url))
            return await original_get(client,url,*a,**kw)
        with patch.object(httpx.AsyncClient,'get',new=provider_get):result=await self.client.post('/api/auth/github/token',json={'token':'never-store-this-token'})
        self.assertEqual(result.status_code,200,result.text);self.assertNotIn('never-store',result.text);self.assertEqual(result.json()['user']['auth_provider'],'github')
        self.assertNotIn('never-store',str([dict(r) for r in self.conn.execute('SELECT * FROM users')]))

    async def project(self):
        with patch.object(main.ssh_manager,'require_host',return_value={'id':'lab'}):
            result=await self.client.post('/api/sop/projects',json={'name':'RNA','ssh_host_id':'lab','remote_root':'/home/lab/project','local_work_dir':str(self.ws),'sop_template':'bulk_rnaseq','isolation_mode':'conda','env_spec':'rna_locked'})
        self.assertEqual(result.status_code,200,result.text);return result.json()['project']

    async def test_crud_and_ownership(self):
        p=await self.project();url='/api/sop/projects/'+p['id']
        self.assertEqual(len((await self.client.get('/api/sop/projects')).json()['projects']),1)
        self.assertEqual(len((await self.client.get('/api/sop/blueprints')).json()['blueprints']),5)
        self.assertEqual((await self.client.post(url+'/init')).status_code,403)
        await self.client.post('/api/auth/register',json={'email':'other@example.com','name':'Other','password':'password123'})
        self.assertEqual((await self.client.delete(url)).status_code,404)
        await self.client.post("/api/auth/login", json={"email":"isolated@example.test","password":"test-password-123"});self.assertEqual((await self.client.delete(url)).status_code,200)

    async def test_remote_lifecycle(self):
        p=await self.project();url='/api/sop/projects/'+p['id'];path=self.file('input.fa','>a\nACGT');calls=[]
        async def remote(conn,hid,command,*args,**kwargs):
            calls.append(command)
            if 'head -c 1000000' in command:out=json.dumps({'status':'done','exit_code':0,'deliverables':[{'name':'counts_matrix.tsv','size':12}]})
            elif 'tail -n 40' in command:out='completed\n'
            elif 'ls -lan' in command:out='-rw-r--r-- 1 1000 1000 12 2026-12-29 12:00 counts_matrix.tsv\n-rw-r--r-- 1 1000 1000 500 2026-12-29 12:00 raw.bam\nlrwxrwxrwx 1 1000 1000 12 2026-12-29 12:00 link.tsv -> /etc/passwd\n'
            else:out=''
            return {'exit_code':0,'stdout':out,'stderr':'','timed_out':False}
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1'}),patch.object(main.ssh_manager,'exec_on_host',new=remote),patch.object(main.ssh_manager,'upload_to_host',new=AsyncMock(return_value={'ok':True})) as up,patch.object(main.ssh_manager,'download_from_host',new=AsyncMock(return_value={'ok':True})) as down:
            self.assertEqual((await self.client.post(url+'/init')).status_code,200);self.assertIn('sop_manifest.json',calls[-1])
            self.assertEqual((await self.client.post(url+'/sync-up',json={'file_path':str(path)})).status_code,200)
            self.assertEqual(up.call_args.args[-1],'/home/lab/project/00_raw')
            self.assertEqual((await self.client.post(url+'/submit',json={'command':'find /'})).status_code,400)
            submitted=await self.client.post(url+'/submit',json={'command':'samtools --version'})
            self.assertEqual(submitted.status_code,200,submitted.text);job=submitted.json()['job']
            self.assertEqual((await self.client.delete(url)).status_code,409)
            self.assertEqual(len((await self.client.get(url+'/jobs')).json()['jobs']),1)
            polled=await self.client.post('/api/sop/jobs/'+job['id']+'/poll')
            self.assertEqual(polled.status_code,200,polled.text);self.assertEqual(polled.json()['job']['status'],'done')
            self.assertIn('tail -n 40',calls[-1]);self.assertNotIn('find ',calls[-1])
            pulled=await self.client.post(url+'/pull-deliverables')
            self.assertEqual(pulled.status_code,200,pulled.text);self.assertEqual([f['name'] for f in pulled.json()['files']],['counts_matrix.tsv']);self.assertEqual(down.await_count,1)
            self.assertEqual((await self.client.delete(url)).status_code,200)

    async def test_mcp_scope_fail_closed(self):
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'0'}):
            with self.assertRaises(ValueError):await bio_tools_mcp.sop_project_list({})
        for name in ('sop_project_list','sop_sync_to_remote','sop_pull_deliverables'):self.assertIn(name,bio_tools_mcp.HANDLERS)


class ExtraBoundaries(BackendCase):
    async def test_mcp_authenticated_actor_and_workspace_ownership(self):
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1'}):
            response=await self.client.post('/api/mcp/call',json={'server':'bio-tools','tool':'sop_project_list','arguments':{'user_id':999}})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(json.loads(response.json()['text'])['projects'],[])
        other=db.create_user(self.conn,'outside@example.com','Outside','password123')
        with self.assertRaises(ValueError):sop.local_path(self.ws,self.conn,other['id'])
        with self.assertRaises(ValueError):sop.local_path(self.root/'secrets',self.conn,self.uid)
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1','YCFS_SOP_USER_ID':str(self.uid)}):
            self.assertEqual((await bio_tools_mcp.sop_project_list({'user_id':other['id']}))['projects'],[])

    async def test_remote_browser_cannot_use_gh_or_save_config(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app,client=('203.0.113.9',9000)),base_url='http://127.0.0.1') as remote:
            with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'1'}),patch.object(gh,'local_gh_user') as local:
                self.assertEqual((await remote.post('/api/auth/github/local-cli')).status_code,403)
                self.assertEqual((await remote.put('/api/auth/github/config',json={'client_id':'evil'})).status_code,403)
                local.assert_not_called()

    async def test_upsert_email_link_and_no_demo_link(self):
        personal=db.create_user(self.conn,'personal@example.com','Personal','password123')
        row=gh.upsert_github_user(self.conn,'personal','New Name','personal@example.com','avatar')
        self.assertEqual(row['id'],personal['id']);self.assertEqual(row['name'],'New Name')
        with self.assertRaises(ValueError):gh.upsert_github_user(self.conn,'demo','Demo','demo@local','',True)
        self.assertIsNone(self.conn.execute("SELECT id FROM users WHERE email='demo@local'").fetchone())
