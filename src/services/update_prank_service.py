"""
Simulated Windows 11 Update Screen Service.
Renders an authentic fullscreen Windows Update screen using Tkinter in an isolated subprocess.
Includes:
- Dark background (#000000)
- Animated circular Fluent spinner
- Realistic progress percentage progression (climbing up to 99% and hanging)
- Text: 'Идет работа с обновлениями', 'Не выключайте компьютер'
- Emergency Escape and Alt+F4 exit
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from typing import Optional

_project_root = str(Path(__file__).resolve().parent.parent)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

import psutil

try:
    from services.desktop_utils import ensure_interactive_desktop
except ImportError:
    from desktop_utils import ensure_interactive_desktop

_update_process: Optional[subprocess.Popen] = None


def run_update_gui() -> None:
    """Creates and runs fullscreen Windows 11 Update Tkinter screen."""
    ensure_interactive_desktop()
    root = tk.Tk()
    root.title("Windows Update")
    root.configure(bg="#000000")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.config(cursor="none")
    root.lift()
    root.focus_force()

    w = root.winfo_screenwidth()
    h = root.winfo_screenheight()

    canvas = tk.Canvas(root, width=w, height=h, bg="#000000", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    cx = w // 2
    cy = h // 2 - 50
    radius = 36

    angle = 0
    percent = 15

    def animate_spinner():
        nonlocal angle
        canvas.delete("spinner")
        for i in range(5):
            a = (angle - i * 22) * (math.pi / 180)
            x = cx + radius * math.cos(a)
            y = cy + radius * math.sin(a)
            r = 3.6 - (i * 0.45)
            canvas.create_oval(x - r, y - r, x + r, y + r, fill="#FFFFFF", outline="", tags="spinner")
        angle = (angle + 9) % 360
        root.after(30, animate_spinner)

    def advance_percent():
        nonlocal percent
        if percent < 99:
            # Slower as it approaches 99%
            if percent < 40:
                step = 3
                delay = 2000
            elif percent < 75:
                step = 2
                delay = 3500
            elif percent < 95:
                step = 1
                delay = 5000
            else:
                step = 1
                delay = 9000
            percent = min(99, percent + step)
            canvas.itemconfigure("percent_text", text=f"{percent}% завершено")
            root.after(delay, advance_percent)

    canvas.create_text(
        cx, cy + 100,
        text="Идет работа с обновлениями",
        fill="#FFFFFF",
        font=("Segoe UI", 24),
    )
    canvas.create_text(
        cx, cy + 150,
        text=f"{percent}% завершено",
        fill="#E0E0E0",
        font=("Segoe UI", 18),
        tags="percent_text",
    )
    canvas.create_text(
        cx, cy + 195,
        text="Не выключайте компьютер",
        fill="#888888",
        font=("Segoe UI", 14),
    )

    animate_spinner()
    root.after(2000, advance_percent)

    def on_escape(event=None):
        root.destroy()

    root.bind("<Escape>", on_escape)
    root.bind("<Alt-F4>", on_escape)

    root.update_idletasks()
    root.lift()
    root.attributes("-topmost", True)
    root.focus_force()

    root.mainloop()


def start_fake_update(duration: float = 180.0) -> bool:
    """Launches the fullscreen simulated Windows Update in an isolated subprocess."""
    global _update_process
    if is_fake_update_active():
        return False

    script_path = os.path.abspath(__file__)
    python_exe = sys.executable
    pythonw_candidate = Path(python_exe).parent / "pythonw.exe"
    if pythonw_candidate.exists():
        python_exe = str(pythonw_candidate)

    env = os.environ.copy()
    env["PYTHONPATH"] = _project_root + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")

    launched = False
    if sys.platform == "win32":
        try:
            from services.desktop_utils import launch_process_on_interactive_desktop
            cmd = f'"{python_exe}" "{script_path}" --gui'
            pid = launch_process_on_interactive_desktop(cmd)
            if pid > 0:
                launched = True
        except Exception:
            pass

    if not launched:
        _update_process = subprocess.Popen(
            [python_exe, script_path, "--gui"],
            cwd=_project_root,
            env=env,
        )
    return True


def stop_fake_update() -> bool:
    """Terminates the fake Windows Update subprocess cleanly."""
    global _update_process
    stopped = False

    if _update_process is not None:
        try:
            if _update_process.poll() is None:
                _update_process.terminate()
                try:
                    _update_process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    _update_process.kill()
                stopped = True
        except Exception:
            pass
        finally:
            _update_process = None

    # Search any remaining orphaned processes
    try:
        current_pid = os.getpid()
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if proc.info["pid"] == current_pid:
                    continue
                cmdline = proc.info.get("cmdline") or []
                cmd_str = " ".join(cmdline).lower()
                if "update_prank_service" in cmd_str and "--gui" in cmd_str:
                    proc.terminate()
                    stopped = True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass

    return stopped


def is_fake_update_active() -> bool:
    """Checks whether the fake Windows Update is currently running."""
    global _update_process
    if _update_process is not None and _update_process.poll() is None:
        return True

    try:
        current_pid = os.getpid()
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                if proc.info["pid"] == current_pid:
                    continue
                cmdline = proc.info.get("cmdline") or []
                cmd_str = " ".join(cmdline).lower()
                if "update_prank_service" in cmd_str and "--gui" in cmd_str:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass

    return False


if __name__ == "__main__":
    if "--gui" in sys.argv:
        run_update_gui()
    else:
        print("Use start_fake_update() or run with --gui")
