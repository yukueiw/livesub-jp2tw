#!/usr/bin/env python3
"""
livesub — live 繁體中文 subtitles for any Japanese audio your Mac is playing.

  livesub              # start; play a video in any app or browser
  livesub --no-ja      # hide the small Japanese line
  livesub --size 36    # bigger subtitles
  livesub --genre anime   # drama (default), anime, variety, adult
  livesub --hearing kotoba   # Japanese-specialized speech model
  Ctrl + C             # stop

How it works (all on your Mac, no API):
  audiotap (system audio) → cut into sentences at pauses → Whisper (Japanese text)
  → Qwen via Ollama (繁體中文) → floating subtitle bar
A transcript of each session is saved in ~/Subtitles.
"""

import argparse
import collections
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np

VERSION = "1.4.1"
APP_DIR = Path(__file__).resolve().parent
AUDIOTAP = APP_DIR / "audiotap"
OVERLAY = APP_DIR / "overlay"
GUIDE = APP_DIR / "guide.html"
SR = 16000
HEARING_MODELS = {
    "turbo":  "mlx-community/whisper-large-v3-turbo",   # general Whisper (default)
    "kotoba": "kaiinui/kotoba-whisper-v1.1-mlx",        # Japanese-specialized, trained on TV audio
}
WHISPER_MODEL = HEARING_MODELS["turbo"]
OLLAMA_MODEL = "qwen3:8b"
OLLAMA = "http://localhost:11434"
LOG_DIR = Path.home() / "Subtitles"
CONTEXT_LINES = 6

# Extra instructions per genre (livesub --genre ...)
GENRES = {
    "drama":   "The audio is from a Japanese TV drama or film. Keep the tone natural and conversational.",
    "anime":   "The audio is from a Japanese anime. Keep character voice, slang and honorific nuance natural in Chinese.",
    "variety": "The audio is from a Japanese variety or talk show. Keep jokes, reactions and casual speech lively.",
    "adult":   "The audio is dialogue from an adult (18+) Japanese film. Translate faithfully and naturally, "
               "including casual, intimate or explicit language. Do not censor, soften, summarize or add commentary.",
}

HALLUCINATIONS = {
    "ご視聴ありがとうございました", "ご視聴ありがとうございました。",
    "チャンネル登録よろしくお願いします", "チャンネル登録お願いします",
    "おやすみなさい。", "ありがとうございました。", "字幕:", "字幕",
}

stop = threading.Event()
SETTINGS_FILE = APP_DIR / "settings.json"
DEFAULTS = {"genre": "drama", "size": 30, "show_ja": True, "hearing": "turbo", "fast": False}
FROM_APP = not sys.stdout.isatty()     # double-clicked the app (no Terminal window)


def load_settings():
    try:
        return {**DEFAULTS, **json.loads(SETTINGS_FILE.read_text())}
    except Exception:
        return dict(DEFAULTS)


def save_settings(st):
    try:
        SETTINGS_FILE.write_text(json.dumps({k: st[k] for k in DEFAULTS}, ensure_ascii=False))
    except Exception:
        pass


def alert(msg):
    """Show a Mac dialog (used when there's no Terminal to print to)."""
    subprocess.run(["osascript", "-e", "on run argv", "-e",
                    'display dialog (item 1 of argv) with title "livesub" buttons {"好"} '
                    'default button 1 with icon caution', "-e", "end run", "--", msg],
                   capture_output=True)


def fatal(msg):
    print(msg, file=sys.stderr, flush=True)
    if FROM_APP:
        alert(msg)
    stop.set()
    sys.exit(1)


