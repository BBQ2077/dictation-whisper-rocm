"""離線單元測試（不需要 GPU 或伺服器）：python -m unittest tests.unit_test"""
import datetime as dt
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import live      # noqa: E402
import r2t2_srv  # noqa: E402
import record    # noqa: E402
import ui        # noqa: E402


class R2T2Format(unittest.TestCase):
    def test_prompt_with_language(self):
        p = r2t2_srv.build_prompt("<M>", "zh", "前文")
        self.assertEqual(p, "<|im_start|>system\n前文<|im_end|>\n<|im_start|>user\n<M><|im_end|>\n"
                            "<|im_start|>assistant\nlanguage Chinese<asr_text>")

    def test_prompt_auto(self):
        self.assertTrue(r2t2_srv.build_prompt("<M>", "auto").endswith("<|im_start|>assistant\n"))

    def test_parse(self):
        self.assertEqual(r2t2_srv.parse_output("你好，世界", "zh"), ("Chinese", "你好，世界"))
        self.assertEqual(r2t2_srv.parse_output("language English<asr_text>hello", "auto"),
                         ("English", "hello"))
        # 「|」後面是還沒聽完的猜測
        self.assertEqual(r2t2_srv.parse_output("就是我说话是|连", "zh")[1], "就是我说话是")

    def test_traditional(self):
        self.assertEqual(r2t2_srv.to_traditional("软件信息"), "軟體資訊")

    def test_split_long_audio(self):
        sr = 16000
        pcm = (np.random.default_rng(0).standard_normal(sr * 100) * 3000).astype(np.int16)
        pcm[sr * 35:sr * 35 + 800] = 0                    # 35 秒處有一段靜音
        cuts = r2t2_srv.split_points(pcm, sr, 40.0)
        self.assertEqual(len(cuts), 2)
        self.assertLess(abs(cuts[0] - sr * 35 - 400), 480)
        bounds = [0, *cuts, len(pcm)]
        self.assertTrue(all(0 < b - a <= sr * 40 for a, b in zip(bounds, bounds[1:])))
        self.assertEqual(r2t2_srv.split_points(pcm[:sr * 30], sr, 40.0), [])

    def test_wav_roundtrip(self):
        pcm = np.arange(-500, 500, dtype=np.int16)
        back, sr = r2t2_srv.read_wav(r2t2_srv.write_wav(pcm, 16000))
        self.assertEqual(sr, 16000)
        self.assertTrue(np.array_equal(back, pcm))


class AgreeFlush(unittest.TestCase):
    """B 即時：沒有時間軸的引擎每 12 秒在停頓處切開，切點前後的字不能重複也不能漏。"""

    CH = 4000                                  # 每個字 0.25 秒

    def _run(self, n_chars: int, speculate: bool) -> str:
        chars = [chr(0x4E00 + i) for i in range(n_chars)]
        lead = np.zeros(16000 * 3, np.int16)      # 開頭 3 秒靜音，讓音量門檻穩定
        body = np.concatenate([np.full(self.CH, 1000 + 10 * i, np.int16) for i in range(n_chars)])
        src = np.concatenate([lead, body])

        def asr(pcm, prompt):
            idx = []
            for v in pcm[pcm > 0]:
                i = (int(v) - 1000) // 10
                if not idx or idx[-1] != i:
                    idx.append(i)
            # 模型常把切點上只聽到一半的下一個字也猜出來
            if speculate and idx and idx[-1] + 1 < n_chars:
                idx.append(idx[-1] + 1)
            return [(0.0, len(pcm) / 16000, "".join(chars[i] for i in idx))] if idx else []

        pos = [0]
        sess = None

        def pull():
            if pos[0] >= len(src):
                sess.finish()
                return b""
            b = src[pos[0]:pos[0] + 1600].tobytes()
            pos[0] += 1600
            return b

        out = []
        sess = live.LiveSession(mode="agree", src_rate=16000, pull=pull, transcribe=asr,
                                emit=lambda p: None, done=out.append, default_prompt="")
        sess.start()
        sess.join(60)
        return out[0], "".join(chars)

    def test_no_duplicate_after_flush(self):
        got, want = self._run(100, speculate=True)
        self.assertEqual(got.rstrip("。"), want)

    def test_no_loss_without_speculation(self):
        got, want = self._run(100, speculate=False)
        self.assertEqual(got.rstrip("。"), want)

    def test_overlap(self):
        self.assertEqual(live._overlap("然後就是有個", "就是有個設定"), 4)
        self.assertEqual(live._overlap("然後", "設定"), 0)
        self.assertEqual(live._overlap("個", "個設定"), 0)     # 1 個字不算



