"""Manual in-app updater: installs a release of this fork, and only when the user clicks Update.

Nothing here runs on its own: no check at startup, no background check, no update when the window closes.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

GITHUB_REPO = "KevinLKs/path-of-assistant"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_LATEST_RELEASE_URL = f"{GITHUB_REPO_URL}/releases/latest"
RELEASE_ASSET_NAME = "PathOfAssistant-win.zip"
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

MAX_ZIP_BYTES = 100 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024

PROTECTED_EXACT = frozenset(
    {
        ".env",
        "backend/.env",
        "frontend/.env",
        "frontend/.env.local",
        "backend/data/sessions.db",
        "backend/data/item_translations.json",
        "backend/data/overlay_positions.json",
        "backend/data/overlay_settings.json",
        "backend/data/overlay_prefs.json",
    }
)
PROTECTED_PREFIXES = (
    ".git/",
    ".venv/",
    "venv/",
    "backend/.venv/",
    "backend/venv/",
    "frontend/node_modules/",
    "frontend/.next/",
    "backend/data/tmp_uploads/",
    "backend/data/pob_builds/",
)
PROTECTED_DATA_PREFIXES = (
    "sessions.db",
    "app_settings.json",
    "trade_price_state.",
    "trade_data_cache.json",
    "update_pending.txt",
)

_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")
_APP_VERSION_RE = re.compile(r'^\s*version="([^"]+)"', re.MULTILINE)
RESTART_MESSAGE = "Restart Path of Assistant to finish the update."
# Left behind by an update until the server restarts; launch_app.ps1 reads it. Contains "pip" when
# the Python packages must be installed while the server (which locks them on Windows) is stopped.
RESTART_FLAG = "backend/data/update_pending.txt"
_update_lock = asyncio.Lock()
_RESTART_COOLDOWN_SECONDS = 15.0
_last_restart_ts: float = 0.0


def parse_semver(version: str) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.match(version.strip().lstrip("vV"))
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


def is_newer_version(latest: str, current: str) -> bool:
    a = parse_semver(latest)
    b = parse_semver(current)
    return a is not None and b is not None and a > b


def is_protected_path(rel_posix: str) -> bool:
    """Return True for personal config, local DBs, venvs, and build caches never overwritten on update."""
    norm = rel_posix.replace("\\", "/").lstrip("/")
    lower = norm.lower()
    if lower in PROTECTED_EXACT:
        return True
    if any(lower.startswith(prefix) for prefix in PROTECTED_PREFIXES):
        return True
    if lower.startswith("backend/data/"):
        name = lower[len("backend/data/") :]
        if name.endswith(".log") or any(name.startswith(p) for p in PROTECTED_DATA_PREFIXES):
            return True
    return False


def _is_own_repo_path(path: str) -> bool:
    return ".." not in unquote(path) and path.lower().startswith(f"/{GITHUB_REPO}/".lower())


def _is_allowed_https_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ALLOWED_DOWNLOAD_HOSTS:
        return False
    # On github.com itself only this fork's own releases; the other hosts serve what it redirects to.
    return host != "github.com" or _is_own_repo_path(parsed.path)


def version_on_disk(root: Path = PROJECT_ROOT) -> str | None:
    """The version of the installed files, which is newer than the running one after an update."""
    try:
        match = _APP_VERSION_RE.search((root / "backend" / "app" / "main.py").read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group(1) if match else None


def restart_pending(root: Path = PROJECT_ROOT) -> bool:
    return (root / RESTART_FLAG).is_file()


def can_restart(root: Path = PROJECT_ROOT) -> bool:
    if sys.platform == "win32":
        return (root / "launch_app.ps1").is_file()
    return (root / "launch_app.sh").is_file()


def trigger_restart(root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Spawn the platform launcher detached without opening a new browser window."""
    global _last_restart_ts
    if _update_lock.locked():
        return {"status": "busy", "message": "An update is still running.", "target_version": None}
    if _last_restart_ts and (time.monotonic() - _last_restart_ts) < _RESTART_COOLDOWN_SECONDS:
        return {
            "status": "busy",
            "message": "A restart is already in progress.",
            "target_version": version_on_disk(root),
        }
    if not restart_pending(root):
        return {"status": "not_pending", "message": "No restart is pending.", "target_version": None}
    if not can_restart(root):
        return {
            "status": "unsupported",
            "message": "In-app restart is not available for this installation.",
            "target_version": None,
        }

    popen_kwargs: dict[str, Any] = {
        "cwd": str(root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        powershell = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        launcher = root / "launch_app.ps1"
        cmd = [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(launcher),
            "-NoBrowser",
        ]
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
    else:
        bash = shutil.which("bash") or "/bin/bash"
        launcher = root / "launch_app.sh"
        cmd = [bash, str(launcher), "--no-browser"]
        popen_kwargs["start_new_session"] = True

    try:
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError as exc:
        return {"status": "failed", "message": f"Could not start the launcher: {exc}", "target_version": None}

    _last_restart_ts = time.monotonic()
    return {"status": "restarting", "message": "Restarting…", "target_version": version_on_disk(root)}


def clear_restart_flag(root: Path = PROJECT_ROOT) -> None:
    """Called on server start: the update is live, unless the launcher still has packages to install."""
    flag = root / RESTART_FLAG
    try:
        if flag.read_text(encoding="utf-8").strip() != "pip":
            flag.unlink()
    except OSError:
        pass


class _DownloadNotFoundError(RuntimeError):
    """Raised when a release download URL returns HTTP 404 (e.g. asset not uploaded yet)."""


def _extract_release_tag(url: str) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "github.com":
        return None
    marker = "/releases/tag/"
    if marker not in parsed.path:
        return None
    raw_tag = parsed.path.split(marker, 1)[1].strip("/").split("/", 1)[0]
    tag = unquote(raw_tag).strip()
    return tag or None


async def _fetch_latest_release(current_version: str) -> tuple[dict[str, str] | None, str | None]:
    """Discover the latest release tag via github.com's /releases/latest redirect (no api.github.com)."""
    headers = {"User-Agent": f"PathOfAssistant/{current_version}"}
    current_url = GITHUB_LATEST_RELEASE_URL
    tag: str | None = None

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            for _ in range(5):
                res = await client.head(current_url, headers=headers)
                if res.status_code == 405:
                    res = await client.get(current_url, headers=headers)
                if res.status_code in (301, 302, 303, 307, 308):
                    location = res.headers.get("location")
                    if not location:
                        return None, "Invalid release response."
                    next_url = urljoin(current_url, location)
                    parsed = urlsplit(next_url)
                    if (
                        parsed.scheme != "https"
                        or (parsed.hostname or "").lower() != "github.com"
                        or not _is_own_repo_path(parsed.path)
                    ):
                        return None, "Invalid release response."
                    tag = _extract_release_tag(next_url)
                    if tag:
                        break
                    if parsed.path.rstrip("/").endswith("/releases"):
                        return None, "No releases found."
                    current_url = next_url
                    continue
                if res.status_code == 404:
                    return None, "No releases found."
                if res.status_code in (403, 429):
                    return None, "GitHub rate limit reached."
                if res.status_code == 200:
                    tag = _extract_release_tag(str(res.url))
                    if tag:
                        break
                    return None, "No releases found."
                return None, "Could not reach GitHub."
    except httpx.HTTPError:
        return None, "Could not reach GitHub."

    if not tag:
        return None, "No releases found."

    tag_quoted = quote(tag, safe=".-_+~")
    html_url = f"{GITHUB_REPO_URL}/releases/tag/{tag_quoted}"
    asset_url = f"{GITHUB_REPO_URL}/releases/download/{tag_quoted}/{RELEASE_ASSET_NAME}"

    return {
        "tag_name": tag,
        "version": tag.lstrip("vV"),
        "html_url": html_url,
        "asset_url": asset_url,
    }, None


async def check_update_status(current_version: str, root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Ask GitHub for this fork's latest release. Only called when the user clicks Update."""

    def status(state: str, latest: str | None, message: str | None = None) -> dict[str, Any]:
        return {"state": state, "current": current_version, "latest": latest, "message": message}

    if restart_pending(root):
        return status("restart_pending", version_on_disk(root), RESTART_MESSAGE)
    release, err = await _fetch_latest_release(current_version)
    if err or not release:
        return status("error", None, err or "Could not check for updates.")
    newer = is_newer_version(release["version"], current_version)
    return status("update_available" if newer else "up_to_date", release["version"])


async def _download_zipball(url: str, current_version: str) -> bytes:
    """Download a GitHub release zipball while validating every redirect stays on allowed HTTPS hosts."""
    headers = {"User-Agent": f"PathOfAssistant/{current_version}"}
    current_url = url
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=False) as client:
        for _ in range(6):
            if not _is_allowed_https_url(current_url):
                raise RuntimeError("Blocked unexpected download host.")
            async with client.stream("GET", current_url, headers=headers) as res:
                if res.status_code in (301, 302, 303, 307, 308):
                    location = res.headers.get("location")
                    if not location:
                        raise RuntimeError("Invalid redirect from GitHub.")
                    current_url = urljoin(current_url, location)
                    continue
                if res.status_code == 404:
                    raise _DownloadNotFoundError("Download failed (HTTP 404).")
                if res.status_code != 200:
                    raise RuntimeError(f"Download failed (HTTP {res.status_code}).")
                buf = io.BytesIO()
                total = 0
                async for chunk in res.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_ZIP_BYTES:
                        raise RuntimeError("Release archive exceeded size limit.")
                    buf.write(chunk)
                return buf.getvalue()
    raise RuntimeError("Too many redirects while downloading release.")


def _same_content(a: Path, b: Path) -> bool:
    """Compare two files, ignoring the line endings git may have converted."""
    if not a.is_file() or not b.is_file():
        return False
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


def _replace_files(stage: Path, backup: Path, root: Path) -> set[str]:
    """Copy the staged files over ``root`` and return the changed paths; on any error put everything back."""
    root = root.resolve()
    staged = {f.relative_to(stage).as_posix() for f in stage.rglob("*") if f.is_file()}
    # Pages and components a release dropped would still be compiled, and can break the build.
    # When the release ships a prebuilt frontend/out, drop stale hashed files from the old build too.
    dropped: set[str] = set()
    prune_dirs = [root / "frontend" / "src"]
    if (stage / "frontend" / "out" / "index.html").is_file():
        prune_dirs.append(root / "frontend" / "out")
    for prune_dir in prune_dirs:
        if prune_dir.is_dir():
            dropped |= {f.relative_to(root).as_posix() for f in prune_dir.rglob("*") if f.is_file()} - staged

    changed: set[str] = set()
    done: list[str] = []
    try:
        for rel in sorted(staged | dropped):
            target = (root / rel).resolve()
            if is_protected_path(rel) or not target.is_relative_to(root):
                continue
            if rel in staged and _same_content(stage / rel, target):
                continue
            if target.is_file():
                saved = backup / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
            done.append(rel)
            if rel in dropped:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp_target = target.with_name(target.name + ".poa_tmp")
                shutil.copy2(stage / rel, tmp_target)
                if os.name != "nt" and rel.endswith(".sh"):
                    try:
                        os.chmod(tmp_target, tmp_target.stat().st_mode | 0o755)
                    except OSError:
                        pass
                os.replace(tmp_target, target)
            changed.add(rel)
    except OSError as exc:
        not_restored = []
        for rel in reversed(done):
            target = root / rel
            try:
                target.with_name(target.name + ".poa_tmp").unlink(missing_ok=True)
                if rel not in changed:
                    continue  # The step that failed never touched the original
                if (backup / rel).is_file():
                    shutil.copy2(backup / rel, target)
                else:
                    target.unlink(missing_ok=True)
            except OSError:
                not_restored.append(rel)
        if not_restored:
            raise RuntimeError(
                f"Update failed ({exc}) and these files could not be restored: {', '.join(not_restored)}."
            ) from exc
        raise RuntimeError(f"Update failed and was undone: {exc}") from exc
    return changed


def _extract_and_apply_zip(zip_bytes: bytes, root: Path) -> set[str]:
    """Validate and stage the release package, then replace the non-protected files; returns the changed paths."""
    with tempfile.TemporaryDirectory(prefix="poa_update_") as tmp:
        stage = Path(tmp).resolve() / "stage"
        stage.mkdir()
        members: list[tuple[zipfile.ZipInfo, str]] = []
        total_uncompressed = 0

        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                # Reject symlinks embedded in release archives.
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise RuntimeError("Archive contains a symlink; update aborted.")
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                    raise RuntimeError("Extracted archive exceeded size limit.")

                raw_path = info.filename.replace("\\", "/")
                parts = PurePosixPath(raw_path).parts
                if len(parts) < 2 or raw_path.startswith("/") or ":" in raw_path or ".." in parts:
                    raise RuntimeError("Archive contains an unsafe file path.")
                rel = "/".join(parts[1:])  # Strip single top-level folder (GitHub zipball or release bundle).
                if not rel:
                    continue
                members.append((info, rel))

            prefixes = {PurePosixPath(info.filename.replace("\\", "/")).parts[0] for info, _ in members}
            if len(prefixes) != 1:
                raise RuntimeError("Unexpected release archive layout.")

            for info, rel in members:
                if is_protected_path(rel):
                    continue
                dest = (stage / rel).resolve()
                if not dest.is_relative_to(stage):
                    raise RuntimeError("Archive path escaped staging directory.")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out)

        if not (stage / "backend" / "app" / "main.py").is_file() or not (
            stage / "frontend" / "package.json"
        ).is_file():
            raise RuntimeError("Downloaded archive does not look like Path of Assistant.")

        if not (stage / "frontend" / "out" / "index.html").is_file():
            raise RuntimeError("The release package has no built interface; update aborted.")
        return _replace_files(stage, Path(tmp) / "backup", root)


def _run_cmd(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _post_update_steps(root: Path, changed: set[str]) -> list[str]:
    """Leave the restart flag and install changed dependencies; returns warnings."""
    warnings: list[str] = []
    pip_at_launch = False
    if "backend/requirements.txt" in changed:
        if sys.platform == "win32":
            pip_at_launch = True
        else:
            req_file = root / "backend" / "requirements.txt"
            try:
                res = _run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req_file)], root / "backend")
                if res.returncode != 0:
                    warnings.append("Python dependencies failed to update; run pip install -r requirements.txt manually.")
            except (OSError, subprocess.SubprocessError):
                warnings.append("Could not run pip install; update Python dependencies manually.")

    flag = root / RESTART_FLAG
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("pip" if pip_at_launch else "restart", encoding="utf-8")

    return warnings


