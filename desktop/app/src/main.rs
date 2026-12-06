#![windows_subsystem = "windows"]

use std::net::{SocketAddr, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::WindowBuilder;
use wry::{WebContext, WebViewBuilder};

const BACKEND_ADDR: &str = "127.0.0.1:8090";
const TARGET_URL: &str = "http://127.0.0.1:8090/desktop/";
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone)]
enum UserEvent {
    BackendReady,
    BackendTimeout(String),
    WinDrag,
    WinMin,
    WinMax,
    WinClose,
}

fn is_backend_reachable() -> bool {
    let Ok(addr) = BACKEND_ADDR.parse::<SocketAddr>() else {
        return false;
    };
    TcpStream::connect_timeout(&addr, Duration::from_millis(350)).is_ok()
}

fn is_legacy_backend_running() -> bool {
    use std::io::{Read, Write};
    let Ok(addr) = BACKEND_ADDR.parse::<SocketAddr>() else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(700)));
    let _ = stream.write_all(b"GET /desktop/snow.js HTTP/1.1\r\nHost: 127.0.0.1:8090\r\nConnection: close\r\n\r\n");
    let mut buf = [0u8; 64];
    if let Ok(n) = stream.read(&mut buf) {
        let head = String::from_utf8_lossy(&buf[..n]);
        return head.contains(" 404 ");
    }
    false
}

fn kill_legacy_bot() {
    let _ = Command::new("powershell")
        .args([
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like '*antigravity-tg-bot*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
        ])
        .creation_flags(CREATE_NO_WINDOW)
        .status();
}

fn has_bot_layout(dir: &Path) -> bool {
    dir.join(".venv").join("Scripts").join("pythonw.exe").is_file()
        && dir.join("src").join("main.py").is_file()
}

fn find_project_root() -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            candidates.push(parent.to_path_buf());
        }
    }

    for start in candidates {
        let mut cur: Option<&Path> = Some(start.as_path());
        for _ in 0..6 {
            if let Some(dir) = cur {
                if has_bot_layout(dir) {
                    return Some(dir.to_path_buf());
                }
                cur = dir.parent();
            } else {
                break;
            }
        }
    }

    let fallback = PathBuf::from(r"H:\Projects\бот управление пк");
    if has_bot_layout(&fallback) {
        return Some(fallback);
    }
    None
}

fn find_local_ui_html(project_root: Option<&Path>) -> Option<PathBuf> {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(exe_dir) = exe.parent() {
            let direct = exe_dir.join("ui").join("index.html");
            if direct.is_file() {
                return Some(direct);
            }
            let nested = exe_dir.join("desktop").join("ui").join("index.html");
            if nested.is_file() {
                return Some(nested);
            }
        }
    }
    if let Some(root) = project_root {
        let repo_ui = root.join("desktop").join("ui").join("index.html");
        if repo_ui.is_file() {
            return Some(repo_ui);
        }
    }
    None
}

fn try_start_backend(project_root: &Path) -> Result<(), String> {
    let pythonw = project_root.join(".venv").join("Scripts").join("pythonw.exe");
    let main_py = project_root.join("src").join("main.py");
    Command::new(&pythonw)
        .arg(&main_py)
        .current_dir(project_root)
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("Не удалось запустить pythonw.exe: {e}"))
}

