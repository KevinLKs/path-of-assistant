"""Tests for the update checker and safe updater."""

import io
import stat
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_mod
from app import updater


def _build_zip(files: dict[str, bytes], top: str = "PathOfAssistant") -> bytes:
    files = {"frontend/out/index.html": b"ui", **files}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, content in files.items():
            zf.writestr(f"{top}/{rel}", content)
    return buf.getvalue()


def test_is_newer_version():
    assert updater.is_newer_version("1.5.2", "1.5.1") is True
    assert updater.is_newer_version("v1.10.0", "1.9.9") is True
    assert updater.is_newer_version("v2.0", "1.9.9") is True
    assert updater.is_newer_version("v1.5.1", "1.5.1") is False
    assert updater.is_newer_version("1.5.0", "1.5.1") is False


def test_is_protected_path():
    assert updater.is_protected_path(".env") is True
    assert updater.is_protected_path("backend/.env") is True
    assert updater.is_protected_path("backend/data/sessions.db") is True
    assert updater.is_protected_path("backend/data/sessions.db-wal") is True
    assert updater.is_protected_path("backend/data/app_settings.json") is True
    assert updater.is_protected_path("backend/data/pob_builds/hero.xml") is True
    assert updater.is_protected_path("backend/data/debug.log") is True
    assert updater.is_protected_path("backend/.venv/Scripts/python.exe") is True
    assert updater.is_protected_path("frontend/node_modules/next/package.json") is True
    assert updater.is_protected_path("backend/app/main.py") is False
    assert updater.is_protected_path("frontend/src/app/page.tsx") is False


def test_allowed_https_url():
    assert updater._is_allowed_https_url("https://api.github.com/repos/a/b/zipball/v1.5.2") is False
    assert updater._is_allowed_https_url("https://github.com/KevinLKs/path-of-assistant/archive/refs/tags/v1.5.2.zip") is True
    assert updater._is_allowed_https_url("https://github.com/KevinLKs/path-of-assistant/releases/download/v1.8.0/PathOfAssistant-win.zip") is True
    assert updater._is_allowed_https_url("https://release-assets.githubusercontent.com/github-production-release-asset/1/2") is True
    assert updater._is_allowed_https_url("https://objects.githubusercontent.com/github-production-release-asset/1/2") is True
    assert updater._is_allowed_https_url("http://github.com/a/b.zip") is False
    assert updater._is_allowed_https_url("https://evil.example/payload.zip") is False


