"""
Simulated Windows 11 Blue Screen of Death (BSOD) service.
Renders an authentic fullscreen BSOD screen using Tkinter in a standalone subprocess.
Includes animated percentage progression, vector QR code rendering, and emergency Esc exit.
"""

from __future__ import annotations

import os
from pathlib import Path
import random
import subprocess
import sys
import tkinter as tk
from typing import Optional

# Ensure project root is available on sys.path when executed directly
_project_root = str(Path(__file__).resolve().parent.parent)
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

import psutil

try:
    from services.desktop_utils import ensure_interactive_desktop
except ImportError:
    from desktop_utils import ensure_interactive_desktop

# Visual Constants matching Windows 11 BSOD
BSOD_BG = "#0078D7"
BSOD_FG = "#FFFFFF"
STOP_CODE = "WHEA_UNCORRECTABLE_ERROR"
SUPPORT_URL = "https://www.windows.com/stopcode"

_bsod_process: Optional[subprocess.Popen] = None


def _draw_qr_code(canvas: tk.Canvas, size: int = 110) -> None:
    """
    Renders an authentic vector QR code pattern directly onto a Tkinter Canvas.
    Eliminates external image dependencies while retaining 1:1 Windows 11 aesthetics.
    """
    grid_size = 21  # Standard Version 1 QR code matrix (21x21 modules)
    cell_size = size / grid_size

    canvas.create_rectangle(0, 0, size, size, fill="#FFFFFF", outline="")

    # Matrix template: 1 = black module, 0 = white module
    matrix = [[0] * grid_size for _ in range(grid_size)]

    def place_finder(start_r: int, start_c: int) -> None:
        for r in range(7):
            for c in range(7):
                if r in (0, 6) or c in (0, 6):
                    matrix[start_r + r][start_c + c] = 1
                elif 2 <= r <= 4 and 2 <= c <= 4:
                    matrix[start_r + r][start_c + c] = 1

    place_finder(0, 0)
    place_finder(0, 14)
    place_finder(14, 0)

    # Timing lines
    for i in range(8, 13):
        if i % 2 == 0:
            matrix[6][i] = 1
            matrix[i][6] = 1

    # Deterministic pseudo-random payload pattern for realistic appearance
    random_gen = random.Random(42)
    for r in range(grid_size):
        for c in range(grid_size):
            if matrix[r][c] == 0:
                if (r < 8 and c < 8) or (r < 8 and c >= 13) or (r >= 13 and c < 8):
                    continue
                if random_gen.random() > 0.52:
                    matrix[r][c] = 1

    # Draw modules on canvas
    for r in range(grid_size):
        for c in range(grid_size):
            if matrix[r][c] == 1:
                x1 = c * cell_size
                y1 = r * cell_size
                x2 = x1 + cell_size
                y2 = y1 + cell_size
                canvas.create_rectangle(x1, y1, x2, y2, fill=BSOD_BG, outline="")


