use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rustc-link-arg=H:/tmp/pcbot_icon/icon.o");

    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR not set"));
    let manifest_dir = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR not set"));
    let dll_path = manifest_dir.join("assets").join("WebView2Loader.dll");
    println!("cargo:rerun-if-changed={}", dll_path.display());

    let dll_bytes = fs::read(&dll_path).expect("Failed to read assets/WebView2Loader.dll");

    let mut c_src = String::with_capacity(dll_bytes.len() * 5 + 4096);
    c_src.push_str(
        r#"#include <windows.h>
#include <stddef.h>
#include <stdio.h>

static const unsigned char WV2_DLL_BYTES[] = {
"#,
    );
    for (i, b) in dll_bytes.iter().enumerate() {
        if i % 16 == 0 {
            c_src.push_str("  ");
        }
        c_src.push_str(&format!("0x{:02x},", b));
        if i % 16 == 15 {
            c_src.push('\n');
        }
    }
    c_src.push_str(
        r#"
};

static HMODULE g_wv2_mod = NULL;

static HMODULE ensure_wv2_loaded(void) {
    if (g_wv2_mod) return g_wv2_mod;
    WCHAR tmp_dir[MAX_PATH];
    WCHAR dll_file[MAX_PATH];
    DWORD len = GetTempPathW(MAX_PATH, tmp_dir);
    if (len == 0 || len >= MAX_PATH - 32) return NULL;
    swprintf(dll_file, MAX_PATH, L"%spcbot_wv2_loader_131.dll", tmp_dir);

    HANDLE hf = CreateFileW(dll_file, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (hf != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(hf, WV2_DLL_BYTES, (DWORD)sizeof(WV2_DLL_BYTES), &written, NULL);
        CloseHandle(hf);
    }
    g_wv2_mod = LoadLibraryW(dll_file);
    return g_wv2_mod;
}

typedef HRESULT (WINAPI *PFN_CreateEnvWithOpts)(LPCWSTR, LPCWSTR, void*, void*);
typedef HRESULT (WINAPI *PFN_CreateEnv)(void*);
typedef HRESULT (WINAPI *PFN_GetVersion)(LPCWSTR, LPWSTR*);
typedef HRESULT (WINAPI *PFN_CompareVer)(LPCWSTR, LPCWSTR, int*);

HRESULT WINAPI CreateCoreWebView2EnvironmentWithOptions(
    LPCWSTR browserExecutableFolder,
    LPCWSTR userDataFolder,
    void* environmentOptions,
    void* environmentCreatedHandler
) {
    HMODULE m = ensure_wv2_loaded();
    if (!m) return E_FAIL;
    PFN_CreateEnvWithOpts fn = (PFN_CreateEnvWithOpts)GetProcAddress(m, "CreateCoreWebView2EnvironmentWithOptions");
    if (!fn) return E_FAIL;
    return fn(browserExecutableFolder, userDataFolder, environmentOptions, environmentCreatedHandler);
}

HRESULT WINAPI CreateCoreWebView2Environment(void* environmentCreatedHandler) {
    HMODULE m = ensure_wv2_loaded();
    if (!m) return E_FAIL;
    PFN_CreateEnv fn = (PFN_CreateEnv)GetProcAddress(m, "CreateCoreWebView2Environment");
    if (!fn) return E_FAIL;
    return fn(environmentCreatedHandler);
}

HRESULT WINAPI GetAvailableCoreWebView2BrowserVersionString(LPCWSTR browserExecutableFolder, LPWSTR* versionInfo) {
    HMODULE m = ensure_wv2_loaded();
    if (!m) return E_FAIL;
    PFN_GetVersion fn = (PFN_GetVersion)GetProcAddress(m, "GetAvailableCoreWebView2BrowserVersionString");
    if (!fn) return E_FAIL;
    return fn(browserExecutableFolder, versionInfo);
}

HRESULT WINAPI CompareBrowserVersions(LPCWSTR version1, LPCWSTR version2, int* result) {
    HMODULE m = ensure_wv2_loaded();
    if (!m) return E_FAIL;
    PFN_CompareVer fn = (PFN_CompareVer)GetProcAddress(m, "CompareBrowserVersions");
    if (!fn) return E_FAIL;
    return fn(version1, version2, result);
}
"#,
    );

    let c_path = out_dir.join("wv2_embed.c");
    let obj_path = out_dir.join("wv2_embed.o");
    let lib_path = out_dir.join("libWebView2Loader.dll.a");
    fs::write(&c_path, c_src).expect("Failed to write wv2_embed.c");

    let st_gcc = Command::new("x86_64-w64-mingw32-gcc")
        .args(["-O2", "-c", &c_path.to_string_lossy(), "-o", &obj_path.to_string_lossy()])
        .status()
        .expect("Failed to run x86_64-w64-mingw32-gcc");
    assert!(st_gcc.success(), "gcc failed compiling wv2_embed.c");

    let st_ar = Command::new("ar")
        .args(["rcs", &lib_path.to_string_lossy(), &obj_path.to_string_lossy()])
        .status()
        .expect("Failed to run ar");
    assert!(st_ar.success(), "ar failed creating libWebView2Loader.dll.a");

    println!("cargo:rustc-link-search=native={}", out_dir.display());
    println!("cargo:rustc-link-lib=static=WebView2Loader.dll");
}
