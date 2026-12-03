"""Dictation 錄音引擎：錄音 → WAV → whisper.cpp(ROCm) 轉文字。

可單獨自測：
    python record.py --list
    python record.py --seconds 5
    python record.py --wav sine.wav
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = ROOT / "bin" / "whisper" / "whisper-cli.exe"
DEFAULT_MODEL = ROOT / "models" / "ggml-large-v3-turbo.bin"

# 對裝置擷取用裝置原生格式；寫檔時降採樣到 whisper 要的 16 kHz
DEVICE_SAMPLE_RATE = 48000
SAMPLE_RATE = 16000
CHANNELS = 1
CHUNK = 1024
TAIL_SECONDS = 0.8  # 放開後再補錄一點，避免尾音被切掉

# 預設錄音裝置（None = 用系統預設）。UI 啟動後會依裝置清單自動選；CLI 可用 --device 指定。
DEFAULT_DEVICE: int | None = None

# 掉音判定：實際收到的音訊比錄音時間少超過「0.5 秒＋10%」就算掉資料。
# 正常時 5 秒只差 0.2～0.3 秒（串流啟動延遲）；USB 掉資料時 5 秒常只剩 0.3～2 秒。
DROP_BASE_S = 0.5
DROP_RATIO = 0.10


def is_dropout(wall: float, got: float) -> bool:
    """wall＝錄音經過秒數，got＝實際收到的音訊秒數。"""
    return wall - got > DROP_BASE_S + DROP_RATIO * wall


# 錄音暫存放在系統暫存資料夾，辨識完由 UI 刪掉
TMP_PREFIX = "dictation-"


def temp_wav() -> Path:
    fd, p = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=".wav")
    os.close(fd)
    return Path(p)


def remove(path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def clean_stale(older_than: float = 3600.0) -> int:
    """刪掉上次沒刪到（程式當掉）的錄音暫存；只看本程式的檔名，留下 older_than 秒內的（可能是另一個視窗正在用）。"""
    n = 0
    now = time.time()
    for f in Path(tempfile.gettempdir()).glob(f"{TMP_PREFIX}*.wav"):
        try:
            if now - f.stat().st_mtime > older_than:
                f.unlink()
                n += 1
        except OSError:
            pass
    return n


class Recorder:
    """錄音器。start() 非阻塞，stop() 回傳 WAV 路徑。"""

    def __init__(self, device: int | None = DEFAULT_DEVICE) -> None:
        self._q: "queue.Queue[bytes]" = queue.Queue()
        self._stream = None
        self._frames: list[bytes] = []
        self._lock = threading.Lock()
        self.device = device
        self.tap = None              # live.Tap；None＝只錄成 WAV
        self._t_start = 0.0
        self._got = 0                # callback 收到的取樣數
        self.last_stats: tuple[float, float] = (0.0, 0.0)   # 上一次 (錄音秒數, 收到秒數)

    # ---------- 裝置 ----------
    @staticmethod
    def devices() -> list[tuple[int, str]]:
        """回傳 (index, 名稱)，只列有輸入能力的裝置。"""
        import sounddevice as sd

        out = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                out.append((i, d["name"]))
        return out

    # ---------- 錄音 ----------
    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is not None:
                return
            self._frames = []
            self._q = queue.Queue()
            self._got = 0
            self._stream = sd.RawInputStream(
                samplerate=DEVICE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK,
                device=self.device,
                callback=self._on_audio,
            )
            self._t_start = time.monotonic()
            self._stream.start()

    def stats(self) -> tuple[float, float]:
        """錄音中：(已錄秒數, 實際收到的音訊秒數)。"""
        if self._stream is None:
            return self.last_stats
        return time.monotonic() - self._t_start, self._got / DEVICE_SAMPLE_RATE

    def _on_audio(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            print(f"[audio] {status}", file=sys.stderr)
        self._got += frames
        b = bytes(indata)
        self._q.put(b)
        tap = self.tap
        if tap is not None:          # 邊說邊出字：同一份音訊複製給 live.LiveSession
            tap.put(b)

    def _drain(self, timeout: float) -> None:
        """把 callback 推進 queue 的尾巴吸進 frames。"""
        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                return
            try:
                self._frames.append(self._q.get(timeout=min(remain, 0.15)))
            except queue.Empty:
                return

    def stop(self, save: bool = True) -> Path | None:
        """停止錄音，寫入暫存 WAV（16 kHz mono），回傳路徑；save=False 只停止（邊說邊出字時音訊已經送走）。"""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is None:
            return None

        wall = time.monotonic() - self._t_start
        stream.stop()
        stream.close()
        self._drain(TAIL_SECONDS)  # 先吸乾 queue 裡已錄到的尾巴

        data = b"".join(self._frames)
        self._frames = []
        self.last_stats = (wall, len(data) / 2 / CHANNELS / DEVICE_SAMPLE_RATE)
        if not data or not save:
            return None

        path = temp_wav()
        with wave.open(str(path), "wb") as w:
            w.setnchannels(CHANNELS)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(_resample_to_16k(data))
        return path

    @property
    def recording(self) -> bool:
        return self._stream is not None


# ---------- 轉文字 ----------
def _resample_to_16k(pcm: bytes) -> bytes:
    """把 DEVICE_SAMPLE_RATE 的 int16 PCM 線性降採樣到 16 kHz。"""
    if DEVICE_SAMPLE_RATE == SAMPLE_RATE:
        return pcm

    import numpy as np

    src = np.frombuffer(pcm, dtype=np.int16)
    if src.size == 0:
        return b""
    dst_len = int(round(src.size * SAMPLE_RATE / DEVICE_SAMPLE_RATE))
    idx = np.linspace(0, src.size - 1, dst_len)
    resampled = np.interp(idx, np.arange(src.size), src.astype(np.float32))
    return np.clip(resampled, -32768, 32767).astype(np.int16).tobytes()


def transcribe(
    wav: Path,
    *,
    model: Path = DEFAULT_MODEL,
    language: str = "zh",
    gpu: bool = True,
) -> str:
    """呼叫 whisper-cli，回傳帶標點的純文字。

    注意：不加 -nt。`-nt` 會連標點符號一起丟掉，
    所以時間軸改由 _clean() 用正則去掉，標點保留。
    """
    if not BIN.exists():
        raise FileNotFoundError(f"找不到 whisper-cli.exe：{BIN}")
    if not model.exists():
        raise FileNotFoundError(f"找不到模型：{model}")

    cmd = [
        str(BIN),
        "-m", str(model),
        "-f", str(wav),
        "-l", language,
        "-t", "8",
        "-ml", "0",        # 不限制每段字數，避免長句被切掉
    ]
    if not gpu:
        cmd.append("-ng")

    # HSA_OVERRIDE_GFX_VERSION 等 GPU 參數由 run.bat 從 config\local.bat 帶進環境變數，子程序直接繼承
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0:
        raise RuntimeError(f"whisper 失敗 (code {proc.returncode})：\n{proc.stderr[-1200:]}")
    return _clean(proc.stdout)


def _clean(stdout: str) -> str:
    """去掉時間軸前綴與進度訊息，保留標點符號。"""
    import re

    ts = re.compile(r"\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}")
    lines = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        line = ts.sub("", line)                       # 去掉時間區間
        line = line.replace("[", " ").replace("]", " ")  # 去掉剩下的中括號
        line = re.sub(r"\s+", " ", line).strip()
        if not line or line.startswith("whisper_"):
            continue
        if line.startswith("(") and line.endswith(")"):   # (timings) 之類
            continue
        lines.append(line)
    text = " ".join(lines)
    return text.strip(" ,，")


# ---------- CLI 自測 ----------
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="列出錄音裝置")
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--device", type=int, default=DEFAULT_DEVICE)
    ap.add_argument("--wav", type=str, default=None, help="直接轉這個 wav，不錄音")
    ap.add_argument("--no-gpu", action="store_true")
    args = ap.parse_args()

    if args.list:
        print("錄音裝置：")
        for i, name in Recorder.devices():
            print(f"  [{i}] {name}")
        sys.exit(0)

    temp = not args.wav
    if args.wav:
        wav = Path(args.wav)
        print("wav:", wav)
    else:
        rec = Recorder(device=args.device)
        print(f"開始錄 {args.seconds}s … 請說話（device={args.device}）")
        rec.start()
        time.sleep(args.seconds)
        wav = rec.stop()
        print("wav:", wav)

    if not wav or not Path(wav).exists():
        print("沒有音訊，略過轉文字")
        sys.exit(1)

    t0 = time.time()
    try:
        text = transcribe(wav, gpu=not args.no_gpu)
    finally:
        if temp:
            remove(wav)
    print(f"轉文字耗時 {time.time() - t0:.1f}s")
    print("文字：", text)