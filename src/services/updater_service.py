"""
Сервис авто-обновления PC Bot Controller через GitHub Releases.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, Optional, Tuple
import urllib.error
import urllib.request

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_STATE_FILE = _PROJECT_ROOT / "data" / "bot_state.json"
APP_VERSION = "1.3.2"
FIXED_GITHUB_REPO = "kotpers67-spec/pc-bot-controller"


def get_current_version() -> str:
    pyproject = _PROJECT_ROOT / "pyproject.toml"
    if pyproject.is_file():
        try:
            txt = pyproject.read_text(encoding="utf-8")
            m = re.search(r'^\s*version\s*=\s*"([^"]+)"', txt, re.MULTILINE)
            if m:
                return m.group(1).strip()
        except Exception:
            pass
    return APP_VERSION


def _parse_ver(v: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def _read_repo_from_env() -> str:
    return FIXED_GITHUB_REPO


def check_for_updates(repo: Optional[str] = None) -> Dict[str, Any]:
    current = get_current_version()
    target_repo = (repo or _read_repo_from_env()).strip().strip("/")
    if not target_repo or "/" not in target_repo:
        return {
            "success": False,
            "current_version": current,
            "repo": target_repo,
            "update_available": False,
            "error": "Не указан GitHub-репозиторий (формат: username/repo). Укажите его в поле «GitHub репозиторий».",
        }

    url = f"https://api.github.com/repos/{target_repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "PCBotController-Updater/1.1",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "success": False,
                "current_version": current,
                "repo": target_repo,
                "update_available": False,
                "error": f"В репозитории {target_repo} пока нет опубликованных релизов (Releases).",
            }
        return {
            "success": False,
            "current_version": current,
            "repo": target_repo,
            "update_available": False,
            "error": f"GitHub вернул ошибку HTTP {exc.code}.",
        }
    except Exception as exc:
        return {
            "success": False,
            "current_version": current,
            "repo": target_repo,
            "update_available": False,
            "error": f"Не удалось подключиться к GitHub: {exc}",
        }

    tag = str(data.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV") or "0.0.0"
    assets = data.get("assets") or []

    setup_url = None
    zip_url = None
    for a in assets:
        name = str(a.get("name") or "").lower()
        dl = a.get("browser_download_url")
        if not dl:
            continue
        if name.endswith(".exe") and "setup" in name:
            setup_url = dl
        elif name.endswith(".zip"):
            zip_url = dl

    is_newer = _parse_ver(latest_ver) > _parse_ver(current)
    return {
        "success": True,
        "current_version": current,
        "latest_version": latest_ver,
        "tag_name": tag,
        "repo": target_repo,
        "update_available": is_newer,
        "release_name": data.get("name") or tag,
        "notes": (data.get("body") or "")[:1200],
        "published_at": data.get("published_at") or "",
        "html_url": data.get("html_url") or "",
        "setup_url": setup_url,
        "zip_url": zip_url,
    }


def is_auto_update_enabled() -> bool:
    if _STATE_FILE.is_file():
        try:
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "auto_update_check" in data:
                return bool(data["auto_update_check"])
        except Exception:
            pass
    env_file = _PROJECT_ROOT / ".env"
    if env_file.is_file():
        try:
            for ln in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.strip().startswith("AUTO_UPDATE_CHECK="):
                    val = ln.split("=", 1)[1].strip().lower()
                    return val in ("1", "true", "yes", "on")
        except Exception:
            pass
    return True


def set_auto_update_enabled(enabled: bool) -> bool:
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state: Dict[str, Any] = {}
    if _STATE_FILE.is_file():
        try:
            loaded = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state = loaded
        except Exception:
            pass
    state["auto_update_check"] = bool(enabled)
    tmp = _STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_STATE_FILE)
    return bool(enabled)


def list_releases(repo: Optional[str] = None) -> Dict[str, Any]:
    current = get_current_version()
    target_repo = (repo or _read_repo_from_env()).strip().strip("/")
    if not target_repo or "/" not in target_repo:
        return {"success": False, "current_version": current, "releases": [], "error": "Не указан GitHub репозиторий."}

    url = f"https://api.github.com/repos/{target_repo}/releases?per_page=25"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "PCBotController-Updater/1.1",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            items = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"success": False, "current_version": current, "releases": [], "error": f"GitHub вернул ошибку HTTP {exc.code}."}
    except Exception as exc:
        return {"success": False, "current_version": current, "releases": [], "error": f"Ошибка подключения к GitHub: {exc}"}

    releases = []
    for data in (items if isinstance(items, list) else []):
        if data.get("draft"):
            continue
        tag = str(data.get("tag_name") or "").strip()
        ver = tag.lstrip("vV") or "0.0.0"
        setup_url = None
        for a in (data.get("assets") or []):
            name = str(a.get("name") or "").lower()
            if name.endswith(".exe") and "setup" in name and a.get("browser_download_url"):
                setup_url = a.get("browser_download_url")
                break
        if setup_url:
            ver_tuple = _parse_ver(ver)
            cur_tuple = _parse_ver(current)
            releases.append({
                "tag_name": tag,
                "version": ver,
                "name": data.get("name") or tag,
                "body": (data.get("body") or "").strip(),
                "html_url": data.get("html_url") or "",
                "published_at": data.get("published_at") or "",
                "prerelease": bool(data.get("prerelease")),
                "is_older": ver_tuple < cur_tuple,
                "is_newer": ver_tuple > cur_tuple,
                "setup_url": setup_url,
            })

    return {
        "success": True,
        "current_version": current,
        "repo": target_repo,
        "auto_check": is_auto_update_enabled(),
        "releases": releases,
    }


def apply_update(repo: Optional[str] = None, tag_name: Optional[str] = None) -> Dict[str, Any]:
    setup_url = None
    target_ver = None
    if tag_name:
        rel_data = list_releases(repo=repo)
        if not rel_data.get("success"):
            return rel_data
        for rel in rel_data.get("releases", []):
            if rel.get("tag_name") == tag_name:
                setup_url = rel.get("setup_url")
                target_ver = rel.get("version")
                break
        if not setup_url:
            return {"success": False, "error": f"В релизе {tag_name} не найден Setup-PCBotController.exe."}
    else:
        info = check_for_updates(repo=repo)
        if not info.get("success"):
            return info
        setup_url = info.get("setup_url")
        target_ver = info.get("latest_version")
        if not setup_url:
            return {"success": False, "error": "В последнем релизе на GitHub не найден файл Setup-PCBotController.exe."}

    upd_dir = Path(tempfile.gettempdir()) / "PCBotController-Update"
    upd_dir.mkdir(parents=True, exist_ok=True)
    setup_path = upd_dir / "Setup-PCBotController.exe"

    try:
        req = urllib.request.Request(setup_url, headers={"User-Agent": "PCBotController-Updater/1.1"})
        with urllib.request.urlopen(req, timeout=90) as resp, open(setup_path, "wb") as out:
            shutil.copyfileobj(resp, out)
    except Exception as exc:
        return {"success": False, "error": f"Ошибка скачивания обновления с GitHub: {exc}"}

    if not setup_path.is_file() or setup_path.stat().st_size < 500_000:
        return {"success": False, "error": "Скачанный установщик повреждён или слишком мал."}

    try:
        subprocess.Popen(
            [str(setup_path), "/SILENT", f"/DIR={_PROJECT_ROOT}"],
            cwd=str(upd_dir),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except Exception as exc:
        return {"success": False, "error": f"Не удалось запустить тихое обновление: {exc}"}

    return {
        "success": True,
        "version": target_ver,
        "message": f"Версия v{target_ver} скачана и запущена! Файлы обновятся автоматически.",
    }
