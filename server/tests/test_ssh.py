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

    @patch.object(ssh_manager, "ssh_path", return_value="ssh")
    def test_build_command_for_config_alias(self, _ssh_path):
        host = {"source": "config", "alias": "lab", "host": "192.168.1.10", "port": 2222, "username": "alice", "identity_file": ""}
        cmd = ssh_manager.build_command(host, "uname -a")
        self.assertEqual(cmd[-2:], ["lab", "uname -a"])
        self.assertNotIn("-p", cmd)

    @patch.object(ssh_manager, "ssh_path", return_value="ssh")
    def test_build_command_for_manual_host(self, _ssh_path):
        host = {"source": "manual", "alias": "", "host": "10.0.0.5", "port": 2200, "username": "bob", "identity_file": "~/.ssh/id_test"}
        cmd = ssh_manager.build_command(host, "whoami")
        self.assertEqual(cmd[-1], "whoami")
        self.assertEqual(cmd[-2], "bob@10.0.0.5")
        self.assertIn("-p", cmd)
        self.assertIn("2200", cmd)
        self.assertIn("-i", cmd)

    def test_missing_ssh_client_has_actionable_error(self):
        with patch.object(ssh_manager, "ssh_path", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "OpenSSH"):
                ssh_manager.build_command({"source": "manual", "host": "example.invalid"}, "pwd")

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

    @patch.object(ssh_manager, "ssh_path", return_value="ssh")
    def test_password_and_key_text_encrypted_and_never_leaked(self, _ssh_path):
        from app import config
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(db.SCHEMA)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(config, "DATA_DIR", root), patch.object(ssh_manager, "SSH_CONFIG", root / "config"):
                row = ssh_manager.add_host(conn, {
                    "name": "gpu-box",
                    "host": "10.0.0.9",
                    "port": 2222,
                    "username": "bio",
                    "auth_type": "password",
                    "password": "super-secret-password",
                    "proxy_jump": "jump@bastion:2200",
                })
                self.assertEqual(row["auth_type"], "password")
                self.assertTrue(row["has_password"])
                self.assertEqual(row["proxy_jump"], "jump@bastion:2200")
                self.assertNotIn("_password", row)
                self.assertNotIn("password", row)
                raw_db = conn.execute("SELECT password_enc FROM ssh_hosts WHERE id=?", (row["id"],)).fetchone()["password_enc"]
                self.assertTrue(raw_db.startswith("enc:"))
                self.assertNotIn("super-secret-password", raw_db)

                # Update metadata without passing password preserves encrypted password
                updated = ssh_manager.update_host(conn, row["id"], {"note": "A100"})
                self.assertTrue(updated["has_password"])
                internal = ssh_manager.find_host(conn, row["id"], include_secrets=True)
                self.assertEqual(internal["_password"], "super-secret-password")

                # ProxyJump is included in OpenSSH build_command and build_scp_command
                cmd = ssh_manager.build_command({**updated, "auth_type": "agent"}, "uname -a")
                self.assertIn("-J", cmd)
                self.assertIn("jump@bastion:2200", cmd)
        conn.close()

    def test_parse_ssh_command_extracts_fields(self):
        parsed = ssh_manager.parse_ssh_command("ssh -p 2222 -i ~/.ssh/lab.pem -J ops@jump.edu bio@192.168.1.50")
        self.assertEqual(parsed["host"], "192.168.1.50")
        self.assertEqual(parsed["port"], 2222)
        self.assertEqual(parsed["username"], "bio")
        self.assertEqual(parsed["identity_file"], "~/.ssh/lab.pem")
        self.assertEqual(parsed["proxy_jump"], "ops@jump.edu")
        self.assertEqual(parsed["auth_type"], "key_file")

    async def test_password_host_routes_through_paramiko(self):
        host = {
            "id": "ssh-pw1",
            "name": "pw-box",
            "host": "10.0.0.2",
            "port": 22,
            "username": "alice",
            "source": "manual",
            "auth_type": "password",
            "has_password": True,
            "_password": "pw",
        }
        with patch.object(ssh_manager, "find_host", return_value=host), patch.object(
            ssh_manager, "_paramiko_exec_sync", return_value={"exit_code": 0, "stdout": "YCFS_OK\nalice\npw-box\n", "stderr": "", "timed_out": False}
        ) as mock_exec:
            res = await ssh_manager.test_host(None, "ssh-pw1")
            self.assertTrue(res["ok"])
            self.assertEqual(res["auth_type"], "password")
            mock_exec.assert_called_once()

    def test_isolated_env_scripts_are_workspace_scoped_and_io_oom_guarded(self):
        uv_cmd, uv_path = ssh_manager.build_isolated_env_script(
            engine="uv",
            work_dir="/home/me/project/wb",
            env_name="bio-uv",
            packages=["biopython", "pandas"],
            mirror_pypi="https://pypi.tuna.tsinghua.edu.cn/simple",
            mirror_conda_base="https://mirrors.tuna.tsinghua.edu.cn/anaconda",
        )
        self.assertEqual(uv_path, "/home/me/project/wb/.envs/bio-uv")
        self.assertIn("hdd_run", uv_cmd)
        self.assertIn("ionice -c 3", uv_cmd)
        self.assertIn("OMP_NUM_THREADS=2", uv_cmd)
        self.assertIn("UV_CONCURRENT_DOWNLOADS=2", uv_cmd)
        self.assertIn("pypi.tuna.tsinghua.edu.cn", uv_cmd)

        conda_cmd, conda_path = ssh_manager.build_isolated_env_script(
            engine="conda",
            work_dir="/home/me/project/wb",
            env_name="scrna",
            packages=["python=3.11", "scanpy"],
            mirror_pypi="https://pypi.tuna.tsinghua.edu.cn/simple",
            mirror_conda_base="https://mirrors.tuna.tsinghua.edu.cn/anaconda",
        )
        self.assertEqual(conda_path, "/home/me/project/wb/.envs/scrna")
        self.assertIn("--prefix", conda_cmd)
        self.assertIn("CONDA_PKGS_DIRS", conda_cmd)
        self.assertIn("bioconda", conda_cmd)

        docker_cmd, docker_path = ssh_manager.build_isolated_env_script(
            engine="docker",
            work_dir="/home/me/project/wb",
            env_name="dk-bio",
            packages=[],
            mirror_pypi="https://pypi.tuna.tsinghua.edu.cn/simple",
            mirror_conda_base="https://mirrors.tuna.tsinghua.edu.cn/anaconda",
            docker_image="python:3.11-slim",
            mem_limit_gb=4,
            cpu_limit=2,
        )
        self.assertTrue(docker_path.endswith("/.envs/dk-bio/run_docker.sh"))
        self.assertIn("--memory=4g", docker_cmd)
        self.assertIn("--cpus=2", docker_cmd)
        self.assertIn("--pids-limit=256", docker_cmd)

        # Rejects root dir and unsafe package names
        with self.assertRaises(ValueError):
            ssh_manager.build_isolated_env_script("uv", "/", "bad", ["pandas"], "https://pypi.tuna.tsinghua.edu.cn/simple", "https://mirrors.tuna.tsinghua.edu.cn/anaconda")
        with self.assertRaises(ValueError):
            ssh_manager.build_isolated_env_script("uv", "/home/me/wb", "bad", ["pandas;rm -rf /"], "https://pypi.tuna.tsinghua.edu.cn/simple", "https://mirrors.tuna.tsinghua.edu.cn/anaconda")


if __name__ == "__main__":
    unittest.main()
