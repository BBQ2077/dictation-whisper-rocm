"""量測各 host API 的 ATR2100x 實際送進來的取樣數與牆鐘時間是否一致。"""
import sys
import time

import numpy as np
import sounddevice as sd

SECS = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
apis = [a["name"] for a in sd.query_hostapis()]
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] <= 0 or "ATR2100" not in d["name"]:
        continue
    api = apis[d["hostapi"]]
    got, flags, blocks = [0], [], []

    def cb(indata, frames, t, status):
        got[0] += frames
        blocks.append(np.abs(np.frombuffer(bytes(indata), np.int16)).max())
        if status:
            flags.append(str(status))

    try:
        s = sd.RawInputStream(samplerate=48000, channels=1, dtype="int16",
                              blocksize=1024, device=i, callback=cb)
    except Exception as e:
        print(f"[{i}] {api}: open fail {e}")
        continue
    t0 = time.monotonic()
    s.start()
    time.sleep(SECS)
    s.stop(); s.close()
    wall = time.monotonic() - t0
    pk = np.array(blocks) if blocks else np.zeros(1)
    print(f"[{i}] {api:22s} wall {wall:.2f}s  got {got[0]/48000:.2f}s  "
          f"peak {pk.max()}  zero-blocks {int((pk == 0).sum())}/{len(pk)}  flags {sorted(set(flags))}")
