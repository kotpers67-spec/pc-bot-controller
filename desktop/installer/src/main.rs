#![windows_subsystem = "windows"]

use std::env;
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::thread;
use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::WindowBuilder;
use wry::WebViewBuilder;

const PAYLOAD_ZIP: &[u8] = include_bytes!("../../../release/PCBotController-Portable.zip");
const WEBVIEW2_SETUP: &[u8] = include_bytes!("../assets/MicrosoftEdgeWebview2Setup.exe");
const INSTALLER_HTML: &str = include_str!("../ui/installer.html");
const CREATE_NO_WINDOW: u32 = 0x08000000;

#[derive(Debug)]
enum UserEvent {
    EvalJs(String),
    WinDrag,
    WinMin,
    WinMax,
    Close,
}

fn default_install_dir() -> PathBuf {
    let base = env::var("LOCALAPPDATA").unwrap_or_else(|_| r"C:\Users\Public".to_string());
    PathBuf::from(base).join("Programs").join("PCBotController")
}

fn parse_args() -> (PathBuf, bool) {
    let mut dir = default_install_dir();
    let mut silent = false;
    for arg in env::args().skip(1) {
        if let Some(rest) = arg.strip_prefix("/DIR=").or_else(|| arg.strip_prefix("--dir=")) {
            let clean = rest.trim_matches('"').trim();
            if !clean.is_empty() {
                dir = PathBuf::from(clean);
            }
        } else if arg.eq_ignore_ascii_case("/SILENT") || arg.eq_ignore_ascii_case("--silent") {
            silent = true;
        }
    }
    (dir, silent)
}

fn run_ps(script: &str) -> Result<String, String> {
    let wrapped = format!(
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8; {script}"
    );
    let out = Command::new("powershell")
        .args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", &wrapped])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map_err(|e| format!("Ошибка запуска PowerShell: {e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(if err.is_empty() {
            format!("Код завершения PowerShell: {:?}", out.status.code())
        } else {
            err
        });
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn ensure_webview2_installed() -> Result<(), String> {
    let script = r#"
$r1='HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
$r2='HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
if ((Test-Path $r1) -or (Test-Path $r2)) { Write-Output 'OK'; exit 0 }
Write-Output 'MISSING'
"#;
    let res = run_ps(script)?;
    if res.contains("OK") {
        return Ok(());
    }
    let tmp_wv2 = env::temp_dir().join("MicrosoftEdgeWebview2Setup.exe");
    fs::write(&tmp_wv2, WEBVIEW2_SETUP).map_err(|e| format!("WebView2 write error: {e}"))?;
    let status = Command::new(&tmp_wv2)
        .args(["/silent", "/install"])
        .creation_flags(CREATE_NO_WINDOW)
        .status()
        .map_err(|e| format!("WebView2 install error: {e}"))?;
    let _ = fs::remove_file(&tmp_wv2);
    if !status.success() {
        return Err(format!("WebView2 installer exited with {:?}", status.code()));
    }
    Ok(())
}

fn json_str_field(json: &str, key: &str) -> Option<String> {
    let pat = format!("\"{key}\"");
    let idx = json.find(&pat)?;
    let rest = &json[idx + pat.len()..];
    let colon = rest.find(':')?;
    let after = rest[colon + 1..].trim_start();
    if !after.starts_with('"') {
        return None;
    }
    let mut out = String::new();
    let mut chars = after[1..].chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            if let Some(nxt) = chars.next() {
                match nxt {
                    '\\' => out.push('\\'),
                    '"' => out.push('"'),
                    'n' => out.push('\n'),
                    'r' => out.push('\r'),
                    't' => out.push('\t'),
                    other => out.push(other),
                }
            }
        } else if c == '"' {
            return Some(out);
        } else {
            out.push(c);
        }
    }
    None
}

fn json_bool_field(json: &str, key: &str, default_val: bool) -> bool {
    let pat = format!("\"{key}\"");
    if let Some(idx) = json.find(&pat) {
        let rest = &json[idx + pat.len()..];
        if let Some(colon) = rest.find(':') {
            let after = rest[colon + 1..].trim_start();
            if after.starts_with("true") {
                return true;
            }
            if after.starts_with("false") {
                return false;
            }
        }
    }
    default_val
}

fn js_escape(s: &str) -> String {
    s.replace('\\', "\\\\")
        .replace('\'', "\\'")
        .replace('\n', "\\n")
        .replace('\r', "")
}

