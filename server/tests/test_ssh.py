import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

from app import db, ssh_manager, config


CONFIG = """
Host lab
  HostName 192.168.1.10
  User alice
  Port 2222
  IdentityFile ~/.ssh/lab_key

Host gpu-* *.internal
  User ignored

Host github
  HostName github.com
  User git
"""


class SshHosts(unittest.TestCase):
    def test_additive_migration_keeps_existing_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.multiple(config,DATA_DIR=root,DB_PATH=root/'old.db',WORKSPACES_DIR=root/'workspaces',ENVS_DIR=root/'envs',UPLOADS_DIR=root/'uploads'):
                conn=db.connect()
                conn.execute("CREATE TABLE ssh_hosts(id TEXT PRIMARY KEY,name TEXT NOT NULL,host TEXT NOT NULL,port INTEGER DEFAULT 22,username TEXT DEFAULT '',identity_file TEXT DEFAULT '',created_at TEXT NOT NULL)")
                conn.execute("INSERT INTO ssh_hosts VALUES('old','Old','lab',22,'me','','today')"); conn.commit(); conn.close()
                db.init_db(); db.init_db()
                conn=db.connect()
                try:
                    host=ssh_manager.find_host(conn,'old')
                    self.assertEqual([host[k] for k in ('name','work_dir','conda_env','note')],['Old','','',''])
                finally: conn.close()
    def test_edit_metadata_and_reject_flags(self):
        conn = sqlite3.connect(':memory:'); conn.row_factory=sqlite3.Row
        self.addCleanup(conn.close); conn.executescript(db.SCHEMA)
        host=ssh_manager.add_host(conn,{'host':'lab.example','work_dir':'~/bio work','conda_env':'rnaseq','note':'GPU'})
        self.assertEqual(host['work_dir'],'~/bio work')
        edited=ssh_manager.update_host(conn,host['id'],{'note':'GPU 4090','port':2200})
        self.assertEqual((edited['conda_env'],edited['note'],edited['port']),('rnaseq','GPU 4090',2200))
        with patch.object(ssh_manager,'ssh_path',return_value='ssh'):
            cmd=ssh_manager.build_command(edited,'python3 -')
        self.assertEqual(cmd[-1], 'cd "$HOME"/\'bio work\' && conda run --no-capture-output -n rnaseq python3 -')
        for field in ('host','username','identity_file','work_dir','conda_env'):
            for value in ('-flag','x;touch bad','$(id)','a\nb'):
                with self.subTest(field=field,value=value), self.assertRaises(ValueError):
                    ssh_manager.update_host(conn,host['id'],{field:value})
        with self.assertRaises(KeyError): ssh_manager.update_host(conn,'missing',{})
        with patch.object(ssh_manager,'find_host',return_value={'source':'config'}), self.assertRaises(ValueError):
            ssh_manager.update_host(conn,'config',{})

    def test_proxyjump_and_match(self):
        hosts=ssh_manager.parse_ssh_config('Host lab\n ProxyJump gateway\nMatch all\n User other\nHost !bad a?b *\n')
        self.assertEqual(len(hosts),1)
        self.assertEqual(hosts[0]['proxyjump'],'gateway')
        self.assertEqual(hosts[0]['user'],'')

    def test_scp_builds_safe_arguments(self):
        host={'host':'lab','username':'me','port':2200,'identity_file':'~/key','source':'manual'}
        with patch('app.ssh_manager.shutil.which',return_value='scp'):
            cmd=ssh_manager.build_scp_command(host,'input.fa','~/bio data')
            self.assertIn('-P',cmd); self.assertIn('2200',cmd); self.assertIn('-i',cmd)
            self.assertEqual(cmd[-1],'me@lab:~/bio data')
            reverse=ssh_manager.build_scp_command(host,'output.fa','~/seq.fa',True)
            self.assertEqual(reverse[-2],'me@lab:~/seq.fa')
            for path in ('-r','~/a;id','a`id`','$(whoami)'):
                with self.assertRaises(ValueError): ssh_manager.build_scp_command(host,'in',path)


