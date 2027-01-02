import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
from app import config, db, main


class BackendCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        self.root = Path(scope.enter_context(tempfile.TemporaryDirectory())).resolve()
        for key, value in {'DATA_DIR': self.root, 'DB_PATH': self.root / 'test.db',
                           'WORKSPACES_DIR': self.root / 'workspaces', 'ENVS_DIR': self.root / 'envs',
                           'UPLOADS_DIR': self.root / 'uploads'}.items():
            scope.enter_context(patch.object(config, key, value))
        db.init_db()
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=('127.0.0.1', 9000)), base_url='http://127.0.0.1')
        self.addAsyncCleanup(self.client.aclose)
        await self.client.post("/api/auth/register", json={"email":"isolated@example.test","name":"Isolated test user","password":"test-password-123"})
        # Resolve the registered test user from the issued session cookie.
        from app import auth
        self.uid = auth.user_from_token(self.conn, self.client.cookies.get(auth.COOKIE_NAME))['id']
        self.sid = (await self.client.post('/api/sessions', json={})).json()['session']['id']
        self.ws = main._workspace(self.sid, conn=self.conn)

    def file(self, name, content):
        path = self.ws / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path