def test_extract_and_apply_zip_preserves_protected_files(tmp_path):
    (tmp_path / "backend" / "data").mkdir(parents=True)
    (tmp_path / "backend" / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    (tmp_path / "backend" / "data" / "sessions.db").write_bytes(b"db-keep")
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi>=0.115.0\n", encoding="utf-8")

    payload = _build_zip(
        {
            "backend/app/main.py": b"# updated\n",
            "backend/requirements.txt": b"fastapi>=0.115.0\n",
            "backend/.env": b"SECRET=overwrite\n",
            "backend/data/sessions.db": b"db-wiped",
            "frontend/package.json": b'{"name": "fe"}',
        }
    )

    changed = updater._extract_and_apply_zip(payload, tmp_path)
    assert changed == {"backend/app/main.py", "frontend/package.json", "frontend/out/index.html"}
    assert (tmp_path / "backend" / "app" / "main.py").read_bytes() == b"# updated\n"
    assert (tmp_path / "backend" / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert (tmp_path / "backend" / "data" / "sessions.db").read_bytes() == b"db-keep"


def test_safe_extract_rejects_traversal_and_symlinks(tmp_path):
    bad_traversal = _build_zip(
        {
            "backend/app/main.py": b"ok",
            "../escape.txt": b"bad",
        }
    )
    with pytest.raises(RuntimeError, match="unsafe file path"):
        updater._extract_and_apply_zip(bad_traversal, tmp_path)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("repo-123/backend/app/link.py")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(RuntimeError, match="symlink"):
        updater._extract_and_apply_zip(buf.getvalue(), tmp_path)


def test_zip_update_is_undone_when_a_file_cannot_be_replaced(tmp_path, monkeypatch):
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / "backend" / "app" / "main.py").write_bytes(b"old main")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_bytes(b"old package")
    payload = _build_zip(
        {"backend/app/main.py": b"new", "backend/app/added.py": b"new", "frontend/package.json": b"new"}
    )
    real_replace = updater.os.replace

    def locked(src, dst):
        if str(dst).endswith("package.json"):
            raise PermissionError("file in use")
        real_replace(src, dst)

    monkeypatch.setattr(updater.os, "replace", locked)
    with pytest.raises(RuntimeError, match="was undone"):
        updater._extract_and_apply_zip(payload, tmp_path)
    files = {f.relative_to(tmp_path).as_posix(): f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
    assert files == {"backend/app/main.py": b"old main", "frontend/package.json": b"old package"}


def test_zip_update_removes_frontend_sources_the_release_dropped(tmp_path):
    (tmp_path / "frontend" / "src").mkdir(parents=True)
    (tmp_path / "frontend" / "src" / "Old.tsx").write_bytes(b"old")
    (tmp_path / "my-notes.txt").write_bytes(b"mine")
    payload = _build_zip({"backend/app/main.py": b"x", "frontend/package.json": b"{}"})
    assert "frontend/src/Old.tsx" in updater._extract_and_apply_zip(payload, tmp_path)
    assert not (tmp_path / "frontend" / "src" / "Old.tsx").exists()
    assert (tmp_path / "my-notes.txt").exists()


def test_windows_leaves_pip_to_the_launcher(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater, "_run_cmd", lambda *_a, **_kw: pytest.fail("pip must not run in the server"))
    updater._post_update_steps(tmp_path, {"backend/requirements.txt"})
    flag = tmp_path / updater.RESTART_FLAG
    assert flag.read_text(encoding="utf-8") == "pip"
    updater.clear_restart_flag(tmp_path)
    assert flag.exists()
    flag.write_text("restart", encoding="utf-8")
    updater.clear_restart_flag(tmp_path)
    assert not flag.exists()


def test_update_route_blocks_cross_origin():
    client = TestClient(main_mod.app)
    res = client.post("/api/update", headers={"Origin": "https://evil.example"})
    assert res.status_code == 403
    res_restart = client.post("/api/update/restart", headers={"Origin": "https://evil.example"})
    assert res_restart.status_code == 403


def test_trigger_restart_checks_flag_platform_and_spawns_launcher(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_last_restart_ts", 0.0)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    spawned = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd, **kw: spawned.append((cmd, kw)))

    assert updater.trigger_restart(tmp_path)["status"] == "not_pending"

    flag = tmp_path / updater.RESTART_FLAG
    flag.parent.mkdir(parents=True)
    flag.write_text("restart", encoding="utf-8")
    assert updater.trigger_restart(tmp_path)["status"] == "unsupported"

    launcher = tmp_path / "launch_app.ps1"
    launcher.write_text("# launcher\n", encoding="utf-8")
    main_py = tmp_path / "backend" / "app" / "main.py"
    main_py.parent.mkdir(parents=True)
    main_py.write_text('version="1.8.2"\n', encoding="utf-8")

    # On Linux without launch_app.sh, restart is unsupported
    monkeypatch.setattr(updater.sys, "platform", "linux")
    assert updater.can_restart(tmp_path) is False
    assert updater.trigger_restart(tmp_path)["status"] == "unsupported"

    # With launch_app.sh on Linux, restart spawns bash launch_app.sh --no-browser
    sh_launcher = tmp_path / "launch_app.sh"
    sh_launcher.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    assert updater.can_restart(tmp_path) is True
    res_linux = updater.trigger_restart(tmp_path)
    assert res_linux["status"] == "restarting" and res_linux["target_version"] == "1.8.2"
    assert len(spawned) == 1
    cmd_l, kw_l = spawned[0]
    assert str(sh_launcher) in cmd_l and "--no-browser" in cmd_l
    assert kw_l["start_new_session"] is True and kw_l["close_fds"] is True

    # Immediate duplicate trigger is blocked by cooldown
    assert updater.trigger_restart(tmp_path)["status"] == "busy"

    # Reset cooldown and verify Windows launcher
    monkeypatch.setattr(updater, "_last_restart_ts", 0.0)
    spawned.clear()
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater.shutil, "which", lambda name: name)
    assert updater.can_restart(tmp_path) is True
    res = updater.trigger_restart(tmp_path)
    assert res["status"] == "restarting" and res["target_version"] == "1.8.2"
    assert len(spawned) == 1
    cmd, kw = spawned[0]
    assert str(launcher) in cmd and "-NoBrowser" in cmd
    assert kw["cwd"] == str(tmp_path) and kw["close_fds"] is True


def test_restart_route_maps_status_codes(monkeypatch):
    client = TestClient(main_mod.app)
    monkeypatch.setattr(
        main_mod, "trigger_restart", lambda: {"status": "not_pending", "message": "No restart is pending.", "target_version": None}
    )
    assert client.post("/api/update/restart").status_code == 409

    monkeypatch.setattr(
        main_mod, "trigger_restart", lambda: {"status": "restarting", "message": "Restarting…", "target_version": "1.8.2"}
    )
    res = client.post("/api/update/restart")
    assert res.status_code == 200 and res.json() == {"restarting": True, "target_version": "1.8.2"}


@pytest.mark.anyio
async def test_apply_update_prefers_release_asset_with_prebuilt_frontend(tmp_path, monkeypatch):
    # Existing stale built chunk that should be removed when the new prebuilt frontend/out arrives
    (tmp_path / "frontend" / "out" / "_next").mkdir(parents=True)
    (tmp_path / "frontend" / "out" / "_next" / "old-chunk.js").write_bytes(b"old")
    (tmp_path / "frontend" / "out" / "index.html").write_bytes(b"<html>old</html>")

    payload = _build_zip(
        {
            "backend/app/main.py": b'version="1.8.0"\n',
            "backend/requirements.txt": b"fastapi>=0.115.0\n",
            "frontend/package.json": b'{"name": "fe"}',
            "frontend/src/app/page.tsx": b"export default function Page() { return null; }\n",
            "frontend/out/index.html": b"<html>new</html>",
            "frontend/out/_next/new-chunk.js": b"new",
        },
        top="PathOfAssistant",
    )

    asset_url = "https://github.com/KevinLKs/path-of-assistant/releases/download/v1.8.0/PathOfAssistant-win.zip"

    async def fake_fetch(_current):
        return (
            {
                "tag_name": "v1.8.0",
                "version": "1.8.0",
                "html_url": "https://github.com/KevinLKs/path-of-assistant/releases/tag/v1.8.0",
                "asset_url": asset_url,
            },
            None,
        )

    downloaded: list[str] = []

    async def fake_download(url, _current):
        downloaded.append(url)
        return payload

    monkeypatch.setattr(updater, "_fetch_latest_release", fake_fetch)
    monkeypatch.setattr(updater, "_download_zipball", fake_download)
    monkeypatch.setattr(updater.shutil, "which", lambda _name: None)

    result = await updater.apply_update("1.7.6", root=tmp_path)
    assert downloaded == [asset_url]
    assert result["status"] == "updated"
    assert result["version"] == "1.8.0"
    assert result["warnings"] == []  # no "npm not found" warning when frontend/out was bundled
    assert (tmp_path / "frontend" / "out" / "index.html").read_bytes() == b"<html>new</html>"
    assert (tmp_path / "frontend" / "out" / "_next" / "new-chunk.js").read_bytes() == b"new"
    assert not (tmp_path / "frontend" / "out" / "_next" / "old-chunk.js").exists()


@pytest.mark.anyio
async def test_fetch_latest_release_uses_web_redirect_without_github_api(monkeypatch):
    requested: list[tuple[str, str]] = []

    class FakeResp:
        def __init__(self, status_code: int, location: str = "", url: str = ""):
            self.status_code = status_code
            self.headers = {"location": location} if location else {}
            self.url = url

    class FakeClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def head(self, url, **_kw):
            requested.append(("HEAD", url))
            return FakeResp(302, location="https://github.com/KevinLKs/path-of-assistant/releases/tag/v1.8.0")

    monkeypatch.setattr(updater.httpx, "AsyncClient", FakeClient)
    release, err = await updater._fetch_latest_release("1.7.6")
    assert err is None
    assert release is not None
    assert requested == [("HEAD", "https://github.com/KevinLKs/path-of-assistant/releases/latest")]
    assert all("api.github.com" not in u for _, u in requested)
    assert release["tag_name"] == "v1.8.0"
    assert release["version"] == "1.8.0"
    assert release["html_url"] == "https://github.com/KevinLKs/path-of-assistant/releases/tag/v1.8.0"
    assert release["asset_url"] == "https://github.com/KevinLKs/path-of-assistant/releases/download/v1.8.0/PathOfAssistant-win.zip"


@pytest.mark.anyio
async def test_fetch_latest_release_handles_no_releases_and_405_fallback(monkeypatch):
    class FakeResp:
        def __init__(self, status_code: int, location: str = ""):
            self.status_code = status_code
            self.headers = {"location": location} if location else {}
            self.url = ""

    class NoReleasesClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def head(self, _url, **_kw):
            return FakeResp(302, location="https://github.com/KevinLKs/path-of-assistant/releases")

    monkeypatch.setattr(updater.httpx, "AsyncClient", NoReleasesClient)
    release, err = await updater._fetch_latest_release("1.7.6")
    assert release is None and err == "No releases found."

    class Head405Client:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def head(self, _url, **_kw):
            return FakeResp(405)

        async def get(self, _url, **_kw):
            return FakeResp(302, location="/KevinLKs/path-of-assistant/releases/tag/v1.9.0")

    monkeypatch.setattr(updater.httpx, "AsyncClient", Head405Client)
    release, err = await updater._fetch_latest_release("1.7.6")
    assert err is None and release is not None and release["version"] == "1.9.0"


OWN = "https://github.com/KevinLKs/path-of-assistant"


def test_downloads_are_limited_to_this_fork():
    assert updater.GITHUB_REPO == "KevinLKs/path-of-assistant"
    assert updater._is_allowed_https_url(f"{OWN}/releases/download/v1.0.0/PathOfAssistant-win.zip") is True
    for url in (
        "https://github.com/ariftahab/path-of-assistant/releases/download/v1.0.0/PathOfAssistant-win.zip",
        "https://github.com/KevinLKs/path-of-assistant-evil/x.zip",
        f"{OWN}/../../evil/x.zip",
        f"{OWN}/%2e%2e/%2e%2e/evil/x.zip",
    ):
        assert updater._is_allowed_https_url(url) is False, url


@pytest.mark.anyio
async def test_release_redirect_to_another_repo_is_refused(monkeypatch):
    class Client:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def head(self, _url, **_kw):
            location = "https://github.com/ariftahab/path-of-assistant/releases/tag/v9.0.0"
            return type("Resp", (), {"status_code": 302, "headers": {"location": location}, "url": ""})()

    monkeypatch.setattr(updater.httpx, "AsyncClient", Client)
    assert await updater._fetch_latest_release("1.0.0") == (None, "Invalid release response.")


def test_nothing_contacts_github_without_a_click(monkeypatch):
    """Starting, using and closing the app must not check for or install an update."""
    async def forbidden(*_a, **_kw):
        pytest.fail("update code ran without a click")

    for name in ("_fetch_latest_release", "_download_zipball"):
        monkeypatch.setattr(updater, name, forbidden)
    with TestClient(main_mod.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/sessions").status_code == 200
        assert client.post("/api/update/on-close").status_code in (404, 405)


def test_package_without_built_interface_changes_nothing(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("x/backend/app/main.py", b"new")
        zf.writestr("x/frontend/package.json", b"{}")
    with pytest.raises(RuntimeError, match="no built interface"):
        updater._extract_and_apply_zip(buf.getvalue(), tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.anyio
async def test_apply_update_refusals(tmp_path, monkeypatch):
    async def fetch(_current):
        return {"version": "1.0.1", "asset_url": "x"}, None

    async def missing(_url, _current):
        raise updater._DownloadNotFoundError("404")

    monkeypatch.setattr(updater, "_fetch_latest_release", fetch)
    monkeypatch.setattr(updater, "_download_zipball", missing)
    assert (await updater.apply_update("1.0.1", root=tmp_path))["status"] == "up_to_date"
    assert (await updater.apply_update("2.0.0", root=tmp_path))["status"] == "up_to_date"  # never a downgrade
    result = await updater.apply_update("1.0.0", root=tmp_path)
    assert result["status"] == "failed" and "no Windows package yet" in result["message"]
    (tmp_path / ".git").mkdir()
    assert "git pull" in (await updater.apply_update("1.0.0", root=tmp_path))["message"]