class RemoteProbe(unittest.IsolatedAsyncioTestCase):
    async def test_tagged_probe_parser(self):
        fixture='__YCFS_hostname__\nlab\n__YCFS_os__\nLinux x86_64\n__YCFS_cpu__\n32\n__YCFS_memory__\n256G\n__YCFS_disk__\n1T\n__YCFS_gpu__\nRTX 4090, 24G\n__YCFS_conda_envs__\n# environments\nbase * /opt/conda\nrna /opt/conda/envs/rna\n__YCFS_tbtools_jars__\n/home/me/tools/TBtools.jar\n__YCFS_tools__\npython3\t/usr/bin/python3\nsamtools\t\n'
        with patch.object(ssh_manager,'find_host',return_value={'host':'lab'}), patch.object(ssh_manager,'ssh_path',return_value='ssh'), patch.object(ssh_manager,'_run',new=AsyncMock(return_value={'stdout':fixture,'stderr':'','exit_code':0,'timed_out':False})):
            result=await ssh_manager.probe_host(None,'fixture')
        self.assertTrue(result['ok']); self.assertEqual(result['system']['cpu'],'32')
        self.assertEqual(result['conda_envs'],['base','rna'])
        self.assertEqual(result['tools'][0],{'name':'python3','available':True,'path':'/usr/bin/python3'})
        self.assertFalse(result['tools'][1]['available'])

    async def test_remote_file_nul_parser(self):
        fixture='\0'.join(['some file.fa','f','100','1700000000.5','-rw-r--r--',''])
        with patch.object(ssh_manager,'find_host',return_value={'host':'lab'}), patch.object(ssh_manager,'ssh_path',return_value='ssh'), patch.object(ssh_manager,'_run',new=AsyncMock(return_value={'stdout':fixture,'stderr':'','exit_code':0,'timed_out':False})):
            result=await ssh_manager.list_remote_files(None,'fixture','~/data')
            self.assertEqual(result['entries'][0]['size'],100)
            self.assertEqual(result['entries'][0]['name'],'some file.fa')

    async def test_remote_code_stdin(self):
        process=AsyncMock(); process.returncode=0; process.communicate.return_value=(b'4\n',b'')
        host={'host':'lab','work_dir':'~/bio','conda_env':'rna'}
        with patch.object(ssh_manager,'find_host',return_value=host), patch.object(ssh_manager,'ssh_path',return_value='ssh'), patch('app.ssh_manager.asyncio.create_subprocess_exec',new=AsyncMock(return_value=process)) as spawn:
            result=await ssh_manager.run_code(None,'fixture','print(2+2)','python')
        self.assertTrue(result['ok']); self.assertEqual(result['stdout'],'4\n')
        process.communicate.assert_awaited_once_with(b'print(2+2)')
        self.assertIn('conda run',spawn.call_args.args[-1])
    def test_parse_config_ignores_wildcards(self):
        hosts = ssh_manager.parse_ssh_config(CONFIG)
        aliases = [h["alias"] for h in hosts]
        self.assertEqual(aliases, ["lab", "github"])
        lab = hosts[0]
        self.assertEqual(lab["hostname"], "192.168.1.10")
        self.assertEqual(lab["user"], "alice")
        self.assertEqual(lab["port"], 2222)
        self.assertTrue(lab["identity_file"].endswith("lab_key"))

    def test_build_command_for_config_alias(self):
        host = {"source": "config", "alias": "lab", "host": "192.168.1.10", "port": 2222, "username": "alice", "identity_file": ""}
        cmd = ssh_manager.build_command(host, "uname -a")
        self.assertEqual(cmd[-2:], ["lab", "uname -a"])
        self.assertNotIn("-p", cmd)

    def test_build_command_for_manual_host(self):
        host = {"source": "manual", "alias": "", "host": "10.0.0.5", "port": 2200, "username": "bob", "identity_file": "~/.ssh/id_test"}
        cmd = ssh_manager.build_command(host, "whoami")
        self.assertEqual(cmd[-1], "whoami")
        self.assertEqual(cmd[-2], "bob@10.0.0.5")
        self.assertIn("-p", cmd)
        self.assertIn("2200", cmd)
        self.assertIn("-i", cmd)

    def test_validation_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            ssh_manager._validate_host_payload({"host": ""})
        with self.assertRaises(ValueError):
            ssh_manager._validate_host_payload({"host": "-oProxyCommand=evil"})
        with self.assertRaises(ValueError):
            ssh_manager._validate_host_payload({"host": "example.org", "port": 70000})

    def test_add_list_delete_manual_host(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(db.SCHEMA)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            with patch.object(ssh_manager, "SSH_CONFIG", cfg):
                row = ssh_manager.add_host(conn, {"name": "demo", "host": "127.0.0.1", "port": 22, "username": "me"})
                listed = ssh_manager.list_hosts(conn)
                self.assertEqual([h["id"] for h in listed["hosts"]], [row["id"]])
                self.assertTrue(ssh_manager.delete_host(conn, row["id"]))
                self.assertEqual(ssh_manager.list_hosts(conn)["hosts"], [])
        conn.close()


if __name__ == "__main__":
    unittest.main()
