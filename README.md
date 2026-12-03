# Dictation — 本機語音輸入（whisper.cpp／R2T2 on AMD ROCm）

按住熱鍵說話，文字直接打進滑鼠游標所在的輸入框。可以選放開按鍵後一次出字，或邊說邊出字，也可以同時寫進 TXT。
辨識全部在本機顯示卡上跑，不連網、不需要帳號。辨識模型可選 Whisper large-v3-turbo 或 Confucius4-R2T2 Q8。

Push-to-talk dictation for Windows: hold a hotkey, speak, and the text is typed into whatever text box has focus — either after you release the key or live while you speak. Runs locally on AMD GPUs via ROCm: [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (prebuilt by [lemonade-sdk](https://github.com/lemonade-sdk/whisper.cpp-rocm)) or [Confucius4-R2T2](https://github.com/netease-youdao/Confucius4-R2T2) on [llama.cpp](https://github.com/ggml-org/llama.cpp); switch models in the UI. No internet, no account.

## 功能

- **兩種辨識模型，介面上切換**：
  - Whisper large-v3-turbo（[whisper.cpp](https://github.com/ggml-org/whisper.cpp)）
  - Confucius4-R2T2 Q8_0（網易有道，以 Qwen3-ASR-1.7B 為基礎；[llama.cpp](https://github.com/ggml-org/llama.cpp) ROCm 版執行，輸出用 [OpenCC](https://github.com/yichen0831/opencc-python) 轉台灣正體）

  只有選用的模型常駐顯示卡。切換時先結束舊的伺服器，等程序真的結束、顯示卡記憶體釋放，才載入新的；選擇會記住。
- **打進任何輸入框**：瀏覽器、聊天軟體、Word、編輯器都可以。用「貼上」（剪貼簿＋Ctrl+V，結束後還原剪貼簿）或「模擬按鍵」（不碰剪貼簿）。
- **三種出字時機**：
  - 放開後一次出：放開說話鍵才整段辨識、一次輸入。
  - 邊說邊出：A 分段：一停頓就出一段（停頓門檻預設 0.25 秒）；一直沒停頓，講到最長秒數（預設 3 秒）也會在最安靜的地方切開出字。
  - 邊說邊出：B 即時：約每秒重新辨識一次，連續兩次結果一致的部分先打出，不用停頓。
- **標點由 whisper 依語意判斷**：會出現「，」「？」「……」，不用為了標點特意停頓；輸出維持繁體中文。
- **注音等中文輸入法相容**：模擬按鍵送字時暫時切成英文鍵盤配置，打完切回原輸入法，標點不會被輸入法攔下。
- **USB 麥克風熱插拔**：開著時每 2 秒檢查一次，麥克風插上就自動接上。接上後如果 Windows 把預設播放換成麥克風的耳機孔，會自動切回原本的喇叭。
- **轉音檔**：WAV、MP3、FLAC、OGG、M4A。
- 語言：中文（預設）、英文、日文、韓文、自動偵測。

## 需求

| 項目 | 說明 |
|---|---|
| 系統 | Windows 10／11 64 位元 |
| 顯示卡 | AMD Radeon。ROCm 版本有 gfx120X（RX 9000）、gfx110X（RX 7000）、gfx1150、gfx1151；其他顯示卡可用 Vulkan 或 CPU 版 |
| Python | 3.10 以上（測試環境為 3.11） |
| 空間 | Whisper 約 2.2 GB（引擎約 0.5 GB、模型 1.6 GB）；加裝 R2T2 再約 3.2 GB（引擎約 1.2 GB、模型 2.0 GB） |
| 顯示卡記憶體 | Whisper 約 2.1 GB；R2T2 約 3.7 GB（RX 9070 實測） |

不需要另外安裝 ROCm，引擎壓縮檔已經內附 ROCm 執行環境。R2T2 的 llama.cpp 引擎共用 whisper.cpp 引擎附的 rocBLAS／hipBLAS，所以 R2T2 只支援 ROCm 版引擎。

## 安裝

1. 下載 [最新版本](https://github.com/BBQ2077/dictation-whisper-rocm/releases/latest) 的原始碼壓縮檔並解壓，或用 `git clone`。
2. 雙擊 `setup.bat`。它會：
   - 建立 `.venv`，安裝 `numpy`、`sounddevice`、`opencc-python-reimplemented`
   - 下載 [whisper.cpp v1.8.4 AMD build](https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/tag/v1.8.4)，解壓到 `bin\whisper\`
   - 下載模型 [`ggml-large-v3-turbo.bin`](https://huggingface.co/ggerganov/whisper.cpp) 到 `models\`

   不是 RX 9000 系列的話，在命令列指定引擎：

   ```
   setup.bat -Engine gfx110X      :: RX 7000
   setup.bat -Engine vulkan-x64   :: 其他顯示卡
   setup.bat -Engine cpu-x64      :: 只用 CPU（較慢）
   ```

   要用 R2T2，加上 `-R2T2`（可以之後再單獨執行，已裝好的部分會略過）：

   ```
   setup.bat -R2T2
   ```

   會下載 [llama.cpp b12224 Windows ROCm 版](https://github.com/ggml-org/llama.cpp/releases/tag/b12224) 到 `bin\llama\`，
   以及 [`Confucius4-R2T2-Q8_0.gguf`、`mmproj-Confucius4-R2T2-Q8_0.gguf`](https://huggingface.co/netease-youdao/Confucius4-R2T2-GGUF) 到 `models\r2t2\`，每個檔案都核對 SHA-256。

3. 雙擊 `run.bat` 啟動。

手動安裝也可以：把引擎壓縮檔解壓到 `bin\whisper\`（`bin\whisper\whisper-server.exe` 要存在），模型放在 `models\ggml-large-v3-turbo.bin`，再用任何裝了 `requirements.txt` 的 Python 執行 `ui.py`。

### 指定 Python 或 GPU 參數

`run.bat` 找 Python 的順序：`config\local.bat` → `.venv` → PATH 上的 `pythonw`。
要用別的 Python，或要設定 `HSA_OVERRIDE_GFX_VERSION`（顯示卡型號和 ROCm 套件不完全對應時），把 `config\local.bat.example` 複製成 `config\local.bat` 再修改。

## 操作

| 動作 | 怎麼做 |
|---|---|
| 說一句 | 滑鼠點要打字的輸入框 → 按住 **ScrollLock** → 說話 → 放開，文字出現在游標處 |
| 用按鈕說 | 先點輸入框，再按住 Dictation 的「按住說話」；轉完會自動切回剛才的視窗再輸入 |
| 出字 | 「放開後一次出」／「邊說邊出：A 分段」／「邊說邊出：B 即時」。A 可調「停頓」（0.15～0.6 秒）和「最長」（2～6 秒） |
| 貼上／模擬按鍵 | 一般用「貼上」；不吃 Ctrl+V 的程式改用「模擬按鍵」 |
| 換熱鍵 | 「說話鍵」下拉選單 →「套用」 |
| 換模型 | 「模型」下拉選單。旁邊顯示載入狀態；載入中按說話鍵不會錄音，錄音或辨識中切換會等它做完 |
| 改語言／GPU | 「語言」下拉選單、「GPU」勾選（立刻重啟辨識伺服器） |
| 麥克風 | 自動選 ATR2100x；其他麥克風從下拉選單選，選了會記住（插拔後索引變了也認得） |
| 轉音檔 | 「轉選音檔」 |
| 寫入 TXT | 勾「寫進 TXT」（預設不勾）。寫入方式「追加」或「新檔」，路徑可改；「保留(天)」1～30 天，超過的紀錄自動刪掉 |
| 其他 | 「複製全文」「存成 TXT」（文字區另存，每次選位置，不受保留天數影響）「清空」「開資料夾」 |

- 「目標：」欄位顯示文字會打進哪個視窗。
- 錄音暫存在系統暫存資料夾，辨識完就刪；程式當掉留下的，下次啟動清掉。
- 紀錄檔 `logs\*.log` 只記操作與錯誤，不記辨識內容和視窗標題；超過約 1 MB 換成 `.1`，只留一份舊的。
- 以系統管理員權限執行的視窗，Windows 不允許一般程式送按鍵進去。
- 介面設定存在 `config\ui.json`（模型、語言、GPU、麥克風、出字時機、輸入方式、TXT 選項），下次開啟沿用。
- 辨識伺服器綁在 Windows Job Object 上：Dictation 不論正常關閉、當掉或被強制結束，伺服器都會一起結束，顯示卡記憶體跟著釋放。
  啟動時只清理本資料夾 `bin\` 底下殘留的伺服器，不會動到其他程式的 whisper-server／llama-server。

## 邊說邊出字怎麼做的

- 兩種做法都把已打出的文字當成前文提示，讓分段前後的用詞和標點接得上。
  Whisper 的前文前面再加一句「以下是一段繁體中文的口語內容，有適當的標點符號。」讓輸出維持繁體；R2T2 的前文放在 system 段（官方格式），繁體由 OpenCC 轉換。
- A 分段：能量 VAD（門檻＝背景音量第 10 百分位 × 3），停頓或達最長秒數就切段送出；段尾逗號先保留，後面還有話才打出，放開時改成句號。
  打出的字不會再改，但每段較短、前後文少，比較容易聽錯字。
- B 即時：LocalAgreement-2（[ufal/whisper_streaming](https://github.com/ufal/whisper_streaming)，Macháček et al. 2023）。
  比對時忽略標點與大小寫，已打出的部分以 difflib 對齊新結果；緩衝超過 8 秒時把已打出的整段移出緩衝（需要時間軸，Whisper 有）。
  緩衝超過 12 秒仍找不到可移出的段落（R2T2 沒有時間軸，或一直沒有完整句子）時，在 6 秒後最安靜的地方切開：
  切點前的音訊整段辨識、補打還沒打的字，切點後的音訊留著繼續，已打出的字以重疊比對跳過，不會重複。
- R2T2 輸出裡的「|」是串流用的等待標記，之後是模型對還沒聽完部分的猜測，照官方做法丟掉。
- R2T2 一次最長 40 秒音訊，更長的錄音在最安靜處切成多段依序辨識。

實測（32 秒連續口語、RX 9070）：

| 模型 | 出字 | 第一次出字 | 出字間隔最長 | 放開後收尾 | 辨識次數／GPU 時間 |
|---|---|---|---|---|---|
| Whisper large-v3-turbo | A 分段（0.25 秒／3 秒） | 3.6 秒 | 3.6 秒 | 0.3 秒 | 14 次／4.0 秒 |
| Whisper large-v3-turbo | B 即時（每 1 秒） | 3.3 秒 | 3.1 秒 | 0.5 秒 | 34 次／10.6 秒 |
| R2T2 Q8_0 | B 即時（每 1 秒） | 3.1 秒 | 1.8 秒 | 0.5 秒 | 35 次／7.3 秒 |

| 模型 | 載入 | 32 秒整段一次辨識 |
|---|---|---|
| Whisper large-v3-turbo | 2.3 秒 | 0.7 秒 |
| R2T2 Q8_0 | 2.6 秒 | 0.8 秒（64 秒、切成兩段：2.3 秒） |

B 的內容最接近整段一次辨識的結果，說話連續、不太停頓的人建議用 B。
同一段口語，R2T2 保留「零點六秒」「本末倒置」等原樣用字，Whisper 會寫成「0.6秒」，偶有同音錯字；兩者都有標點。

## USB 麥克風工具

| 檔案 | 用途 |
|---|---|
| `tools\mic-redetect.bat` | USB 麥克風插著卻抓不到（「要求裝置描述元失敗」）時雙擊，跳一次系統管理員確認，自動連續重新列舉，成功就停 |
| `tools\speaker.ps1` | `save`／`restore`／`show`：記下並還原預設播放裝置 |
| `tools\usb-watch.ps1` | 記錄 USB 裝置的出現、消失與錯誤碼 |

成因與處理細節見 [docs/MIC-USB.md](docs/MIC-USB.md)。預設針對 ATR2100x，其他麥克風可用參數指定。

## 檔案

| 路徑 | 用途 |
|---|---|
| `ui.py` | 主視窗（Tkinter） |
| `record.py` | 錄音與 whisper-cli 呼叫（可單獨用命令列測試） |
| `live.py` | 邊說邊出字：A 分段、B 即時 |
| `whisper_srv.py` | 辨識伺服器生命週期（共用）＋ whisper-server |
| `r2t2_srv.py` | R2T2：llama-server、官方提示詞格式、長音訊切段、OpenCC 轉繁 |
| `engines.py` | 模型清單與切換 |
| `procutil.py` | Job Object、只清理本資料夾 `bin\` 底下的殘留伺服器、找空的 port |
| `punct.py` | 中文標點正規化 |
| `hotkey.py` | 全域按住式熱鍵 |
| `textout.py` | 文字注入：剪貼簿貼上／SendInput 模擬按鍵 |
| `winfocus.py` | 追蹤使用中的視窗、切回前景 |
| `run.bat`／`run-console.bat` | 啟動／除錯啟動（保留主控台視窗） |
| `setup.bat`／`setup.ps1` | 安裝 |
| `tests\` | 注入、輸入法、邊說邊出的自動測試（測試音檔說明見 `tests\fixtures\README.md`） |

執行時產生、不在版本庫裡：`bin\`、`models\`、`out\`（勾「寫進 TXT」時的聽寫紀錄）、`logs\`、`config\ui.json`、`config\speaker.txt`。

## 測試

| 測試 | 內容 |
|---|---|
| `tests\inject_test.py` | 前景直接貼上、模擬按鍵、從 Dictation 切回再貼上 |
| `tests\ime_test.py fixed` | 模擬按鍵 × 注音輸入法：送出含全形標點的句子，讀回比對（Chrome 暫存設定檔，不登入、不同步，測完刪除） |
| `tests\unit_test.py` | 不需顯示卡：R2T2 提示詞與輸出解析、長音訊切段、B 即時切開後不重複不漏字 |
| `tests\live_test.py both` | 錄音檔以實際速度餵入，列出每段出字時間（需要另一個 whisper-server，預設 port 18081；`--engine r2t2` 會自己啟動 R2T2） |
| `tests\switch_test.py` | 真的 UI：Whisper → R2T2 → 連續快速切換，確認同時只有一個伺服器、顯示卡記憶體沒有疊加、設定記住；關 UI 與強制結束 UI 後伺服器都會結束 |
| `tests\live_ui_test.py` | 真的 UI × Chrome 輸入框，A／B × 貼上／模擬按鍵四種組合，比對輸入框內容與程式記錄的全文 |

測試用的 whisper-server：

```
set HSA_OVERRIDE_GFX_VERSION=12000000
bin\whisper\whisper-server.exe -m models\ggml-large-v3-turbo.bin -l zh -t 8 --host 127.0.0.1 --port 18081
```

## 授權

MIT。whisper.cpp、llama.cpp 與 OpenAI Whisper 模型權重也是 MIT 授權；OpenCC 是 Apache-2.0。

Confucius4-R2T2 模型權重不在本專案內，由 `setup.bat -R2T2` 從 Hugging Face 下載，適用網易有道的
[NetEase Youdao Model Use License Agreement](https://github.com/netease-youdao/Confucius4-R2T2/blob/master/MODEL_LICENSE)。