def run_bsod_gui() -> None:
    """
    Creates and runs the fullscreen Tkinter Windows 11 BSOD window.
    Binds the Escape key for immediate emergency termination.
    """
    ensure_interactive_desktop()
    root = tk.Tk()
    root.title("System Error")
    root.configure(bg=BSOD_BG)
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.config(cursor="none")
    root.lift()
    root.focus_force()

    # Safety bindings: Esc immediately exits
    def emergency_exit(_event: Optional[tk.Event] = None) -> None:
        root.destroy()
        sys.exit(0)

    root.bind("<Escape>", emergency_exit)
    root.bind("<Control-c>", emergency_exit)

    # Layout container with authentic Windows 11 margins
    content_frame = tk.Frame(root, bg=BSOD_BG)
    content_frame.pack(side="top", anchor="nw", padx=120, pady=90)

    # Sad Emoticon :(
    emoticon_label = tk.Label(
        content_frame,
        text=":(",
        font=("Segoe UI", 110, "normal"),
        bg=BSOD_BG,
        fg=BSOD_FG,
    )
    emoticon_label.pack(anchor="w")

    # Primary error message
    error_text = (
        "Your device ran into a problem and needs to restart. We're just\n"
        "collecting some error info, and then we'll restart for you."
    )
    message_label = tk.Label(
        content_frame,
        text=error_text,
        font=("Segoe UI", 24, "normal"),
        bg=BSOD_BG,
        fg=BSOD_FG,
        justify="left",
    )
    message_label.pack(anchor="w", pady=(30, 20))

    # Animated progress counter
    percent_var = tk.StringVar(value="0% complete")
    percent_label = tk.Label(
        content_frame,
        textvariable=percent_var,
        font=("Segoe UI", 24, "normal"),
        bg=BSOD_BG,
        fg=BSOD_FG,
    )
    percent_label.pack(anchor="w", pady=(0, 40))

    # Support and QR container
    bottom_frame = tk.Frame(content_frame, bg=BSOD_BG)
    bottom_frame.pack(anchor="w")

    # QR Code Canvas
    qr_canvas = tk.Canvas(
        bottom_frame,
        width=110,
        height=110,
        bg="#FFFFFF",
        highlightthickness=0,
    )
    qr_canvas.pack(side="left", padx=(0, 25))
    _draw_qr_code(qr_canvas, size=110)

    # Support Details Text
    support_text = (
        f"For more information about this issue and possible fixes, visit {SUPPORT_URL}\n\n"
        f"If you call a support person, give them this info:\n"
        f"Stop code: {STOP_CODE}"
    )
    support_label = tk.Label(
        bottom_frame,
        text=support_text,
        font=("Segoe UI", 12, "normal"),
        bg=BSOD_BG,
        fg=BSOD_FG,
        justify="left",
    )
    support_label.pack(side="left", anchor="n")

    # Animated percentage updater
    current_pct = 0

    def update_progress() -> None:
        nonlocal current_pct
        if current_pct < 100:
            step = random.randint(5, 18)
            current_pct = min(100, current_pct + step)
            percent_var.set(f"{current_pct}% complete")
            delay_ms = random.randint(900, 1800)
            root.after(delay_ms, update_progress)

    root.after(1200, update_progress)
    root.update_idletasks()
    root.lift()
    root.attributes("-topmost", True)
    root.focus_force()
    root.mainloop()


def start_bsod() -> bool:
    """
    Launches the fullscreen simulated BSOD window in an isolated subprocess
    on the interactive desktop.

    Returns:
        bool: True if started successfully, False if already running.
    """
    global _bsod_process
    if is_bsod_running():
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
        _bsod_process = subprocess.Popen(
            [python_exe, script_path, "--gui"],
            cwd=_project_root,
            env=env,
        )
    return True


def stop_bsod() -> bool:
    """
    Terminates the simulated BSOD subprocess cleanly.
    Inspects _bsod_process as well as iterating over all system processes
    via psutil to catch any orphaned or detached 'bsod_service.py' or 'System Error' instances.

    Returns:
        bool: True if any process was found and stopped, False otherwise.
    """
    global _bsod_process
    stopped_any = False

    # 1. Остановка отслеживаемого процесса
    if _bsod_process is not None:
        try:
            if _bsod_process.poll() is None:
                _bsod_process.terminate()
                try:
                    _bsod_process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    _bsod_process.kill()
                stopped_any = True
        except Exception:
            pass
        finally:
            _bsod_process = None

    # 2. Поиск окон с заголовком 'System Error' (Windows)
    target_pids_by_window: set[int] = set()
    if sys.platform == "win32":
        try:
            import win32gui
            import win32process

            def enum_window_callback(hwnd, pids_set):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if "System Error" in title:
                        _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
                        pids_set.add(win_pid)
                return True

            win32gui.EnumWindows(enum_window_callback, target_pids_by_window)
        except Exception:
            pass

    # 3. Итерация по процессам psutil
    current_pid = os.getpid()
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            pid = proc.info['pid']
            if pid == current_pid:
                continue

            cmdline = proc.info.get('cmdline') or []
            cmdline_str = " ".join(cmdline).lower()

            is_target = False
            if 'bsod_service.py' in cmdline_str or any('bsod_service.py' in arg.lower() for arg in cmdline):
                is_target = True
            elif pid in target_pids_by_window:
                is_target = True

            if is_target:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except psutil.TimeoutExpired:
                    proc.kill()
                stopped_any = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    return stopped_any


def is_bsod_running() -> bool:
    """Checks whether the BSOD subprocess is currently active."""
    global _bsod_process
    if _bsod_process is not None and _bsod_process.poll() is None:
        return True

    try:
        current_pid = os.getpid()
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                if proc.info['pid'] == current_pid:
                    continue
                cmdline = proc.info.get('cmdline') or []
                cmdline_str = " ".join(cmdline).lower()
                if 'bsod_service.py' in cmdline_str and '--gui' in cmdline_str:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass
    return False


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--gui":
        run_bsod_gui()
    else:
        run_bsod_gui()
