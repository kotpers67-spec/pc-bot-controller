\
\
\
\
\
from __future__ import annotations
import logging
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
import psutil
logger = logging.getLogger(__name__)
try:
    import winreg
except ImportError:                    
    winreg = None                
_CACHE_TTL_SEC = 300.0
_apps_cache: List[Dict[str, str]] = []
_apps_cache_ts: float = 0.0
_IGNORED_NAME_MARKERS = (
    "uninstall",
    "удалить",
    "деинсталл",
    "readme",
    "help",
    "manual",
    "website",
    "documentation",
    "license",
)
_IGNORED_EXE_PREFIXES = ("unins", "setup", "install", "crashpad", "update", "helper", "redist")
def _is_ignored_name(name: str) -> bool:
    low = name.strip().lower()
    if not low:
        return True
    return any(m in low for m in _IGNORED_NAME_MARKERS)
def _scan_start_menu() -> List[Dict[str, str]]:
    results: List[Dict[str, str]] = []
    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for item in root.rglob("*.lnk"):
                stem = item.stem
                if _is_ignored_name(stem):
                    continue
                results.append({"name": stem, "path": str(item), "source": "start_menu"})
        except Exception as exc:
            logger.debug("Start menu scan error in %s: %s", root, exc)
    return results
def _clean_icon_or_exe_path(raw: str) -> Optional[Path]:
    if not raw:
        return None
    s = raw.strip().strip('"')
    if "," in s:
        s = s.split(",", 1)[0].strip().strip('"')
    p = Path(os.path.expandvars(s))
    if p.is_file() and p.suffix.lower() in (".exe", ".lnk", ".bat", ".cmd"):
        return p
    return None
def _scan_registry_uninstall() -> List[Dict[str, str]]:
    if winreg is None:
        return []
    results: List[Dict[str, str]] = []
    reg_paths = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name_sub = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name_sub) as app_key:
                            try:
                                disp_name, _ = winreg.QueryValueEx(app_key, "DisplayName")
                            except OSError:
                                continue
                            disp_name = str(disp_name).strip()
                            if _is_ignored_name(disp_name):
                                continue
                            exe_path: Optional[Path] = None
                            for val_name in ("DisplayIcon", "InstallLocation"):
                                try:
                                    raw_val, _ = winreg.QueryValueEx(app_key, val_name)
                                    raw_str = str(raw_val).strip().strip('"')
                                    if val_name == "DisplayIcon":
                                        exe_path = _clean_icon_or_exe_path(raw_str)
                                    elif raw_str:
                                        loc = Path(os.path.expandvars(raw_str))
                                        if loc.is_dir():
                                            exes = [
                                                e
                                                for e in loc.glob("*.exe")
                                                if not e.stem.lower().startswith(_IGNORED_EXE_PREFIXES)
                                            ]
                                            if exes:
                                                exes.sort(
                                                    key=lambda e: (
                                                        0 if e.stem.lower() in disp_name.lower() else 1,
                                                        len(e.name),
                                                    )
                                                )
                                                exe_path = exes[0]
                                    if exe_path:
                                        break
                                except OSError:
                                    continue
                            if exe_path and exe_path.is_file():
                                results.append(
                                    {
                                        "name": disp_name,
                                        "path": str(exe_path),
                                        "source": "registry",
                                    }
                                )
                    except OSError:
                        continue
        except OSError:
            continue
    return results
def _scan_standard_dirs() -> List[Dict[str, str]]:
    results: List[Dict[str, str]] = []
    candidate_roots = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
        Path(r"C:\Program Files"),
        Path(r"C:\Program Files (x86)"),
        Path(r"H:\Tools"),
        Path(r"H:\Programs"),
        Path(r"I:\Tools"),
    ]
    for root in candidate_roots:
        if not root.is_dir():
            continue
        try:
            for sub in root.iterdir():
                if not sub.is_dir():
                    continue
                try:
                    for exe in sub.glob("*.exe"):
                        stem_low = exe.stem.lower()
                        if stem_low.startswith(_IGNORED_EXE_PREFIXES):
                            continue
                        results.append(
                            {
                                "name": exe.stem,
                                "path": str(exe),
                                "source": "program_dir",
                            }
                        )
                except OSError:
                    continue
        except OSError:
            continue
    return results
def discover_installed_apps(force_refresh: bool = False) -> List[Dict[str, str]]:
    global _apps_cache, _apps_cache_ts
    now = time.time()
    if not force_refresh and _apps_cache and (now - _apps_cache_ts) < _CACHE_TTL_SEC:
        return list(_apps_cache)
    combined: List[Dict[str, str]] = []
    combined.extend(_scan_start_menu())
    combined.extend(_scan_registry_uninstall())
    combined.extend(_scan_standard_dirs())
    dedup: Dict[str, Dict[str, str]] = {}
    for entry in combined:
        key = entry["name"].strip().lower()
        if not key:
            continue
        if key not in dedup:
            dedup[key] = entry
        elif dedup[key]["source"] != "start_menu" and entry["source"] == "start_menu":
            dedup[key] = entry
    items = sorted(dedup.values(), key=lambda x: x["name"].lower())
    _apps_cache = items
    _apps_cache_ts = now
    return list(items)
