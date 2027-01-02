"""Verify the shipped archive from a clean directory without importing the checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent


def verify():
    archive = ROOT / "release/OnlyForYouBio.zip"
    expected = archive.with_suffix(".zip.sha256").read_text("ascii").split()[0]
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("SHA-256 mismatch")
    with tempfile.TemporaryDirectory(prefix="bio-app-") as tmp:
        # Windows TEMP may use an 8.3 alias. Compare canonical paths on both sides.
        root = Path(tmp).resolve()
        with ZipFile(archive) as z:
            for name in z.namelist():
                path = Path(name)
                if (not (root / path).resolve().is_relative_to(root)
                        or name.startswith("server/data/") or path.suffix in (".pem", ".key", ".db", ".pyc")
                        or any(p in {"tests", "test", "__pycache__", ".git", "node_modules"}
                               or p.startswith((".env", "test_", ".pytest")) for p in path.parts)):
                    raise ValueError(f"Unexpected file: {name}")
            z.extractall(tmp)
        env = dict(os.environ, YCFS_DATA_DIR=str(root / "state"),
                   YCFS_AGENT_BOOTSTRAP_DSH="0", YCFS_ENABLE_LOCAL_EXECUTION="0",
                   YCFS_MCP_CONFIG=str(root / "state/mcp.json"))
        env.pop("YCFS_ADMIN_EMAIL", None)
        env.pop("PYTHONPATH", None)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        url = "http://127.0.0.1:" + port

        def get(path):
            with urlopen(url + path, timeout=5) as response:
                return response.read()

        process = subprocess.Popen([sys.executable, "server/run_server.py", "--port", port], cwd=root, env=env)
        try:
            for _ in range(180):
                if process.poll() is not None:
                    raise RuntimeError("Packaged service exited at startup")
                try:
                    if json.loads(get("/api/health"))["ok"]:
                        break
                except OSError:
                    time.sleep(.25)
            else:
                raise TimeoutError("Packaged service did not become ready")
            paths = json.loads(get("/openapi.json"))["paths"]
            routes = {(m.upper(), p) for p, methods in paths.items() for m in methods}
            catalog = (root / "server/API.md").read_text(encoding="utf8")
            listed = set(re.findall(r"\| ([A-Z]+) \| \x60([^\x60]+)\x60 \|", catalog))
            if not routes or listed != routes:
                raise ValueError(f"Catalog mismatch: {listed ^ routes}")
            assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', get("/").decode())
            if not assets or any(get(path) != (root / "web/dist" / path[1:]).read_bytes() for path in assets):
                raise ValueError("Missing or invalid frontend assets")
            print(f"Verified {len(routes)} routes and {len(assets)} assets", flush=True)
            if "--browser" in sys.argv:
                subprocess.run([sys.executable, str(ROOT / "web/tests/test_account_chat.py"), "-v"],
                               cwd=root, env=dict(env, BIO_UI_TEST_URL=url + "/"), check=True, timeout=180)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    verify()