fn perform_install<F: Fn(u8, &str)>(
    target_dir: &Path,
    shortcuts: bool,
    autostart: bool,
    deps: bool,
    on_progress: F,
) -> Result<(), String> {
    on_progress(15, "Проверка WebView2 Runtime...");
    ensure_webview2_installed()?;

    on_progress(35, "Распаковка чистых файлов...");
    fs::create_dir_all(target_dir).map_err(|e| format!("Не удалось создать папку: {e}"))?;
    let tmp_zip = env::temp_dir().join("pc_bot_controller_setup_payload.zip");
    fs::write(&tmp_zip, PAYLOAD_ZIP).map_err(|e| format!("Ошибка записи архива: {e}"))?;

    let zip_esc = tmp_zip.to_string_lossy().replace('\'', "''");
    let dst_esc = target_dir.to_string_lossy().replace('\'', "''");

    let stop_ps = format!(
        "Get-Process -Name 'PCBotController','ciadpi' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; \
         Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {{ $_.Name -like 'python*' -and ($_.CommandLine -like '*{dst_esc}*' -or $_.ExecutablePath -like '{dst_esc}*' -or $_.CommandLine -like '*antigravity-tg-bot*') }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}; \
         schtasks /delete /tn 'TelegramPCController' /f 2>$null | Out-Null; \
         Start-Sleep -Milliseconds 600"
    );
    let _ = run_ps(&stop_ps);

    let unpack_ps = format!(
        "$ErrorActionPreference='Stop';\
         Expand-Archive -LiteralPath '{zip_esc}' -DestinationPath '{dst_esc}' -Force;\
         $envExample = Join-Path '{dst_esc}' '.env.example';\
         $envFile = Join-Path '{dst_esc}' '.env';\
         if ((Test-Path $envExample) -and -not (Test-Path $envFile)) {{ Copy-Item -LiteralPath $envExample -Destination $envFile }}"
    );
    let unpack_res = run_ps(&unpack_ps).map_err(|e| {
        format!("Не удалось обновить файлы приложения (возможно, запущен бот или ciadpi.exe). Закройте их и повторите попытку.\nДетали: {e}")
    });
    let _ = fs::remove_file(&tmp_zip);
    unpack_res?;

    if shortcuts || autostart {
        on_progress(60, "Создание ярлыков и автозапуска...");
        let sc_flag = if shortcuts { "$true" } else { "$false" };
        let as_flag = if autostart { "$true" } else { "$false" };
        let links_ps = format!(
            "$ErrorActionPreference='Stop';\
             $ws = New-Object -ComObject WScript.Shell;\
             $exe = Join-Path '{dst_esc}' 'PCBotController.exe';\
             $icoFile = Join-Path '{dst_esc}' 'desktop\\assets\\app_icon.ico';\
             $icoLoc = if (Test-Path $icoFile) {{ \"$icoFile,0\" }} else {{ \"$exe,0\" }};\
             $vbs = Join-Path '{dst_esc}' 'start_background.vbs';\
             if ({sc_flag}) {{\
               $desktop = [Environment]::GetFolderPath('Desktop');\
               $startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'PC Bot Controller';\
               New-Item -ItemType Directory -Path $startMenu -Force | Out-Null;\
               foreach ($lnk in @((Join-Path $desktop 'PC Bot Controller.lnk'), (Join-Path $startMenu 'PC Bot Controller.lnk'))) {{\
                 if (Test-Path $lnk) {{ Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue }};\
                 $s = $ws.CreateShortcut($lnk);\
                 $s.TargetPath = $exe;\
                 $s.WorkingDirectory = '{dst_esc}';\
                 $s.IconLocation = $icoLoc;\
                 $s.Save();\
               }};\
               Start-Process 'ie4uinit.exe' -ArgumentList '-show' -NoNewWindow -ErrorAction SilentlyContinue;\
             }};\
             if ({as_flag}) {{\
               $startup = [Environment]::GetFolderPath('Startup');\
               $s = $ws.CreateShortcut((Join-Path $startup 'TelegramPCController.lnk'));\
               $s.TargetPath = 'wscript.exe';\
               $s.Arguments = \"`\"$vbs`\"\";\
               $s.WorkingDirectory = '{dst_esc}';\
               $s.Save();\
             }}"
        );
        run_ps(&links_ps)?;
    }

    if deps {
        on_progress(82, "Настройка окружения Python (uv / venv)...");
        let deps_ps = format!(
            "$ErrorActionPreference='Stop';\
             Set-Location '{dst_esc}';\
             if (Get-Command uv -ErrorAction SilentlyContinue) {{\
               uv sync --no-dev | Out-Null\
             }} elseif (Get-Command python -ErrorAction SilentlyContinue) {{\
               if (-not (Test-Path '.venv')) {{ python -m venv .venv }};\
               & '.\\.venv\\Scripts\\pip.exe' install -e . --quiet | Out-Null\
             }}"
        );
        run_ps(&deps_ps)?;
    }

    on_progress(100, "Установка завершена");
    Ok(())
}