async def apply_update(current_version: str, root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Download and install the latest release. Only called when the user clicks Update."""

    def result(status: str, message: str, version: str = current_version, warnings: list[str] | None = None):
        return {"status": status, "version": version, "message": message, "warnings": warnings or []}

    if (root / ".git").exists():
        return result("failed", "This copy is a git checkout. Update it with git pull instead.")
    if _update_lock.locked():
        return result("busy", "An update is already running.")

    async with _update_lock:
        if restart_pending(root):
            return result("updated", RESTART_MESSAGE, version_on_disk(root) or current_version)
        release, err = await _fetch_latest_release(current_version)
        if err or not release:
            return result("failed", err or "Could not check for updates.")
        if not is_newer_version(release["version"], current_version):
            return result("up_to_date", "Already up to date.")
        try:
            zip_bytes = await _download_zipball(release["asset_url"], current_version)
            changed = await asyncio.to_thread(_extract_and_apply_zip, zip_bytes, root)
            warnings = await asyncio.to_thread(_post_update_steps, root, changed)
        except _DownloadNotFoundError:
            return result("failed", "The new release has no Windows package yet. Try again in a few minutes.")
        except Exception as exc:
            return result("failed", str(exc) or "Update failed.")
        version = version_on_disk(root) or release["version"]
        return result("updated", f"Updated to v{version}. {RESTART_MESSAGE}", version, warnings)