class Files(unittest.TestCase):
    """聽寫紀錄只留 N 天、錄音暫存會清、紀錄檔輪替。"""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, ignore_errors=True))

    def test_prune_append_file(self):
        p = self.d / "dictation.txt"
        p.write_text("[2026-11-01 10:00:00] 舊的一筆\n第二行\n[2026-11-29 09:00:00] 新的\n", encoding="utf-8")
        n = ui.prune_txt(p, 7, now=dt.datetime(2026, 12, 3))
        self.assertEqual(n, 1)
        self.assertEqual(p.read_text(encoding="utf-8"), "[2026-11-29 09:00:00] 新的\n")
        self.assertEqual(ui.prune_txt(p, 1, now=dt.datetime(2026, 12, 3)), 1)
        self.assertFalse(p.exists())                       # 全部過期：檔案刪掉

    def test_prune_new_files_only_ours(self):
        p = self.d / "dictation.txt"
        old, new = self.d / "dictation-20261101-100000.txt", self.d / "dictation-20261202-100000.txt"
        other = self.d / "dictation-notes.txt"
        for f in (old, new, other):
            f.write_text("x", encoding="utf-8")
        self.assertEqual(ui.prune_txt(p, 7, now=dt.datetime(2026, 12, 3)), 1)
        self.assertEqual(sorted(f.name for f in self.d.iterdir()), sorted([new.name, other.name]))

    def test_rotate(self):
        p = self.d / "ui.log"
        p.write_bytes(b"x" * 20)
        ui.rotate(p, limit=10)
        self.assertFalse(p.exists())
        self.assertEqual((self.d / "ui.log.1").read_bytes(), b"x" * 20)
        p.write_bytes(b"y" * 5)
        ui.rotate(p, limit=10)
        self.assertTrue(p.exists())

    def test_temp_wav_cleanup(self):
        w = record.temp_wav()
        self.assertTrue(w.name.startswith(record.TMP_PREFIX) and w.exists())
        self.assertEqual(record.clean_stale(), 0)          # 剛建立的不刪（可能另一個視窗正在用）
        os.utime(w, (time.time() - 7200, time.time() - 7200))
        self.assertGreaterEqual(record.clean_stale(), 1)
        self.assertFalse(w.exists())
        record.remove(w)                                   # 不存在也不出錯

    def test_incremental_rms(self):
        rng = np.random.default_rng(1)
        s = live.LiveSession(mode="agree", src_rate=48000, pull=lambda: b"", transcribe=lambda p, t: [],
                             emit=lambda p: None, done=lambda t: None)
        chunks = [rng.integers(-3000, 3000, n, dtype=np.int16).tobytes() for n in (1000, 3072, 777, 4800, 2048)]
        for c in chunks:
            s.pull = lambda c=c: c
            s._take()
        s._drop(5 * live.FRAME)
        s.pull = lambda: rng.integers(-3000, 3000, 3000, dtype=np.int16).tobytes()
        s._take()
        np.testing.assert_allclose(s.rms, s.vad.rms(s.buf), rtol=1e-6)


if __name__ == "__main__":
    unittest.main()
