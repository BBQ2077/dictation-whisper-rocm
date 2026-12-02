"""Confucius4-R2T2（網易有道）語音辨識：llama.cpp 的 llama-server（ROCm）＋ GGUF 模型與音訊投影器。

- 模型：models\\r2t2\\Confucius4-R2T2-Q8_0.gguf ＋ mmproj-Confucius4-R2T2-Q8_0.gguf
  （https://huggingface.co/netease-youdao/Confucius4-R2T2-GGUF）
- 引擎：bin\\llama\\llama-server.exe（llama.cpp b12224 Windows ROCm 版）。ROCm 的 rocBLAS／hipBLAS
  沿用 bin\\whisper 內附的那一份，所以 PATH 會加上 bin\\whisper。
- 提示格式照官方 r2t2_llama：system＝前文（可空白）、user＝音訊、assistant 以
  「language Chinese<asr_text>」開頭時指定語言，不指定時由模型輸出語言再接 <asr_text>。
- 輸出裡的「|」之後是模型對還沒聽完部分的猜測，照官方做法丟掉。
- 模型主要以簡體輸出：中文結果用 OpenCC s2twp 轉成台灣正體與用語。
- 沒有時間軸：一次請求回傳一個分段；超過 CHUNK_S 秒的音訊在最安靜處切開分批辨識。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.request
import wave
from pathlib import Path

import numpy as np

from whisper_srv import HOST, ROOT, WHISPER_DIR, ManagedServer

LLAMA_DIR = ROOT / "bin" / "llama"
SERVER = LLAMA_DIR / "llama-server.exe"
MODEL_DIR = ROOT / "models" / "r2t2"
MODEL = MODEL_DIR / "Confucius4-R2T2-Q8_0.gguf"
MMPROJ = MODEL_DIR / "mmproj-Confucius4-R2T2-Q8_0.gguf"
PORT = 18082

# UI 的語言代碼 → 模型的語言名稱；auto 不指定
LANGS = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean", "auto": ""}
CHUNK_S = 40.0          # 單次請求的音訊上限（秒）
CTX = 4096              # 40 秒音訊約 550 token，加上前文與輸出仍有餘裕

_ASR_TAG = "<asr_text>"
_LANG_RE = re.compile(r"^\s*language\s+([A-Za-z]+)\s*$")
_cc = None


def to_traditional(text: str) -> str:
    """簡體 → 台灣正體與用語（OpenCC s2twp）。沒裝 opencc 就原樣回傳。"""
    global _cc
    if _cc is None:
        try:
            import opencc
            _cc = opencc.OpenCC("s2twp")
        except Exception:
            _cc = False
    return _cc.convert(text) if _cc else text


def build_prompt(marker: str, language: str, context: str = "") -> str:
    lang = LANGS.get(language, "")
    head = f"language {lang}{_ASR_TAG}" if lang else ""
    return (f"<|im_start|>system\n{context}<|im_end|>\n"
            f"<|im_start|>user\n{marker}<|im_end|>\n"
            f"<|im_start|>assistant\n{head}")


def parse_output(content: str, language: str) -> tuple[str, str]:
    """回傳 (語言名稱, 文字)。指定語言時輸出只有文字；auto 時是「language X<asr_text>文字」。"""
    lang = LANGS.get(language, "")
    text = content
    if _ASR_TAG in text:
        head, text = text.split(_ASR_TAG, 1)
        m = _LANG_RE.match(head)
        if m:
            lang = m.group(1)
    # 「|」是串流用的等待標記，後面是還沒聽完的猜測；官方 r2t2 一律只取前段
    text = text.replace("<|im_end|>", "").split("|")[0].strip()
    return lang, text


def read_wav(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"只支援 16-bit WAV（收到 {sw * 8}-bit）")
    pcm = np.frombuffer(raw, np.int16)
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(1).astype(np.int16)
    return pcm, sr


def write_wav(pcm: np.ndarray, sr: int) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.astype(np.int16).tobytes())
    return b.getvalue()


def split_points(pcm: np.ndarray, sr: int, max_s: float = CHUNK_S) -> list[int]:
    """長音訊的切點（樣本位置）：每段不超過 max_s 秒，切在後 1/4 範圍內最安靜的 30 ms。"""
    step = int(max_s * sr)
    frame = max(1, int(0.03 * sr))
    cuts, pos = [], 0
    while len(pcm) - pos > step:
        lo, hi = pos + step * 3 // 4, pos + step
        seg = pcm[lo:hi].astype(np.float32)
        n = len(seg) // frame
        rms = np.sqrt((seg[:n * frame].reshape(n, frame) ** 2).mean(1)) if n else np.zeros(1)
        pos = lo + int(np.argmin(rms)) * frame + frame // 2
        cuts.append(pos)
    return cuts


class R2T2Server(ManagedServer):
    exe = SERVER
    log_name = "llama-server.log"
    wants_hint = False

    def __init__(self, *, language: str = "zh", gpu: bool = True, port: int = PORT) -> None:
        super().__init__(language=language, gpu=gpu, port=port)
        self.marker = ""

    def required(self) -> list[Path]:
        return [self.exe, MODEL, MMPROJ, WHISPER_DIR / "rocblas.dll"]

    def args(self) -> list[str]:
        a = [str(self.exe), "-m", str(MODEL), "--mmproj", str(MMPROJ),
             "-c", str(CTX), "-np", "1", "-t", "8", "--no-webui",
             "--host", HOST, "--port", str(self.port)]
        a += ["-ngl", "99"] if self.gpu else ["-ngl", "0", "--no-mmproj-offload"]
        return a

    def env(self) -> dict:
        env = super().env()
        env["PATH"] = os.pathsep.join([str(LLAMA_DIR), str(WHISPER_DIR), env.get("PATH", "")])
        return env

    def on_ready(self) -> None:
        # 音訊在提示裡的位置標記每次啟動都不同，要從 /props 取
        with urllib.request.urlopen(f"{self.base}/props", timeout=10) as r:
            self.marker = json.loads(r.read())["media_marker"]
        to_traditional("")          # 先載入 OpenCC 字典，第一句不用多等

    def _one(self, pcm: np.ndarray, sr: int, context: str, timeout: float) -> str:
        body = {
            "prompt": {"prompt_string": build_prompt(self.marker, self.language, context),
                       "multimodal_data": [base64.b64encode(write_wav(pcm, sr)).decode()]},
            "n_predict": int(len(pcm) / sr * 12) + 48,
            "temperature": 0,
            "cache_prompt": False,
        }
        req = urllib.request.Request(f"{self.base}/completion", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            content = json.loads(r.read().decode("utf-8", "replace")).get("content", "")
        lang, text = parse_output(content, self.language)
        if lang in ("Chinese", "Cantonese"):
            text = to_traditional(text)
        return text

    def transcribe_bytes(self, wav_bytes: bytes, *, prompt: str = "",
                         timeout: float = 120.0) -> dict:
        """prompt＝前文（已打出的文字），放在 system 當上下文。"""
        if not self.alive or not self.marker:
            raise RuntimeError("R2T2 伺服器沒在跑")
        pcm, sr = read_wav(wav_bytes)
        bounds = [0, *split_points(pcm, sr), len(pcm)]
        segs, context = [], prompt
        for a, b in zip(bounds, bounds[1:]):
            t = self._one(pcm[a:b], sr, context, timeout)
            if t:
                segs.append({"start": a / sr, "end": b / sr, "text": t})
                context = (context + t)[-120:]
        return {"text": "".join(s["text"] for s in segs), "segments": segs}
