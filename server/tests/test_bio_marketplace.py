"""Marketplace behavior, access control, image safety and portable bundle tests."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import sqlite3
import zipfile

from PIL import Image
import pytest

from app import bio_marketplace as m


ALICE = {"id": 11, "name": "Alice Research", "github_login": "alice-bio", "avatar_url": "https://example.org/a.png"}
BOB = {"id": 22, "name": "Bob", "github_login": "bob-lab"}
ADMIN = {"id": 33, "name": "Admin", "is_admin": True}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(m.config, "DATA_DIR", tmp_path)
    connection = sqlite3.connect(":memory:")
    yield connection
    connection.close()


def payload(**kwargs):
    return dict(title="Volcano plot", code="print('exact script')\n", category="转录组",
                tags=["DESeq2", "volcano"], **kwargs)


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


def publish(conn, user=ALICE, **kwargs):
    return m.publish_item(conn, user, payload(**kwargs))


def test_seed_idempotency_and_filters(conn):
    m.ensure_tables(conn)
    m.ensure_tables(conn)
    m.seed_community_starters(conn)
    first = m.list_items(conn, ALICE["id"])
    m.seed_community_starters(conn)
    assert m.list_items(conn, ALICE["id"]) == first
    assert len(first) == 4
    assert all(i["license"] == "MIT" and i["code"] and i["tutorial"] for i in first)
    assert len(m.list_items(conn, 11, category="临床与生存")) == 1
    assert len(m.list_items(conn, 11, query="PYMOL")) == 1
    assert not m.list_items(conn, 11, mine_only=True)
    assert not m.list_items(conn, 11, starred_only=True)
    m.toggle_star(conn, ALICE, first[0]["id"])
    assert [i["id"] for i in m.list_items(conn, 11, starred_only=True)] == [first[0]["id"]]
    assert len(m.list_items(conn, None)) == 4
    assert not m.list_items(conn, None, mine_only=True)


def test_seed_does_not_add_to_existing_catalog(conn):
    publish(conn)
    m.seed_community_starters(conn)
    assert len(m.list_items(conn, 11)) == 1


def test_attribution_preview_owner_and_admin(conn):
    image = png()
    item = publish(conn, preview_base64="data:image/png;base64," + base64.b64encode(image).decode(),
                   author_name="Impersonator", user_id=22, stars_count=900)
    assert item["user_id"] == 11
    assert item["author_name"] == "Alice Research"
    assert item["author_github"] == "alice-bio"
    assert item["author_avatar"] == ALICE["avatar_url"]
    assert item["stars_count"] == 0 and item["is_owner"] and not item["starred_by_me"]
    assert (m.config.DATA_DIR / item["preview_image"]).read_bytes() == image
    for operation in (lambda: m.update_item(conn, BOB, item["id"], {"title": "stolen"}),
                      lambda: m.delete_item(conn, BOB, item["id"])):
        with pytest.raises(PermissionError):
            operation()
    updated = m.update_item(conn, ALICE, item["id"], {"title": "Revised", "tags": ["one", "one", " two "]})
    assert updated["title"] == "Revised" and updated["tags"] == ["one", "two"]
    assert updated["code"] == item["code"] and updated["author_github"] == "alice-bio"
    assert updated["updated_at"] >= item["updated_at"]
    assert m.update_item(conn, ADMIN, item["id"], {"description": "Reviewed"})["description"] == "Reviewed"
    m.toggle_star(conn, BOB, item["id"])
    m.delete_item(conn, ADMIN, item["id"])
    assert not m.list_items(conn, 11)
    assert conn.execute("SELECT COUNT(*) FROM marketplace_stars").fetchone()[0] == 0
    with pytest.raises(KeyError):
        m.update_item(conn, ALICE, item["id"], {})


def test_sqlite_row_user_safe_lookup(conn):
    conn.row_factory = sqlite3.Row
    user = conn.execute("SELECT 8 AS id, 'Local user' AS name").fetchone()
    item = publish(conn, user)
    assert item["user_id"] == 8 and item["author_github"] == item["author_avatar"] == ""


@pytest.mark.parametrize("change", [
    {"title": " "}, {"title": "x" * 121}, {"code": "\n "}, {"language": "js"},
    {"license": "Proprietary"}, {"visibility": "secret"}, {"tags": "tag"}, {"tags": [2]},
    {"description": None}, {"category": ""}, {"preview_image": "../secrets.png"},
    {"preview_image": "C:/secrets.png"}, {"preview_image": "/bio-templates/../secret.png"},
    {"preview_image": "/bio-templates/%2e%2e/secret.png"},
    {"preview_image": "javascript:alert(1)"}, {"preview_base64": "not-base64"},
    {"preview_base64": base64.b64encode(b"fake image").decode()},
    {"preview_base64": "data:image/svg+xml;base64,PHN2Zz4="},
    {"preview_base64": "data:image/jpeg;base64," + base64.b64encode(png()).decode()},
    {"preview_base64": base64.b64encode(b"x" * (m.MAX_PREVIEW_BYTES + 1)).decode()},
])
def test_invalid_publish_is_atomic(conn, change):
    data = payload()
    data.update(change)
    with pytest.raises(ValueError):
        m.publish_item(conn, ALICE, data)
    assert not m.list_items(conn, 11)
    assert not (m.config.DATA_DIR / "marketplace_previews").exists()


@pytest.mark.parametrize("fmt,ext", [("JPEG", "jpg"), ("WEBP", "webp")])
def test_jpeg_webp_and_preview_update(conn, fmt, ext):
    buffer = io.BytesIO()
    Image.new("RGB", (3, 3)).save(buffer, format=fmt)
    item = publish(conn)
    item = m.update_item(conn, ALICE, item["id"], {"preview_base64": base64.b64encode(buffer.getvalue()).decode()})
    assert item["preview_image"].endswith("." + ext)


def test_visibility_search_and_sort(conn):
    public = publish(conn)
    private = publish(conn, visibility="private")
    other = publish(conn, BOB, visibility="private")
    assert {i["id"] for i in m.list_items(conn, 11)} == {public["id"], private["id"]}
    assert {i["id"] for i in m.list_items(conn, 22)} == {public["id"], other["id"]}
    assert len(m.list_items(conn, None)) == 1
    assert len(m.list_items(conn, 11, mine_only=True)) == 2
    assert len(m.list_items(conn, 11, author="@ALICE-BIO", query="deseq2")) == 2
    for op in (lambda: m.toggle_star(conn, ALICE, other["id"]),
               lambda: m.fork_item(conn, ALICE, other["id"]),
               lambda: m.export_open_source_bundle(conn, private["id"])):
        with pytest.raises(PermissionError):
            op()
    assert m.list_items(conn, 11, sort="newest")[0]["id"] == private["id"]
    m.toggle_star(conn, ALICE, public["id"])
    m.fork_item(conn, BOB, public["id"])
    m.export_open_source_bundle(conn, public["id"])
    for order in ("stars", "forks", "downloads"):
        assert m.list_items(conn, 11, sort=order)[0]["id"] == public["id"]
    with pytest.raises(ValueError):
        m.list_items(conn, 11, sort="stars; DROP TABLE marketplace_items")


def test_star_toggle_recounts_and_fork_attribution(conn):
    original = publish(conn)
    assert m.toggle_star(conn, ALICE, original["id"]) == {"starred": True, "stars_count": 1}
    assert m.toggle_star(conn, BOB, original["id"]) == {"starred": True, "stars_count": 2}
    assert m.toggle_star(conn, ALICE, original["id"]) == {"starred": False, "stars_count": 1}
    assert not m.list_items(conn, 11, starred_only=True)
    assert m.list_items(conn, 22, starred_only=True)[0]["starred_by_me"]
    fork = m.fork_item(conn, BOB, original["id"], "My fork")
    assert fork["id"] != original["id"] and fork["forked_from"] == original["id"]
    assert fork["user_id"] == 22 and fork["author_github"] == "bob-lab"
    assert fork["title"] == "My fork" and fork["code"] == original["code"]
    assert fork["stars_count"] == fork["forks_count"] == fork["downloads_count"] == 0
    assert m.list_items(conn, 11, sort="forks")[0]["forks_count"] == 1
    private = publish(conn, visibility="private")
    assert m.fork_item(conn, ALICE, private["id"])["visibility"] == "private"


@pytest.mark.parametrize("language,ext", m.LANGUAGES.items())
@pytest.mark.parametrize("license_id", sorted(m.LICENSES))
def test_bundle_roundtrip_all_languages_and_licenses(conn, language, ext, license_id):
    item = publish(conn, language=language, license=license_id, preview_base64=base64.b64encode(png()).decode(),
                   source_url="https://github.com/alice-bio/analysis", tutorial="Run on precomputed statistics.")
    filename, raw = m.export_open_source_bundle(conn, item["id"])
    assert filename.endswith(".zip") and "/" not in filename
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert set(archive.namelist()) == {"README.md", "LICENSE", "manifest.json", f"analysis.{ext}", "preview.png"}
        assert archive.read(f"analysis.{ext}").decode() == item["code"]
        readme = archive.read("README.md").decode()
        assert item["title"] in readme and "@alice-bio" in readme and "Usage" in readme
        license_text = archive.read("LICENSE").decode()
        assert ALICE["name"] in license_text and item["created_at"][:4] in license_text
        assert len(license_text) > 1000
        manifest = json.loads(archive.read("manifest.json"))
        assert "user_id" not in manifest and "id" not in manifest
        assert archive.read("preview.png") == png()
    imported = m.import_manifest_json(conn, BOB, manifest)
    assert imported["user_id"] == 22 and imported["author_name"] == "Bob"
    for field in ("title", "code", "tutorial", "language", "license", "tags", "source_url"):
        assert imported[field] == item[field]
    assert (m.config.DATA_DIR / imported["preview_image"]).read_bytes() == png()
    assert next(i for i in m.list_items(conn, 11) if i["id"] == item["id"])["downloads_count"] == 1


def test_batch_import_validation_and_caller_rollback(conn):
    with pytest.raises(ValueError):
        m.import_manifest_json(conn, BOB, [payload(), {"title": "bad"}])
    assert not m.list_items(conn, 22)
    imported = m.import_manifest_json(conn, BOB, [payload(), payload()])
    assert len(imported) == 2 and imported[0]["id"] != imported[1]["id"]
    conn.execute("BEGIN")
    publish(conn)
    conn.rollback()
    assert len(m.list_items(conn, 11)) == 2


def test_missing_item_errors(conn):
    for op in (lambda: m.delete_item(conn, ALICE, "missing"),
               lambda: m.toggle_star(conn, ALICE, "missing"),
               lambda: m.fork_item(conn, ALICE, "missing"),
               lambda: m.export_open_source_bundle(conn, "missing")):
        with pytest.raises(KeyError):
            op()


def test_failed_batch_insert_removes_previews(conn):
    m.ensure_tables(conn)
    conn.execute("""CREATE TRIGGER reject_bad BEFORE INSERT ON marketplace_items
                    WHEN NEW.title = 'bad' BEGIN SELECT RAISE(ABORT, 'rejected'); END""")
    first = payload(preview_base64=base64.b64encode(png()).decode())
    second = payload()
    second["title"] = "bad"
    with pytest.raises(sqlite3.IntegrityError):
        m.import_manifest_json(conn, ALICE, [first, second])
    assert not m.list_items(conn, 11)
    assert not list((m.config.DATA_DIR / "marketplace_previews").iterdir())


def test_preview_references_invalid_update_and_owner_delete(conn):
    item = publish(conn, preview_image="/bio-templates/demo.png")
    with pytest.raises(ValueError):
        m.update_item(conn, ALICE, item["id"], {"title": ""})
    assert m.list_items(conn, 11)[0]["title"] == item["title"]
    _, raw = m.export_open_source_bundle(conn, item["id"])
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert "preview.png" not in archive.namelist()
        assert json.loads(archive.read("manifest.json"))["preview_image"] == item["preview_image"]
    fork = m.fork_item(conn, BOB, item["id"])
    m.delete_item(conn, ALICE, item["id"])
    assert m.list_items(conn, 22)[0]["id"] == fork["id"]


def test_parallel_stars_do_not_lose_counts(tmp_path):
    path = tmp_path / "market.db"
    with sqlite3.connect(path) as conn:
        item = publish(conn)

    def star(user_id):
        with sqlite3.connect(path, timeout=15) as conn:
            return m.toggle_star(conn, {"id": user_id}, item["id"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(star, range(1, 13)))
    assert all(r["starred"] for r in results)
    with sqlite3.connect(path) as conn:
        assert m.list_items(conn, 11)[0]["stars_count"] == 12


def test_starters_python_syntax(conn):
    m.seed_community_starters(conn)
    for entry in m.list_items(conn, 11):
        if entry["language"] == "python":
            compile(entry["code"], entry["title"], "exec")


def test_apache_license_uses_creation_year_instead_of_current_year(conn):
    item = publish(conn, license="Apache-2.0")
    conn.execute("UPDATE marketplace_items SET created_at='2001-06-01T00:00:00+00:00' WHERE id=?", (item["id"],))
    _, raw = m.export_open_source_bundle(conn, item["id"])
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        text = archive.read("LICENSE").decode()
        assert "Copyright 2001 Alice Research" in text
        assert "[yyyy]" not in text and "[name of copyright owner]" not in text


# Real cookie-authenticated ASGI requests, backed by a fresh temporary application DB.
from tests.enhancement_support import BackendCase
import httpx
from app import main


class MarketplaceAPITests(BackendCase):
    async def test_catalog_publish_update_preview_delete_and_auth(self):
        listing = await self.client.get("/api/marketplace/items")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertTrue(listing.json()["ok"])
        self.assertEqual(len(listing.json()["items"]), 4)
        self.assertEqual(len((await self.client.get("/api/marketplace/items")).json()["items"]), 4)
        self.conn.execute("UPDATE users SET github_login='api-author', avatar_url='https://example.org/a.png' WHERE id=?", (self.uid,))
        self.conn.commit()
        data = payload(preview_base64="data:image/png;base64," + base64.b64encode(png()).decode())
        response = await self.client.post("/api/marketplace/items", json=data)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()["item"]
        self.assertEqual(item["user_id"], self.uid)
        self.assertEqual(item["author_github"], "api-author")
        self.assertEqual(item["author_avatar"], "https://example.org/a.png")
        self.assertTrue(item["preview_image"].startswith("/api/marketplace/previews/"))
        image = await self.client.get(item["preview_image"])
        self.assertEqual(image.status_code, 200, image.text)
        self.assertEqual(image.content, png())
        self.assertEqual(image.headers["content-type"], "image/png")
        filtered = await self.client.get("/api/marketplace/items", params={"mine": "1", "category": data["category"],
            "query": "volcano", "author": "api-author", "sort": "newest", "starred": "0"})
        self.assertEqual([i["id"] for i in filtered.json()["items"]], [item["id"]])
        path = "/api/marketplace/items/" + item["id"]
        edited = await self.client.put(path, json={"title": "Edited", "preview_image": item["preview_image"]})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["item"]["preview_image"], item["preview_image"])
        self.assertEqual((await self.client.get("/api/marketplace/items?sort=invalid")).status_code, 400)
        self.assertEqual((await self.client.post("/api/marketplace/items", json={"title": "no code"})).status_code, 400)
        self.assertEqual((await self.client.delete(path)).json(), {"ok": True})
        self.assertEqual((await self.client.put(path, json={"title": "gone"})).status_code, 404)
        self.assertEqual((await self.client.get(item["preview_image"])).status_code, 404)
        self.client.cookies.clear()
        for method, url, body in [
            ("GET", "/api/marketplace/items", None), ("POST", "/api/marketplace/items", data),
            ("PUT", path, {}), ("DELETE", path, None), ("POST", path + "/star", None),
            ("POST", path + "/fork", {}), ("GET", path + "/export", None),
            ("POST", "/api/marketplace/import", {"manifest": data}), ("GET", item["preview_image"], None),
        ]:
            result = await self.client.request(method, url, **({"json": body} if body is not None else {}))
            self.assertEqual(result.status_code, 401, (method, url, result.text))

    async def test_star_fork_export_import_roundtrip(self):
        original = (await self.client.post("/api/marketplace/items", json=payload(
            source_url="https://github.com/example/analysis"))).json()["item"]
        path = "/api/marketplace/items/" + original["id"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://127.0.0.1") as other:
            registered = await other.post("/api/auth/register", json={"email": "market@example.org", "name": "Importer", "password": "test-password"})
            uid = registered.json()["user"]["id"]
            first = await other.post(path + "/star")
            self.assertEqual(first.json(), {"ok": True, "starred": True, "stars_count": 1})
            starred = (await other.get("/api/marketplace/items?starred=1")).json()["items"]
            self.assertEqual([i["id"] for i in starred], [original["id"]])
            self.assertEqual((await other.post(path + "/star")).json()["stars_count"], 0)
            fork = (await other.post(path + "/fork", json={"title": "Fork title"})).json()["item"]
            self.assertEqual(fork["user_id"], uid)
            self.assertEqual(fork["forked_from"], original["id"])
            self.assertEqual(fork["title"], "Fork title")
            self.assertEqual((await other.post(path + "/fork")).status_code, 200)
            exported = await other.get(path + "/export")
            self.assertEqual(exported.status_code, 200, exported.text)
            self.assertEqual(exported.headers["content-type"], "application/zip")
            self.assertIn('attachment; filename="', exported.headers["content-disposition"])
            with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
                self.assertEqual(archive.read("analysis.py").decode(), original["code"])
                manifest = json.loads(archive.read("manifest.json"))
            imported = await other.post("/api/marketplace/import", json={"manifest": manifest})
            self.assertEqual(imported.status_code, 200, imported.text)
            items = imported.json()["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["user_id"], uid)
            self.assertEqual(items[0]["author_name"], "Importer")
            self.assertEqual(items[0]["source_url"], original["source_url"])
            self.assertEqual(items[0]["code"], original["code"])
            batch = await other.post("/api/marketplace/import", json={"manifest": [manifest, manifest]})
            self.assertEqual(len(batch.json()["items"]), 2)
        source = next(i for i in (await self.client.get("/api/marketplace/items?sort=forks")).json()["items"] if i["id"] == original["id"])
        self.assertEqual(source["forks_count"], 2)
        self.assertEqual(source["downloads_count"], 1)

    async def test_private_owner_export_and_error_statuses(self):
        image = base64.b64encode(png()).decode()
        private = (await self.client.post("/api/marketplace/items", json=payload(
            visibility="private", preview_base64=image))).json()["item"]
        path = "/api/marketplace/items/" + private["id"]
        self.assertEqual((await self.client.get(path + "/export")).status_code, 200)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://127.0.0.1") as other:
            await other.post("/api/auth/register", json={"email": "viewer@example.org", "name": "Viewer", "password": "test-password"})
            public = (await other.get("/api/marketplace/items")).json()["items"]
            self.assertNotIn(private["id"], [i["id"] for i in public])
            for method, url, body in [
                ("PUT", path, {"title": "stolen"}), ("DELETE", path, None),
                ("POST", path + "/star", None), ("POST", path + "/fork", {}), ("GET", path + "/export", None),
            ]:
                response = await other.request(method, url, **({"json": body} if body is not None else {}))
                self.assertEqual(response.status_code, 403, (url, response.text))
            self.assertEqual((await other.get(private["preview_image"])).status_code, 404)
        for suffix in ("/export", "/star", "/fork"):
            method = self.client.get if suffix == "/export" else self.client.post
            self.assertEqual((await method("/api/marketplace/items/missing" + suffix)).status_code, 404)
        self.assertEqual((await self.client.delete("/api/marketplace/items/missing")).status_code, 404)
        for manifest in (None, 1, "invalid", [payload(), {}]):
            response = await self.client.post("/api/marketplace/import", json={"manifest": manifest})
            self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual((await self.client.post(path + "/fork", json={"title": 12})).status_code, 400)
        self.assertEqual((await self.client.get("/api/marketplace/previews/..%5Csecret.png")).status_code, 400)
        self.assertEqual((await self.client.get("/api/marketplace/previews/missing.png")).status_code, 404)