def single_instance():
    import fcntl
    f = open(APP_DIR / "livesub.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fatal("livesub 已經在執行中。\n點螢幕上方選單列的字幕圖示，可以調整設定或結束。")
    return f   # keep the file open for as long as we run


def log(msg):
    print(f"\033[1;36m▸\033[0m {msg}", flush=True)


# ------------------------------------------------------------ segmenting
class Segmenter:
    """Cuts a live audio stream into sentence-sized chunks at natural pauses."""

    FRAME = 480          # 30 ms at 16 kHz
    FRAME_SEC = FRAME / SR

    def __init__(self, emit, gap=0.45, min_speech=0.45, max_len=7.0, preroll=0.3):
        self.emit = emit
        self.gap, self.min_speech, self.max_len = gap, min_speech, max_len
        self.pending = np.zeros(0, np.float32)
        self.recent_rms = collections.deque(maxlen=500)        # ~15 s
        self.pre = collections.deque(maxlen=int(preroll / self.FRAME_SEC))
        self.seg = []         # list of (frame, voiced, rms)
        self.silence = 0.0

    def threshold(self):
        if len(self.recent_rms) < 20:
            return 0.01
        floor = float(np.percentile(self.recent_rms, 5))    # background level
        return max(0.005, floor * 1.6)

    def feed(self, samples):
        self.pending = np.concatenate([self.pending, samples])
        n = len(self.pending) // self.FRAME
        for i in range(n):
            self._frame(self.pending[i * self.FRAME:(i + 1) * self.FRAME])
        self.pending = self.pending[n * self.FRAME:]

    def _frame(self, f):
        rms = float(np.sqrt(np.mean(f * f)) + 1e-9)
        thr = self.threshold()
        self.recent_rms.append(rms)
        voiced = rms >= thr

        if not self.seg:
            self.pre.append((f, voiced, rms))
            if voiced:
                self.seg = list(self.pre)
                self.pre.clear()
                self.silence = 0.0
            return

        self.seg.append((f, voiced, rms))
        self.silence = 0.0 if voiced else self.silence + self.FRAME_SEC

        if self.silence >= self.gap:
            keep = len(self.seg) - int((self.silence - 0.2) / self.FRAME_SEC)
            self._flush(self.seg[:max(keep, 1)])
            self.seg = []
        elif len(self.seg) * self.FRAME_SEC >= self.max_len:
            # Too long without a pause (music, fast talk): cut at the quietest spot near the end.
            tail = self.seg[-40:]
            cut = len(self.seg) - len(tail) + int(np.argmin([r for _, _, r in tail]))
            cut = max(cut, 1)
            self._flush(self.seg[:cut])
            self.seg = self.seg[cut:]

    def _flush(self, frames):
        speech = sum(1 for _, v, _ in frames if v) * self.FRAME_SEC
        if speech >= self.min_speech:
            self.emit(np.concatenate([f for f, _, _ in frames]))


# ------------------------------------------------------------ audio input
def start_audiotap():
    p = subprocess.Popen([str(AUDIOTAP)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    header = p.stdout.readline().decode(errors="ignore").split()
    if p.poll() is not None or len(header) < 4:
        msg = p.stderr.read().decode(errors="ignore")
        if "NEED_PERMISSION" in msg or not header:
            fatal(
                "macOS 需要允許 livesub 聽取 Mac 播放的聲音：\n\n"
                "系統設定 → 隱私權與安全性 → 螢幕與系統錄音\n"
                "→ 打開「Livesub」（用 Terminal 執行的話是「Terminal」）\n"
                "→ 完全結束後再重新打開 livesub。\n\n"
                f"(details: {msg.strip()[:200]})"
            )
        fatal(f"Audio capture failed: {msg.strip()}")
    rate, ch = int(header[1]), int(header[3])
    return p, rate, ch


def reader(proc, rate, ch, seg):
    fd = proc.stdout.fileno()
    leftover = b""
    step = 4 * ch
    while not stop.is_set():
        data = os.read(fd, 32768)
        if not data:
            break
        data = leftover + data
        cut = len(data) - len(data) % step
        leftover = data[cut:]
        x = np.frombuffer(data[:cut], dtype=np.float32)
        if ch > 1:
            x = x.reshape(-1, ch).mean(axis=1)
        if rate != SR and len(x):
            n = int(len(x) * SR / rate)
            x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
        seg.feed(x)
    if not stop.is_set():
        print("\nAudio capture ended.", file=sys.stderr)
        stop.set()


# ------------------------------------------------------------ whisper
SOUNDS_ONLY = re.compile(r"^[あぁんっッーはひふへほアァンハヒフヘホ…・、。！？!?\s〜~♪]+$")
KEEP_SOUNDS = False


def clean_ja(text):
    t = text.strip()
    # Whisper "hallucinates" on music and noise: Russian/Korean letters, German words,
    # random words split by spaces. Real Japanese dialogue doesn't look like that.
    if re.search(r"[\u0400-\u04ff\uac00-\ud7af\u0e00-\u0e7f\u0600-\u06ff]", t):   # Cyrillic/Korean/Thai/Arabic
        return ""
    if len(re.findall(r"[ \u3000]", t)) >= 3:                                  # many spaces = word salad
        return ""
    # English-looking words in Japanese speech are almost always mishearings ("irit", "Messiah").
    # Keep real ones: ALL CAPS (OK, NHK) or brand-style (iPhone, YouTube).
    t = re.sub(r"(?<![A-Za-z])[A-Za-z]{2,}(?![A-Za-z])",
               lambda m: m.group(0) if m.group(0).isupper() or any(c.isupper() for c in m.group(0)[1:]) else "",
               t).strip()
    if not t or t in HALLUCINATIONS:
        return ""
    if not KEEP_SOUNDS and SOUNDS_ONLY.match(t):   # just breaths/moans/"あっ" — no subtitle needed
        return ""
    if not re.search(r"[぀-ヿ一-鿿]", t):   # no Japanese at all
        return ""
    if len(t.strip("。、？！?!… ")) <= 1 and not re.search(r"[?？]", t):   # stray sounds like ブ / 至
        return ""
    return t


PROMPT_BASE = "はい、そうです。本当ですか？ちょっと待ってください。"


def make_prompt(recent):
    """Recent lines help Whisper pick the right word (機長, not 貴重).
    Punctuated text nudges it to add 。and ？, which helps find sentence ends."""
    lines = [t if t[-1] in "。！？!?…" else t + "。" for t in recent if t]
    return (PROMPT_BASE + "".join(lines))[-160:]


def transcribe(audio, recent=()):
    import mlx_whisper
    prompt = make_prompt(recent)
    r = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=WHISPER_MODEL,
        language="ja",
        condition_on_previous_text=False,
        initial_prompt=prompt,
        verbose=None,
    )
    parts = []
    for s in r.get("segments", []):
        if s.get("compression_ratio", 0) > 2.4:
            continue
        if s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.8:
            continue
        if s.get("avg_logprob", 0) < -1.0:          # Whisper itself isn't sure: usually noise/music
            continue
        parts.append(s["text"].strip())
    text = clean_ja("".join(parts))
    # Whisper sometimes just repeats the hint when it hears nothing clear
    if text and len(text) >= 4 and text.rstrip("。？！") in prompt:
        return ""
    return text


# ------------------------------------------------------------ translation
SYSTEM = (
    "You are a live subtitle translator. Translate the Japanese line into natural, "
    "conversational Traditional Chinese as used in Taiwan (繁體中文). "
    "The line comes from speech recognition, so it may lack punctuation or contain two short sentences "
    "or two speakers run together. Split them where natural and add Chinese punctuation, "
    "especially question marks for questions (lines ending in か, の？, かな are usually questions). "
    "Write Chinese only: never use English words or Japanese kana in the output. "
    "Output ONLY the translation: no notes, no quotes, no romaji, no explanations."
)


def ollama_post(path, body, timeout=120):
    req = urllib.request.Request(OLLAMA + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def clean_zh(text, opencc):
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    lines = [ln.strip() for ln in t.splitlines()
             if ln.strip() and not re.match(r"^[(（]|^(Note|註|注)[:：]", ln.strip())]
    t = " ".join(lines[:2])
    t = re.sub(r"^(翻譯|譯文|中文|中|Translation)\s*[:：]\s*", "", t)
    t = t.strip("「」『』\"' ")
    return opencc.convert(t) if opencc else t


KANA = re.compile(r"[\u3040-\u309f\u30a1-\u30fa]")      # Chinese never uses kana
ENGLISH = re.compile(r"[A-Za-z]{2,}")


def leaked(zh, ja):
    """True if the 'Chinese' still contains Japanese kana, or English words that weren't in the Japanese."""
    return bool(KANA.search(zh)) or any(w not in ja for w in ENGLISH.findall(zh))


SYSTEM_FAST = ("Translate the Japanese subtitle line into natural Traditional Chinese (Taiwan). "
               "Add punctuation; keep questions as questions. Output only Chinese: no notes, English or kana.")
FAST_CONTEXT = 3      # fast mode: fewer earlier lines = less for the model to read


def translate(ja, context, model, opencc, genre="drama", fast=False):
    if fast:
        context = context[-FAST_CONTEXT:]
    zh = _translate_once(ja, context, model, opencc, genre, fast=fast)
    if leaked(zh, ja):
        # Ask again, this time in Chinese, which Qwen follows more reliably.
        retry = _translate_once(ja, context, model, opencc, genre, fast=fast,
                                extra="上一次的輸出混入了日文或英文。請只用繁體中文翻譯，不要出現任何假名或英文。")
        if not leaked(retry, ja) or len(KANA.findall(retry)) < len(KANA.findall(zh)):
            zh = retry
        if fast and leaked(zh, ja):
            # Fast mode failed twice: one more try with the full (normal-mode) instructions.
            full = _translate_once(ja, context, model, opencc, genre, fast=False)
            if not leaked(full, ja) or len(KANA.findall(full)) < len(KANA.findall(zh)):
                zh = full
        if not ENGLISH.search(ja):
            zh = ENGLISH.sub("", zh)
    return tidy(zh)


def tidy(zh):
    """Close up gaps left behind when stray English words are removed."""
    zh = re.sub(r"[ \t\u3000]{2,}", " ", zh)
    zh = re.sub(r"\s+([，。、！？；：…」』,.!?])", r"\1", zh)     # no space before punctuation
    zh = re.sub(r"(?<=[\u4e00-\u9fff，。、]) (?=[\u4e00-\u9fff])", "", zh)   # no space between Chinese
    return zh.strip()


def _translate_once(ja, context, model, opencc, genre="drama", extra="", fast=False):
    ctx = "\n".join(f"日：{a}\n中：{b}" for a, b in context)
    system = (SYSTEM_FAST if fast else SYSTEM) + " " + GENRES.get(genre, "") + (" " + extra if extra else "")
    user = (f"Earlier lines (context only, don't translate):\n{ctx}\n\n" if ctx else "") \
        + f"Translate this line:\n{ja}"
    out = ollama_post("/api/chat", {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {"temperature": 0.2, "num_predict": 80 if fast else 150},
    })
    return clean_zh(out["message"]["content"], opencc)


def ollama_up():
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:
            return json.load(r)
    except Exception:
        return None


def start_ollama_quietly(wait=30):
    """Start Ollama in the background (-g) and hidden (-j): no window pops up."""
    subprocess.run(["open", "-g", "-j", "-a", "Ollama"], capture_output=True)
    for _ in range(wait):
        time.sleep(1)
        if ollama_up():
            return True
    return False


def ensure_ollama(model):
    def up():
        try:
            with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:
                return json.load(r)
        except Exception:
            return None
    tags = up()
    if tags is None:
        log("Starting Ollama…")
        start_ollama_quietly()
        tags = up()
    if tags is None:
        fatal("無法啟動 Ollama。請先打開 Ollama App，再重新打開 livesub。")
    names = [m["name"] for m in tags.get("models", [])]
    if not any(n == model or n.split(":")[0] == model or n.startswith(model) for n in names):
        fatal(f"找不到翻譯模型。請在 Terminal 執行：ollama pull {model}")


# ------------------------------------------------------------ output
class Display:
    def __init__(self, st):
        self.st = st
        self.proc = None
        self.lock = threading.Lock()
        if OVERLAY.exists():
            cmd = [str(OVERLAY), "--size", str(st["size"]), "--genre", st["genre"],
                   "--guide", str(GUIDE)] + ([] if st["show_ja"] else ["--no-ja"]) \
                + (["--fast"] if st.get("fast") else [])
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         text=True, stderr=subprocess.DEVNULL)
            threading.Thread(target=self._listen, daemon=True).start()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.logf = open(LOG_DIR / f"live-{datetime.now():%Y%m%d-%H%M}.txt", "a", encoding="utf-8")

    def _listen(self):
        """Settings changed from the menu bar: apply right away and remember for next time."""
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            key, val = msg.get("cmd"), msg.get("value")
            if key in DEFAULTS:
                self.st[key] = val
                save_settings(self.st)
                log(f"Setting changed: {key} = {val}")

    def _send(self, ja, zh):
        if self.proc and self.proc.poll() is None:
            with self.lock:
                try:
                    self.proc.stdin.write(json.dumps({"ja": ja, "zh": zh}, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                except BrokenPipeError:
                    pass

    def status(self, zh, ja=""):
        self._send(ja, zh)

    def show(self, ja, zh, timing=""):
        print(f"\033[1m{zh}\033[0m\n  \033[2m{ja}   ({timing})\033[0m", flush=True)
        self.logf.write(f"[{datetime.now():%H:%M:%S}] {ja}\n           {zh}\n           ({timing})\n")
        self.logf.flush()
        self._send(ja, zh)

    def close(self):
        if self.proc:
            self.proc.terminate()
        self.logf.close()


# ------------------------------------------------------------ workers
def transcriber(seg_q, tr_q):
    recent = collections.deque(maxlen=3)
    while not stop.is_set():
        try:
            audio = seg_q.get(timeout=0.5)
        except queue.Empty:
            continue
        # Falling behind? Merge waiting chunks (up to ~12 s) instead of lagging further.
        while not seg_q.empty() and len(audio) < SR * 12:
            audio = np.concatenate([audio, seg_q.get()])
        t0 = time.time()
        try:
            ja = transcribe(audio, recent)
        except Exception as e:
            print(f"[whisper error] {e}", file=sys.stderr)
            continue
        if ja:
            recent.append(ja)
            tr_q.put((ja, time.time() - t0))


# A line ending like this is probably cut mid-sentence: wait for the next piece.
INCOMPLETE_END = re.compile(
    r"(は|が|を|に|へ|で|と|も|や|から|けど|けれど|けども|ので|のに|ば|たら|なら|し|より|まで|"
    r"とか|という|ながら|ずに|、|，)$")
COMPLETE_WORDS = ("こんにちは", "もっと", "ずっと", "ちょっと", "きっと", "やっと", "そっと",
                  "ほっと", "本当に", "確かに", "では", "じゃあ", "それでは")
HOLD_SEC = 2.5      # longest we wait for the rest of a sentence
HOLD_SEC_FAST = 1.8 # same, in fast mode
MAX_JOIN = 60       # never build lines longer than this (characters)


def looks_incomplete(text):
    t = text.strip()
    if not t or t[-1] in "。！？!?…」』":
        return False
    if t.endswith(COMPLETE_WORDS):
        return False
    return bool(INCOMPLETE_END.search(t))


def translator(tr_q, display, model, no_translate, opencc, st):
    context = collections.deque(maxlen=CONTEXT_LINES)
    pending, pending_since = "", 0.0
    hear = 0.0
    while not stop.is_set():
        try:
            piece, hear = tr_q.get(timeout=0.3)
        except queue.Empty:
            # Rest of the sentence never came: show what we have.
            hold = HOLD_SEC_FAST if st.get("fast") else HOLD_SEC
            if pending and time.time() - pending_since > hold:
                ja, pending = pending, ""
            else:
                continue
        else:
            ja = pending + piece if pending else piece
            pending = ""
            if looks_incomplete(ja) and len(ja) < MAX_JOIN:
                pending, pending_since = ja, time.time()
                continue
        if no_translate:
            display.show(ja, ja, f"hear {hear:.1f}s")
            continue
        # Way behind? Skip translating stale lines so subtitles stay in sync.
        if tr_q.qsize() >= 2:
            context.append((ja, ""))
            continue
        t0 = time.time()
        try:
            zh = translate(ja, list(context), model, opencc, st["genre"], st.get("fast", False)) or ja
        except Exception as e:
            print(f"[translate error] {e}", file=sys.stderr)
            zh = ja
            if not ollama_up():
                # Ollama was closed: bring it back quietly and try this line again.
                display.status("翻譯引擎重新啟動中…", "Ollama 被關掉了，正在自動重開")
                log("Ollama stopped. Restarting it…")
                if start_ollama_quietly():
                    try:
                        zh = translate(ja, list(context), model, opencc, st["genre"], st.get("fast", False)) or ja
                    except Exception as e2:
                        print(f"[translate error] {e2}", file=sys.stderr)
        context.append((ja, zh))
        display.show(ja, zh, f"hear {hear:.1f}s · translate {time.time() - t0:.1f}s")


# ------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="Live Japanese → 繁體中文 subtitles")
    ap.add_argument("--size", type=int, help="subtitle font size (default 30)")
    ap.add_argument("--no-ja", action="store_true", help="hide the Japanese line")
    ap.add_argument("--no-translate", action="store_true", help="Japanese subtitles only")
    ap.add_argument("--genre", choices=list(GENRES),
                    help="what you're watching: drama, anime, variety, adult (remembered)")
    ap.add_argument("--hearing", choices=list(HEARING_MODELS),
                    help="speech model: turbo (default) or kotoba (Japanese-specialized)")
    ap.add_argument("--fast", action="store_true", help="fast mode: subtitles sooner, a little less context")
    ap.add_argument("--keep-sounds", action="store_true", help="also subtitle short sounds like あっ/んっ")
    ap.add_argument("--model", default=OLLAMA_MODEL, help=f"Ollama model (default {OLLAMA_MODEL})")
    a = ap.parse_args()

    # Settings: last-used values, overridden by anything typed on the command line.
    st = load_settings()
    if a.genre: st["genre"] = a.genre
    if a.size: st["size"] = a.size
    if a.no_ja: st["show_ja"] = False
    if a.hearing: st["hearing"] = a.hearing
    if a.fast: st["fast"] = True
    if st["genre"] not in GENRES: st["genre"] = "drama"
    if st["hearing"] not in HEARING_MODELS: st["hearing"] = "turbo"
    save_settings(st)

    global KEEP_SOUNDS, WHISPER_MODEL
    KEEP_SOUNDS = a.keep_sounds
    WHISPER_MODEL = HEARING_MODELS[st["hearing"]]

    lock = single_instance()  # noqa: F841  (held until exit)
    if not AUDIOTAP.exists():
        fatal("audiotap 不見了，請重新執行 setup_live.sh。")

    display = Display(st)     # bar + menu icon appear right away
    log(f"livesub v{VERSION} starting ({datetime.now():%Y-%m-%d %H:%M})")
    try:
        if not a.no_translate:
            display.status("啟動翻譯引擎中…", f"livesub v{VERSION}")
            ensure_ollama(a.model)

        try:
            from opencc import OpenCC
            opencc = OpenCC("s2tw")
        except Exception:
            opencc = None

        display.status("載入語音模型中…", "第一次使用會下載約 1.5 GB，請稍候")
        log(f"Loading speech model: {st['hearing']} (first time downloads ~1.5 GB)…")
        transcribe(np.zeros(SR, np.float32))
        if not a.no_translate:
            log("Warming up the translator…")
            try:
                translate("こんにちは", [], a.model, opencc)
            except Exception as e:
                fatal(f"翻譯模型沒有回應：{e}")

        proc, rate, ch = start_audiotap()
    except SystemExit:
        display.close()
        raise

    seg_q, tr_q = queue.Queue(), queue.Queue()
    seg = Segmenter(seg_q.put)
    threads = [
        threading.Thread(target=reader, args=(proc, rate, ch, seg), daemon=True),
        threading.Thread(target=transcriber, args=(seg_q, tr_q), daemon=True),
        threading.Thread(target=translator, args=(tr_q, display, a.model, a.no_translate, opencc, st), daemon=True),
    ]
    for t in threads:
        t.start()

    display.status("字幕準備好了 — 播放影片吧", "拖曳這條字幕可以移動位置")
    log(f"Listening ({rate} Hz, {st['hearing']}, {st['genre']}, {'FAST' if st.get('fast') else 'normal'} mode). Play a Japanese video. Ctrl+C to stop.")
    try:
        while not stop.is_set():
            time.sleep(0.3)
            if display.proc and display.proc.poll() is not None:   # "結束 livesub" in the menu
                break
    except KeyboardInterrupt:
        pass
    stop.set()
    proc.terminate()
    display.close()
    log(f"Stopped. Transcript saved in {LOG_DIR}")


if __name__ == "__main__":
    main()
