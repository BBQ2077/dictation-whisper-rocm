"""辨識伺服器的生命週期，以及 Whisper（whisper-server）的實作。

模型載入要好幾秒，所以讓伺服器把模型留在顯示卡上，之後每次辨識只要零點幾秒。

規則：
  - UI 開 → 背景啟動；UI 關 → 一起結束（Job Object 保證，UI 當掉也不留孤兒）
  - 換模型、語言或 GPU → 先關掉舊的並等程序真的結束（顯示卡記憶體釋放），再啟動新的
  - transcribe_bytes() 一律回傳 whisper 的 verbose_json 形狀：{"text", "segments": [{start, end, text}]}
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import procutil

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
WHISPER_DIR = ROOT / "bin" / "whisper"
SERVER = WHISPER_DIR / "whisper-server.exe"
DEFAULT_MODEL = ROOT / "models" / "ggml-large-v3-turbo.bin"

HOST = "127.0.0.1"
PORT = 18080
BASE = f"http://{HOST}:{PORT}"


def post_inference(base: str, wav_bytes: bytes, *, prompt: str = "",
                   timeout: float = 60.0) -> dict:
    """送一段 WAV 給 whisper-server 的 /inference。"""
    boundary = "----dictationboundary"
    fields = [("response_format", "verbose_json")]
    if prompt:
        fields.append(("prompt", prompt))
    parts = [
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="file"; filename="take.wav"\r\n',
        b"Content-Type: audio/wav\r\n\r\n",
        wav_bytes, b"\r\n",
    ]
    for k, v in fields:
        parts += [f"--{boundary}\r\n".encode(),
                  f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode(),
                  v.encode("utf-8"), b"\r\n"]
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"{base}/inference", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def segments_of(data: dict) -> list[tuple[float, float, str]]:
    out = []
    for s in data.get("segments", []):
        t = s.get("text", "")
        if t.strip():
            out.append((float(s.get("start", 0.0)), float(s.get("end", 0.0)), t))
    return out


class ManagedServer:
    """背景跑一個本機 HTTP 辨識伺服器。子類別提供 exe、required()、args()、transcribe_bytes()。"""

    exe: Path = SERVER
    log_name = "server.log"
    # 邊說邊出字時，第一段沒有前文要不要送繁體標點提示（whisper 需要；R2T2 改用 OpenCC 轉繁體）
    wants_hint = True

    def __init__(self, *, language: str = "zh", gpu: bool = True, port: int = PORT) -> None:
        self.language = language
        self.gpu = gpu
        self.port = port
        self.base = f"http://{HOST}:{port}"
        self._proc: subprocess.Popen | None = None
        self._log = None
        self._lock = threading.Lock()
        self.load_s = 0.0

    # ---------- 子類別覆寫 ----------
    def required(self) -> list[Path]:
        return [self.exe]

    def args(self) -> list[str]:
        raise NotImplementedError

    def env(self) -> dict:
        # HSA_OVERRIDE_GFX_VERSION 等 GPU 參數由 run.bat 從 config\local.bat 帶進環境變數
        return dict(os.environ)

    def on_ready(self) -> None:
        pass

    # ---------- 狀態 ----------
    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def missing(self) -> list[Path]:
        return [p for p in self.required() if not p.exists()]

    def wait_ready(self, timeout: float = 180.0) -> bool:
        """等 /health 回 200（llama-server 載入中回 503）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive:
                return False
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    def log_tail(self, n: int = 600) -> str:
        try:
            return (LOG_DIR / self.log_name).read_text(encoding="utf-8", errors="replace")[-n:]
        except Exception:
            return ""

    # ---------- 啟動 / 關閉 ----------
    def start(self, *, timeout: float = 180.0) -> bool:
        """啟動並等到可以辨識。失敗回 False（原因見 logs\\<log_name>）。"""
        with self._lock:
            if self.alive:
                return True
            miss = self.missing()
            if miss:
                raise FileNotFoundError("找不到：" + "、".join(str(p) for p in miss))
            if procutil.port_in_use(HOST, self.port):
                # port 被占：多半是上次沒關乾淨的同一個伺服器，只清本專案 bin\ 底下的那支
                procutil.kill_same_exe(self.exe)
            LOG_DIR.mkdir(exist_ok=True)
            self._log = open(LOG_DIR / self.log_name, "wb")
            t0 = time.monotonic()
            self._proc = subprocess.Popen(
                self.args(), stdout=self._log, stderr=subprocess.STDOUT,
                cwd=str(ROOT), env=self.env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            procutil.bind_to_me(self._proc)
        ok = self.wait_ready(timeout=timeout)
        if ok:
            try:
                self.on_ready()
            except Exception:
                ok = False
        if ok:
            self.load_s = time.monotonic() - t0
        else:
            self.close()
        return ok

    def close(self, timeout: float = 8.0) -> None:
        """結束伺服器並等程序真的結束；程序結束時驅動程式釋放它佔用的顯示卡記憶體。"""
        with self._lock:
            proc, self._proc = self._proc, None
            log, self._log = self._log, None
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        except Exception:
            pass
        finally:
            if log is not None:
                try:
                    log.close()
                except Exception:
                    pass

    def restart(self, *, timeout: float = 180.0) -> bool:
        self.close()
        return self.start(timeout=timeout)

    # ---------- 推理 ----------
    def transcribe_bytes(self, wav_bytes: bytes, *, prompt: str = "",
                         timeout: float = 120.0) -> dict:
        raise NotImplementedError

    def transcribe_text(self, wav: Path) -> str:
        """整段辨識，回傳已套標點正規化的文字。"""
        import punct

        data = self.transcribe_bytes(Path(wav).read_bytes())
        # 語助詞「呃」不打出來（邊說邊出字的 live._clean 也是這樣處理）
        segs = [s.replace("呃，", "").replace("呃", "") for _, _, s in segments_of(data)]
        segs = [s for s in segs if s.strip()]
        if segs:
            return punct.join_segments(segs)
        return punct.polish(data.get("text", ""))


class WhisperServer(ManagedServer):
    """whisper-server（lemonade-sdk/whisper.cpp-rocm）。"""

    exe = SERVER
    log_name = "server.log"

    def __init__(self, model: Path = DEFAULT_MODEL, *, language: str = "zh",
                 gpu: bool = True, port: int = PORT) -> None:
        super().__init__(language=language, gpu=gpu, port=port)
        self.model = Path(model)

    def required(self) -> list[Path]:
        return [self.exe, self.model]

    def args(self) -> list[str]:
        # 不要加 -nt：它會把分段壓成一大段，補不出段尾句號
        a = [str(self.exe), "-m", str(self.model), "-l", self.language, "-t", "8",
             "--host", HOST, "--port", str(self.port)]
        if not self.gpu:
            a.append("-ng")
        return a

    def transcribe_bytes(self, wav_bytes: bytes, *, prompt: str = "",
                         timeout: float = 120.0) -> dict:
        if not self.alive:
            raise RuntimeError("whisper-server 沒在跑")
        return post_inference(self.base, wav_bytes, prompt=prompt, timeout=timeout)
