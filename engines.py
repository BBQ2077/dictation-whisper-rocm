"""可選的辨識模型。UI 的「模型」下拉選單從這裡列出；選擇存在 config\\ui.json 的 model。"""
from __future__ import annotations

import r2t2_srv
import whisper_srv

DEFAULT = "whisper"
LABELS = {
    "whisper": "Whisper large-v3-turbo",
    "r2t2": "R2T2 Q8（Confucius4）",
}
SHORT = {"whisper": "Whisper", "r2t2": "R2T2"}


def key_of(label: str) -> str:
    return next((k for k, v in LABELS.items() if v == label), DEFAULT)


def make(key: str, *, language: str, gpu: bool) -> whisper_srv.ManagedServer:
    # 每次都從模組取類別（測試會把 whisper_srv.WhisperServer 換成假的）
    if key == "r2t2":
        return r2t2_srv.R2T2Server(language=language, gpu=gpu)
    return whisper_srv.WhisperServer(language=language, gpu=gpu)