fn main() {
    let (default_dir, silent) = parse_args();

    if silent {
        let _ = perform_install(&default_dir, true, true, true, |_, _| {});
        return;
    }

    let _ = ensure_webview2_installed();

    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    let window = WindowBuilder::new()
        .with_title("Установка PC Bot Controller")
        .with_inner_size(LogicalSize::new(840.0, 580.0))
        .with_decorations(false)
        .with_resizable(true)
        .build(&event_loop)
        .expect("Failed to create installer window");

    {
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
        let hwnd = window.hwnd() as isize;
        let pref: u32 = 2;
        unsafe {
            let _ = DwmSetWindowAttribute(hwnd, 33, &pref as *const u32, 4);
        }
    }

    let default_dir_str = default_dir.to_string_lossy().to_string();
    let ipc_proxy = proxy.clone();

    let webview = WebViewBuilder::new()
        .with_html(INSTALLER_HTML)
        .with_ipc_handler(move |req| {
            let msg = req.body().to_string();
            let cmd = json_str_field(&msg, "cmd").unwrap_or_default();
            match cmd.as_str() {
                "ready" => {
                    let js = format!("window.__installer.setDefaultDir('{}');", js_escape(&default_dir_str));
                    let _ = ipc_proxy.send_event(UserEvent::EvalJs(js));
                }
                "browse" => {
                    let p_clone = ipc_proxy.clone();
                    thread::spawn(move || {
                        let script = r#"
Add-Type -AssemblyName System.Windows.Forms
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Выберите папку для установки PC Bot Controller'
if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }
"#;
                        if let Ok(chosen) = run_ps(script) {
                            if !chosen.trim().is_empty() {
                                let js = format!("window.__installer.setDefaultDir('{}');", js_escape(chosen.trim()));
                                let _ = p_clone.send_event(UserEvent::EvalJs(js));
                            }
                        }
                    });
                }
                "install" => {
                    let dir = json_str_field(&msg, "dir")
                        .map(PathBuf::from)
                        .unwrap_or_else(default_install_dir);
                    let shortcuts = json_bool_field(&msg, "shortcuts", true);
                    let autostart = json_bool_field(&msg, "autostart", true);
                    let deps = json_bool_field(&msg, "deps", true);
                    let p_clone = ipc_proxy.clone();
                    thread::spawn(move || {
                        let res = perform_install(&dir, shortcuts, autostart, deps, |pct, label| {
                            let js = format!(
                                "window.__installer.setProgress({}, '{}');",
                                pct,
                                js_escape(label)
                            );
                            let _ = p_clone.send_event(UserEvent::EvalJs(js));
                        });
                        match res {
                            Ok(()) => {
                                let js = format!(
                                    "window.__installer.setDone('{}');",
                                    js_escape(&dir.to_string_lossy())
                                );
                                let _ = p_clone.send_event(UserEvent::EvalJs(js));
                            }
                            Err(err) => {
                                let js = format!("window.__installer.setError('{}');", js_escape(&err));
                                let _ = p_clone.send_event(UserEvent::EvalJs(js));
                            }
                        }
                    });
                }
                "launch" => {
                    let dir = json_str_field(&msg, "dir")
                        .map(PathBuf::from)
                        .unwrap_or_else(default_install_dir);
                    let exe = dir.join("PCBotController.exe");
                    let _ = Command::new(exe).current_dir(&dir).spawn();
                    let _ = ipc_proxy.send_event(UserEvent::Close);
                }
                "win_drag" => { let _ = ipc_proxy.send_event(UserEvent::WinDrag); }
                "win_min" => { let _ = ipc_proxy.send_event(UserEvent::WinMin); }
                "win_max" => { let _ = ipc_proxy.send_event(UserEvent::WinMax); }
                "close" => {
                    let _ = ipc_proxy.send_event(UserEvent::Close);
                }
                _ => {}
            }
        })
        .build(&window)
        .expect("Failed to create installer WebView2");

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            Event::UserEvent(UserEvent::EvalJs(js)) => {
                let _ = webview.evaluate_script(&js);
            }
            Event::UserEvent(UserEvent::WinDrag) => {
                let _ = window.drag_window();
            }
            Event::UserEvent(UserEvent::WinMin) => {
                window.set_minimized(true);
            }
            Event::UserEvent(UserEvent::WinMax) => {
                window.set_maximized(!window.is_maximized());
            }
            Event::UserEvent(UserEvent::Close) => {
                *control_flow = ControlFlow::Exit;
            }
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => {
                *control_flow = ControlFlow::Exit;
            }
            _ => {}
        }
    });
}