def find_executable(
    exe_names: Sequence[str],
    extra_candidates: Optional[Sequence[Path]] = None,
) -> Optional[Path]:
\
\
\
    if extra_candidates:
        for cand in extra_candidates:
            if cand and cand.is_file():
                return cand
    for name in exe_names:
        w = shutil.which(name)
        if w:
            return Path(w)
    name_lows = [Path(n).stem.lower() for n in exe_names]
    for app in discover_installed_apps():
        app_path = Path(app["path"])
        app_name_low = app["name"].lower()
        stem_low = app_path.stem.lower()
        if any(nl == stem_low or nl in app_name_low for nl in name_lows):
            if app_path.is_file():
                return app_path
    return None
def _is_process_running(exe_stem_lower: str) -> bool:
    for proc in psutil.process_iter(["name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if exe_stem_lower in pname:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False
def discover_core_tools(force_refresh: bool = False) -> Dict[str, Any]:
    if force_refresh:
        discover_installed_apps(force_refresh=True)
    from src.core.discovery import AntigravityDiscovery
    from src.core.opencode_process_manager import OpenCodeProcessManager
    from src.services.openrgb_service import find_openrgb_cli
    ag_path = AntigravityDiscovery.find_antigravity_executable()
    oc_path = OpenCodeProcessManager().resolve_exe_path()
    rgb_path = find_openrgb_cli()
    return {
        "antigravity": {
            "name": "Antigravity",
            "installed": bool(ag_path),
            "path": str(ag_path) if ag_path else None,
            "running": _is_process_running("antigravity"),
        },
        "opencode": {
            "name": "OpenCode",
            "installed": bool(oc_path),
            "path": str(oc_path) if oc_path else None,
            "running": _is_process_running("opencode"),
        },
        "openrgb": {
            "name": "OpenRGB",
            "installed": bool(rgb_path),
            "path": str(rgb_path) if rgb_path else None,
            "running": _is_process_running("openrgb"),
        },
    }
def search_apps(query: str = "", limit: int = 40, force_refresh: bool = False) -> List[Dict[str, str]]:
    apps = discover_installed_apps(force_refresh=force_refresh)
    q = (query or "").strip().lower()
    if not q:
        return apps[:limit]
    exact = [a for a in apps if a["name"].lower() == q]
    prefix = [a for a in apps if a["name"].lower().startswith(q) and a not in exact]
    contains = [
        a
        for a in apps
        if (q in a["name"].lower() or q in a["path"].lower())
        and a not in exact
        and a not in prefix
    ]
    return (exact + prefix + contains)[:limit]
def launch_app(target: str, args: str = "") -> Dict[str, Any]:
\
\
    raw_target = (target or "").strip().strip('"')
    if not raw_target:
        return {"success": False, "error": "Укажите название или путь к программе."}
    resolved_name = raw_target
    resolved_path: Optional[Path] = None
    direct = Path(os.path.expandvars(raw_target))
    if direct.is_file():
        resolved_path = direct
        resolved_name = direct.stem
    else:
        which_path = shutil.which(raw_target) or shutil.which(f"{raw_target}.exe")
        if which_path:
            resolved_path = Path(which_path)
            resolved_name = resolved_path.stem
        else:
            matches = search_apps(raw_target, limit=5)
            if matches:
                resolved_path = Path(matches[0]["path"])
                resolved_name = matches[0]["name"]
    if not resolved_path or not resolved_path.exists():
        return {"success": False, "error": f"Программа «{raw_target}» не найдена на ПК."}
    arg_list = shlex.split(args, posix=False) if args and args.strip() else []
    try:
        if resolved_path.suffix.lower() in (".lnk", ".url") or not arg_list and hasattr(os, "startfile"):
            if hasattr(os, "startfile"):
                if arg_list:
                    os.startfile(str(resolved_path), arguments=" ".join(arg_list))
                else:
                    os.startfile(str(resolved_path))
                return {
                    "success": True,
                    "name": resolved_name,
                    "path": str(resolved_path),
                    "message": f"Запущено: {resolved_name}",
                }
        proc = subprocess.Popen(
            [str(resolved_path), *arg_list],
            cwd=str(resolved_path.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200),
            close_fds=True,
        )
        return {
            "success": True,
            "name": resolved_name,
            "path": str(resolved_path),
            "pid": proc.pid,
            "message": f"Запущено: {resolved_name} (PID {proc.pid})",
        }
    except Exception as exc:
        logger.error("Failed to launch %s: %s", resolved_path, exc)
        return {"success": False, "error": f"Ошибка запуска {resolved_name}: {exc}"}