fn splash_html(title: &str, detail: &str, show_retry: bool) -> String {
    let retry_block = if show_retry {
        format!(
            r#"<button class="btn" onclick="window.location.href='{TARGET_URL}'">Повторить подключение</button>"#
        )
    } else {
        r#"<div class="spinner" aria-hidden="true"></div>"#.to_string()
    };

    format!(
        r#"<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PC Bot Controller</title>
<style>
  :root {{
    color-scheme: dark light;
    --bg: #0f1115;
    --card: #171a21;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #3b82f6;
    --border: rgba(255,255,255,0.08);
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --bg: #eef2f6;
      --card: #f8fafc;
      --text: #0f172a;
      --muted: #475569;
      --accent: #2563eb;
      --border: rgba(15,23,42,0.08);
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    min-height: 100vh;
    display: grid;
    place-items: center;
    background: var(--bg);
    color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    user-select: none;
    -webkit-user-select: none;
    border-radius: 26px;
    overflow: hidden;
  }}
  .splash-topbar {{
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    height: 48px;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 8px;
    padding: 0 14px;
    z-index: 10;
  }}
  .win-btn {{
    width: 34px;
    height: 34px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    font-size: 14px;
  }}
  .win-btn:hover {{ opacity: 0.85; }}
  .win-btn-close:hover {{ background: #ef4444; color: #fff; border-color: #ef4444; }}
  .card {{
    width: min(460px, 90vw);
    padding: 32px;
    border-radius: 20px;
    background: var(--card);
    border: 1px solid var(--border);
    box-shadow: 0 20px 50px rgba(0,0,0,0.28);
    text-align: center;
  }}
  h1 {{
    margin: 0 0 10px;
    font-size: 20px;
    font-weight: 600;
  }}
  p {{
    margin: 0 0 22px;
    font-size: 14px;
    line-height: 1.5;
    color: var(--muted);
  }}
  .spinner {{
    width: 32px;
    height: 32px;
    margin: 0 auto;
    border: 3px solid var(--border);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }}
  .btn {{
    appearance: none;
    border: 0;
    border-radius: 12px;
    padding: 10px 18px;
    font-size: 14px;
    font-weight: 600;
    color: #fff;
    background: var(--accent);
    cursor: pointer;
  }}
  @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
</style>
</head>
<body>
  <div class="splash-topbar" id="splash-topbar">
    <button type="button" class="win-btn" id="sp-min" title="Свернуть">—</button>
    <button type="button" class="win-btn" id="sp-max" title="На весь экран">▢</button>
    <button type="button" class="win-btn win-btn-close" id="sp-close" title="Закрыть">✕</button>
  </div>
  <main class="card">
    <h1>{title}</h1>
    <p>{detail}</p>
    {retry_block}
  </main>
  <script>
    (function () {{
      var send = function (c) {{ if (window.ipc) window.ipc.postMessage(c); }};
      document.getElementById('sp-min').onclick = function () {{ send('win_min'); }};
      document.getElementById('sp-max').onclick = function () {{ send('win_max'); }};
      document.getElementById('sp-close').onclick = function () {{ send('win_close'); }};
      document.getElementById('splash-topbar').addEventListener('mousedown', function (e) {{
        if (e.button !== 0 || e.target.closest('button')) return;
        send('win_drag');
      }});
    }})();
  </script>
</body>
</html>"#
    )
}

fn webview_data_dir() -> Option<PathBuf> {
    std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .map(|p| p.join("PCBotController").join("WebView2"))
}

#[cfg(target_os = "windows")]
fn apply_rounded_corners(window: &tao::window::Window) {
    use tao::platform::windows::WindowExtWindows;
    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmSetWindowAttribute(
            hwnd: isize,
            dwAttribute: u32,
            pvAttribute: *const u32,
            cbAttribute: u32,
        ) -> i32;
    }
    const DWMWA_WINDOW_CORNER_PREFERENCE: u32 = 33;
    const DWMWCP_ROUND: u32 = 2;
    let hwnd = window.hwnd() as isize;
    let pref = DWMWCP_ROUND;
    unsafe {
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            &pref as *const u32,
            std::mem::size_of::<u32>() as u32,
        );
    }
}

