# livesub-jp2tw

**日文影片 → 即時繁體中文字幕 · Mac 本機執行 · 免費不需 API**

**Live Traditional Chinese (Taiwan) subtitles for any Japanese audio playing on your Mac.**
Works over any app or website, even full-screen video. Runs 100% on your Mac: no cloud, no API keys, no cost.

![livesub preview](docs/preview.png)

[繁體中文說明在下方 ↓](#繁體中文) · [What's new](#whats-new-in-v14)

```
Mac audio ──► Whisper (speech → Japanese text) ──► Qwen via Ollama (Japanese → 繁中) ──► floating subtitle bar
```

## Features

- **Any source.** Browser, video player, streaming app: if your Mac plays it, livesub can subtitle it.
- **Floating subtitle bar** that stays on top of full-screen video. Drag it anywhere.
- **Seeking never breaks it.** It listens to what's playing now, so skipping around is fine.
- **Menu bar controls:** font size, show/hide the Japanese line, video genre, user guide.
- **Shortcut ⌃⌥S** opens the menu anywhere (handy when the menu bar icon hides behind the notch).
- **Remembers your settings** between sessions.
- **Private.** Audio never leaves your Mac.

## Requirements

- Mac with Apple Silicon (M1 or newer). Developed on an M2 Pro with 16 GB RAM, macOS Tahoe.
- macOS 13 or newer
- About 8 GB of free disk space for the two AI models
- Apple Command Line Tools (setup will prompt you to install them if they're missing)

## Install

```bash
git clone https://github.com/yukueiw/livesub-jp2tw.git
cd livesub-jp2tw
bash setup_live.sh
```

Or download the ZIP from GitHub, unzip it, and run `bash setup_live.sh` inside the folder.

Setup installs [Homebrew](https://brew.sh), [uv](https://github.com/astral-sh/uv) and [Ollama](https://ollama.com) if needed, builds the helpers, downloads the models (~1.6 GB + ~5 GB), and creates **Livesub.app** in `~/Applications`. It is safe to run again: anything already installed is skipped.

## First run

1. Double-click **Livesub** (in `~/Applications`, or search Spotlight).
2. macOS will ask to allow Livesub to **record screen & system audio**. Allow it, quit Livesub, and open it again.
   livesub only uses this permission to hear audio. It records no video and uploads nothing.
3. Play a Japanese video. Subtitles appear about 2–3 seconds after each sentence.

If no permission prompt appears: System Settings → Privacy & Security → Screen & System Audio Recording → **+** → choose `~/Applications/Livesub.app`.

## Using it

| Action | How |
|---|---|
| Open the menu | Click the speech-bubble icon in the menu bar, press **⌃⌥S**, or right-click the subtitle bar |
| Choose a genre | Menu → 影片類型: drama, anime, variety. Adjusts the translation tone |
| Fast mode | Menu → 快速模式: subtitles sooner, occasionally shorter sentences |
| Bigger/smaller text, hide Japanese | Menu |
| Move the subtitles | Drag the bar |
| Quit | Menu → 結束 livesub |

Advanced: run it from Terminal to see timings and use options:

```bash
livesub --genre anime          # drama (default), anime, variety
livesub --size 36 --no-ja      # bigger text, Chinese only
livesub --no-translate         # Japanese subtitles only
livesub --fast                 # fast mode: subtitles sooner
livesub --hearing kotoba       # try the Japanese-specialized speech model
livesub --model qwen3:14b      # use another Ollama model for translation
```

## How it works

| Part | What it does |
|---|---|
| `audiotap.swift` | Captures system audio with ScreenCaptureKit |
| `livesub.py` | Cuts audio into sentences, transcribes, translates, filters noise |
| `overlay.swift` | Floating subtitle bar and menu bar menu |
| `guide.html` | User guide (opens from the menu) |
| `setup_live.sh` | Installs everything and builds Livesub.app |

Models:
- **Speech:** [Whisper large-v3-turbo](https://huggingface.co/mlx-community/whisper-large-v3-turbo) on [MLX](https://github.com/ml-explore/mlx)
- **Translation:** [Qwen3 8B](https://ollama.com/library/qwen3) through Ollama, then [OpenCC](https://github.com/BYVoid/OpenCC) to make sure every character is Traditional

## Privacy

- Everything runs locally. No audio, text or usage data is sent anywhere.
- Each session's transcript is saved **on your Mac** in `~/Subtitles/` for your own reference. Delete it any time.
- No accounts, analytics or API keys.

## Limitations

- Local models are smaller than cloud AI, so expect occasional mishearings and awkward translations, especially with loud background music or overlapping speakers.
- There's a delay of about 2–3 seconds, because it waits for each sentence to finish.
- AI runs on your Mac, so expect more fan noise and battery use while it's running.

## Uninstall

```bash
rm -rf ~/.livesub ~/Applications/Livesub.app ~/.local/bin/livesub
tccutil reset ScreenCapture local.livesub.app
ollama rm qwen3:8b                                   # translation model
rm -rf ~/.cache/huggingface/hub/models--mlx-community--whisper-large-v3-turbo   # speech model
```

## What's new in v1.4

- **v1.4.1:** fewer chopped sentences in fast mode, no more gaps in the Chinese line, and fast mode retries with full instructions instead of ever showing Japanese.
- **Fast mode** (menu → 快速模式): subtitles appear sooner by using a shorter translation prompt, less context and a shorter wait for unfinished sentences. Toggle it any time; it's remembered.

## What's new in v1.3

- **Double-click app.** Livesub.app with its own icon, no Terminal needed
- **Menu anywhere:** shortcut ⌃⌥S, right-click the subtitle bar, and the menu bar icon remembers its position
- **Genre picker in the menu**, applied instantly and remembered between sessions
- **Better sentences:** waits for unfinished sentences, splits two speakers, keeps questions as questions
- **Better hearing:** uses recent lines as context, so names and terms stay consistent
- **Cleaner output:** filters noise, breathing sounds and Whisper "hallucinations" (mixed-language gibberish); never shows English or Japanese in the Chinese line
- **Self-healing:** restarts Ollama automatically if it stops
- **Timing shown** for each line in Terminal and the log; version number shown at startup

## License

MIT. See [LICENSE](LICENSE). The models are downloaded from their official sources under their own licenses (Whisper: MIT, Qwen3: Apache 2.0).

---

## 繁體中文

**livesub：讓 Mac 上任何日文聲音，即時變成繁體中文字幕。**
任何 App、任何網站、全螢幕都能用。全部在你的 Mac 上執行，不用網路 API，也不用付費。

**安裝**

```bash
git clone https://github.com/yukueiw/livesub-jp2tw.git
cd livesub-jp2tw
bash setup_live.sh
```

**使用**

1. 雙擊「應用程式」裡的 **Livesub**。
2. 第一次會問要不要允許錄製螢幕與系統音訊。按允許，然後結束 Livesub 再打開一次。（只用來聽聲音，不錄影、不上傳。）
3. 播放日文影片，每句話說完後大約 2–3 秒出現字幕。

**選單**：點選單列的字幕圖示、按 **⌃⌥S**，或在字幕條上按右鍵。可以調整影片類型、字體大小、顯示日文原文、看使用說明。設定會自動記住。

**隱私**：全部在本機執行，不會傳送任何資料。每次的字幕記錄只存在你的 Mac 上（`~/Subtitles/`）。

**授權**：MIT。
