"""換模型實測（真的 UI、真的伺服器）：
  1. 開 UI（暫存設定檔）→ 等 Whisper 載好，記下顯示卡記憶體
  2. 換成 R2T2 → 確認舊伺服器已結束、只剩一個在跑、顯示卡記憶體沒有疊加
  3. 換回 Whisper；設定檔記住 model／lang／use_gpu
  4. 關 UI → 伺服器全部結束
  5. 另開一個 UI 程序後強制結束它（模擬當掉）→ 伺服器由 Job Object 帶走

用法：python tests/switch_test.py（需要 bin\\whisper、bin\\llama 與兩個模型）
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ui  # noqa: E402

EXES = ("whisper-server.exe", "llama-server.exe")


def servers() -> list[str]:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return [ln.split('","')[0].strip('"') for ln in out.splitlines()
            if ln.split('","')[0].strip('"').lower() in EXES]


def vram_mb() -> int:
    ps = ("((Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage').CounterSamples"
          " | Measure-Object CookedValue -Sum).Sum/1MB")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                         capture_output=True, text=True).stdout.strip()
    return round(float(out))


def pump(root, app, cond, timeout=120):
    t = time.time()
    while time.time() - t < timeout:
        root.update()
        if cond():
            return True
        time.sleep(0.05)
    return False


def main():
    assert not servers(), f"先關掉正在跑的伺服器：{servers()}"
    base = vram_mb()
    tmp = Path(tempfile.mkdtemp())
    ui.SETTINGS_FILE = tmp / "ui.json"
    ui.DictationApp._restore_speaker = lambda self: None
    root = ui.tk.Tk()
    app = ui.DictationApp(root)
    app.stop_hotkey()
    ok = lambda: app.srv_state == "ok"   # noqa: E731

    assert pump(root, app, ok), "Whisper 沒載好"
    time.sleep(1.5)
    v_w = vram_mb()
    print(f"Whisper 載入 {app.srv.load_s:.1f}s，伺服器 {servers()}，顯示卡 +{v_w - base} MB")

    t0 = time.time()
    app.model.set(ui.engines.LABELS["r2t2"])
    app._reconfigure()
    assert pump(root, app, ok), "R2T2 沒載好"
    time.sleep(1.5)
    v_r = vram_mb()
    print(f"換成 R2T2 {time.time() - t0:.1f}s（載入 {app.srv.load_s:.1f}s），伺服器 {servers()}，"
          f"顯示卡 +{v_r - base} MB")
    assert servers() == ["llama-server.exe"], servers()

    # 連續快速切換：只會載入最後一個
    app.model.set(ui.engines.LABELS["whisper"])
    app._reconfigure()
    app.model.set(ui.engines.LABELS["r2t2"])
    app._reconfigure()
    app.model.set(ui.engines.LABELS["whisper"])
    app.lang.set("en")
    app._reconfigure()
    assert pump(root, app, ok), "連續切換後沒載好"
    print(f"連續切換後：{type(app.srv).__name__} lang={app.srv.language}，伺服器 {servers()}")
    assert servers() == ["whisper-server.exe"], servers()
    saved = json.loads(ui.SETTINGS_FILE.read_text(encoding="utf-8"))
    print("設定檔：", {k: saved[k] for k in ("model", "lang", "use_gpu")})
    assert saved["model"] == "whisper" and saved["lang"] == "en"

    root.destroy()
    app._shutdown_server()
    time.sleep(1.0)
    print(f"關 UI 後伺服器 {servers()}，顯示卡 +{vram_mb() - base} MB")
    assert not servers()

    # 模擬當掉：另開 UI 程序，載好後強制結束
    cfg = tmp / "crash.json"
    cfg.write_text(json.dumps({"model": "r2t2"}), encoding="utf-8")
    code = ("import sys, ui; sys.path.insert(0, '.'); "
            f"ui.SETTINGS_FILE = ui.Path(r'{cfg}'); ui.DictationApp._restore_speaker = lambda s: None; "
            "r = ui.tk.Tk(); a = ui.DictationApp(r); a.stop_hotkey(); r.mainloop()")
    p = subprocess.Popen([sys.executable, "-c", code], cwd=str(ROOT))
    t = time.time()
    while "llama-server.exe" not in servers() and time.time() - t < 60:
        time.sleep(0.5)
    time.sleep(3)
    print(f"子 UI 的伺服器 {servers()}；強制結束 UI（taskkill /F）")
    subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], capture_output=True)
    t = time.time()
    while servers() and time.time() - t < 10:
        time.sleep(0.2)
    print(f"{time.time() - t:.1f}s 後伺服器 {servers()}")
    assert not servers(), "UI 被強制結束後伺服器還在"
    print("全部通過")


if __name__ == "__main__":
    main()