fn main() {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let ipc_proxy = proxy.clone();

    let window = WindowBuilder::new()
        .with_title("PC Bot Controller")
        .with_inner_size(LogicalSize::new(1280.0, 820.0))
        .with_min_inner_size(LogicalSize::new(960.0, 640.0))
        .with_decorations(false)
        .with_resizable(true)
        .with_theme(None)
        .build(&event_loop)
        .expect("Failed to create native window");

    #[cfg(target_os = "windows")]
    apply_rounded_corners(&window);

    #[cfg(target_os = "windows")]
    let hwnd_raw: isize = {
        use tao::platform::windows::WindowExtWindows;
        #[link(name = "user32")]
        extern "system" {
            fn GetWindowLongW(hwnd: isize, index: i32) -> i32;
            fn SetWindowLongW(hwnd: isize, index: i32, new_long: i32) -> i32;
        }
        const GWL_STYLE: i32 = -16;
        const WS_MINIMIZEBOX: i32 = 0x0002_0000;
        const WS_MAXIMIZEBOX: i32 = 0x0001_0000;
        const WS_SYSMENU: i32 = 0x0008_0000;
        let h = window.hwnd() as isize;
        unsafe {
            let st = GetWindowLongW(h, GWL_STYLE);
            SetWindowLongW(h, GWL_STYLE, st | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU);
        }
        h
    };

    let project_root = find_project_root();
    let local_ui = find_local_ui_html(project_root.as_deref());
    let mut backend_up = is_backend_reachable();
    if backend_up && is_legacy_backend_running() {
        kill_legacy_bot();
        std::thread::sleep(Duration::from_millis(450));
        backend_up = is_backend_reachable();
    }

    let mut web_context = WebContext::new(webview_data_dir());
    let mut builder = WebViewBuilder::new_with_web_context(&mut web_context);

    if backend_up {
        builder = builder.with_url(TARGET_URL);
    } else {
        let initial_html = splash_html(
            "Запуск локального сервера…",
            "Проверяем доступность бэкенда на 127.0.0.1:8090 и запускаем бот.",
            false,
        );
        builder = builder.with_html(initial_html);

        let root_clone = project_root.clone();
        std::thread::spawn(move || {
            let mut start_error: Option<String> = None;
            if let Some(root) = root_clone.as_deref() {
                if let Err(err) = try_start_backend(root) {
                    start_error = Some(err);
                }
            } else {
                start_error = Some("Не найден каталог проекта с .venv\\Scripts\\pythonw.exe и src\\main.py.".to_string());
            }

            if let Some(err) = start_error {
                let _ = proxy.send_event(UserEvent::BackendTimeout(err));
                return;
            }

            let deadline = Instant::now() + Duration::from_secs(12);
            while Instant::now() < deadline {
                if is_backend_reachable() {
                    let _ = proxy.send_event(UserEvent::BackendReady);
                    return;
                }
                std::thread::sleep(Duration::from_millis(250));
            }

            let _ = proxy.send_event(UserEvent::BackendTimeout(
                "Сервер 127.0.0.1:8090 не ответил за 12 секунд. Проверьте .env и logs\\bot.log.".to_string(),
            ));
        });
    }

    let webview = builder
        .with_ipc_handler(move |req| {
            let cmd = req.body().as_str();
            #[cfg(target_os = "windows")]
            {
                #[link(name = "user32")]
                extern "system" {
                    fn ReleaseCapture() -> i32;
                    fn SendMessageW(hwnd: isize, msg: u32, wparam: usize, lparam: isize) -> isize;
                    fn ShowWindow(hwnd: isize, cmd_show: i32) -> i32;
                    fn IsZoomed(hwnd: isize) -> i32;
                }
                match cmd {
                    "win_drag" => unsafe {
                        ReleaseCapture();
                        SendMessageW(hwnd_raw, 0x00A1, 2, 0);
                    },
                    "win_min" => unsafe {
                        ShowWindow(hwnd_raw, 6);
                    },
                    "win_max" => unsafe {
                        let sw = if IsZoomed(hwnd_raw) != 0 { 9 } else { 3 };
                        ShowWindow(hwnd_raw, sw);
                    },
                    "win_close" => {
                        unsafe { ShowWindow(hwnd_raw, 0); }
                        std::process::exit(0);
                    },
                    _ => {}
                }
                return;
            }
            #[cfg(not(target_os = "windows"))]
            match cmd {
                "win_drag" => { let _ = ipc_proxy.send_event(UserEvent::WinDrag); }
                "win_min" => { let _ = ipc_proxy.send_event(UserEvent::WinMin); }
                "win_max" => { let _ = ipc_proxy.send_event(UserEvent::WinMax); }
                "win_close" => { let _ = ipc_proxy.send_event(UserEvent::WinClose); }
                _ => {}
            }
        })
        .build(&window)
        .expect("Failed to initialize WebView2");

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;

        match event {
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => {
                *control_flow = ControlFlow::Exit;
            }
            Event::UserEvent(UserEvent::WinDrag) => {
                #[cfg(target_os = "windows")]
                {
                    use tao::platform::windows::WindowExtWindows;
                    #[link(name = "user32")]
                    extern "system" {
                        fn ReleaseCapture() -> i32;
                        fn SendMessageW(hwnd: isize, msg: u32, wparam: usize, lparam: isize) -> isize;
                    }
                    let hwnd = window.hwnd() as isize;
                    unsafe {
                        ReleaseCapture();
                        SendMessageW(hwnd, 0x00A1, 2, 0);
                    }
                }
                #[cfg(not(target_os = "windows"))]
                {
                    let _ = window.drag_window();
                }
            }
            Event::UserEvent(UserEvent::WinMin) => {
                #[cfg(target_os = "windows")]
                {
                    use tao::platform::windows::WindowExtWindows;
                    #[link(name = "user32")]
                    extern "system" {
                        fn ShowWindow(hwnd: isize, cmd_show: i32) -> i32;
                    }
                    unsafe {
                        ShowWindow(window.hwnd() as isize, 6); // SW_MINIMIZE
                    }
                }
                #[cfg(not(target_os = "windows"))]
                window.set_minimized(true);
            }
            Event::UserEvent(UserEvent::WinMax) => {
                #[cfg(target_os = "windows")]
                {
                    use tao::platform::windows::WindowExtWindows;
                    #[link(name = "user32")]
                    extern "system" {
                        fn IsZoomed(hwnd: isize) -> i32;
                        fn ShowWindow(hwnd: isize, cmd_show: i32) -> i32;
                    }
                    let hwnd = window.hwnd() as isize;
                    unsafe {
                        let cmd = if IsZoomed(hwnd) != 0 { 9 } else { 3 }; // SW_RESTORE : SW_MAXIMIZE
                        ShowWindow(hwnd, cmd);
                    }
                }
                #[cfg(not(target_os = "windows"))]
                window.set_maximized(!window.is_maximized());
            }
            Event::UserEvent(UserEvent::WinClose) => {
                let _ = window.set_visible(false);
                *control_flow = ControlFlow::Exit;
                std::process::exit(0);
            }
            Event::UserEvent(UserEvent::BackendReady) => {
                let _ = webview.load_url(TARGET_URL);
            }
            Event::UserEvent(UserEvent::BackendTimeout(reason)) => {
                if let Some(ui_path) = local_ui.as_ref() {
                    let file_url = format!("file:///{}", ui_path.to_string_lossy().replace('\\', "/"));
                    let _ = webview.load_url(&file_url);
                } else {
                    let html = splash_html("Бэкенд недоступен", &reason, true);
                    let _ = webview.load_html(&html);
                }
            }
            _ => {}
        }
    });
}
