"""VOICEVOXエンジンの起動・合成・再生と、読み上げの通し番号(標準ライブラリのみ)。

speak() はすぐ戻る。合成と再生は、このファイルを切り離した別プロセス(ワーカー)として動かして行う。
"""
import glob
import hashlib
import io
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
import winsound
from contextlib import contextmanager
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 埋め込み版Pythonは自動で足さない
import config  # noqa: E402
import styles  # noqa: E402

# localhost だとIPv6を先に試して約2秒遅れるので、127.0.0.1 を直接使う
HOST = "http://127.0.0.1:50021"
MAX_SECONDS = 15.0             # ふだんの読み上げの上限(秒)
PERMISSION_MAX_SECONDS = 20.0  # 許可の確認と質問の上限(秒)
CUT_SUFFIX = "あとは画面を見てね"  # 上限で止めたときの締めの一言
DEDUP_SECONDS = 5.0            # 同じ文は、この秒数以内なら読まない
PERM_ONCE_SECONDS = 5.0        # 許可の確認は、この秒数以内なら1回だけ
ENGINE_WAIT_SECONDS = 40.0     # エンジンの起動を待つ上限(秒)
TAIL_SILENCE_SECONDS = 0.3     # 最後の一音が切れないように足す無音
STOP_POLL_SECONDS = 0.05       # 再生中に、止める合図を見る間隔
PLAY_END_MARGIN = 0.2          # 再生の終わりの待ちに足す余裕
# 合成した音声を保存して使い回す、固定の文
CACHED_PHRASES = ("許可をお願いします。", "注意。", "作業が終わったよ", "入力を待っているよ", CUT_SUFFIX)

STATE_FILE = os.path.join(config.DATA_DIR, "state.json")
STATE_LOCK = os.path.join(config.DATA_DIR, "state.lock")
ENGINE_LOCK = os.path.join(config.DATA_DIR, "engine.lock")
CACHE_DIR = os.path.join(config.DATA_DIR, "cache")
DEBUG_LOG = os.path.join(config.DATA_DIR, "debug.log")

DETACHED = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP


def debug(action, text=""):
    """環境変数 SHABERU_DEBUG=1 のときだけ、debug.log に1行書く。ふだんは何も残さない。"""
    if os.environ.get("SHABERU_DEBUG") != "1":
        return
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with open(DEBUG_LOG, "a", encoding="utf-8") as f:
            f.write(f"{now} | pid={os.getpid()} | {action} | {str(text).replace(chr(10), ' ')}\n")
    except OSError:
        pass


# ---------- 状態(通し番号など) ----------

def _take_lock(path, stale):
    """ロックファイルを作れたらTrue。stale秒より古いものは、残骸とみなして捨てる。"""
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) <= stale:
                    return False
                os.remove(path)
            except OSError:
                return False
        except PermissionError:  # ほかのプロセスが消している最中
            return False
    return False


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


@contextmanager
def file_lock(timeout=3.0):
    """状態の読み書きを、1度に1プロセスだけにする。時間切れなら、ロックなしで進む。"""
    os.makedirs(config.DATA_DIR, exist_ok=True)
    end, got = time.time() + timeout, False
    while not got and time.time() < end:
        got = _take_lock(STATE_LOCK, 5)
        if not got:
            time.sleep(0.02)
    try:
        yield
    finally:
        if got:
            _remove(STATE_LOCK)


def read_state():
    """状態を返す。ファイルがない・壊れているときは空。置き換え中で読めないときは、少し待って読み直す。"""
    for _ in range(10):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}
        except OSError:
            time.sleep(0.02)
    return None


def write_state(state):
    tmp = f"{STATE_FILE}.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        for i in range(25):  # ワーカーが読んでいる瞬間は置き換えに失敗するので、待ってやり直す
            try:
                os.replace(tmp, STATE_FILE)
                return
            except PermissionError:
                if i == 24:
                    raise
                time.sleep(0.02)
    finally:
        _remove(tmp)


def is_current(seq):
    """自分の番号がまだ最新ならTrue。読めなかったときは、止めずに続ける。"""
    if seq is None:
        return True
    st = read_state()
    return st is None or st.get("seq", 0) == seq


def tool_key(event):
    """道具の呼び出しを見分ける印。許可の読み上げと、実行後のフックを結びつける。"""
    if event.get("tool_name") == "AskUserQuestion":  # 答えると入力の中身が変わるので、名前だけで結びつける
        return "AskUserQuestion"
    raw = json.dumps([event.get("tool_name"), event.get("tool_input")], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def stop_speech(only_tool=None):
    """読み上げを止める。only_tool を渡すと、その道具の許可の読み上げのときだけ止める。止めたらTrue。"""
    with file_lock():
        st = read_state() or {}
        if only_tool is not None and st.get("tool") != only_tool:
            return False
        st.update(seq=st.get("seq", 0) + 1, text="", perm_seen=0, tool=None)
        write_state(st)
    return True


def claim(text, tool=None):
    """読み上げてよければ通し番号を返す。読まないときはNone。tool は許可の確認・質問のときだけ渡す。"""
    with file_lock():
        st, now = read_state() or {}, time.time()
        if text == st.get("text") and now - st.get("seen", 0) < DEDUP_SECONDS:
            st["seen"] = now
            write_state(st)
            return None
        if tool and now - st.get("perm_seen", 0) < PERM_ONCE_SECONDS:
            st["perm_seen"] = now
            write_state(st)
            return None
        st.update(seq=st.get("seq", 0) + 1, text=text, seen=now, tool=tool)
        if tool:
            st["perm_seen"] = now
        write_state(st)
        return st["seq"]


# ---------- エンジン ----------

def engine_alive():
    try:
        with urllib.request.urlopen(f"{HOST}/version", timeout=1) as res:
            return res.status == 200
    except Exception:
        return False


def find_engine_exe():
    """VOICEVOXエンジン(run.exe)を探す。同じ場所に複数あれば、新しいものを使う。"""
    local = os.environ.get("LOCALAPPDATA", "")
    for pattern in (
        os.path.join(os.environ.get("APPDATA", ""), "voicevox", "vvpp-engines", "*", "run.exe"),
        os.path.join(local, "Programs", "VOICEVOX", "vv-engine", "run.exe"),
        r"C:\Program Files\VOICEVOX\vv-engine\run.exe",
    ):
        found = sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)
        if found:
            return found[0]
    return None


def ensure_engine(auto_start=True, wait=ENGINE_WAIT_SECONDS):
    """エンジンが使えるようになったらTrue。止まっていれば、窓なしで起動して待つ。"""
    if engine_alive():
        return True
    if not auto_start:
        return False
    exe = find_engine_exe()
    if not exe:
        debug("engine-missing")
        return False
    os.makedirs(config.DATA_DIR, exist_ok=True)
    # 二重起動を防ぐ。ロックが取れなければ、ほかのワーカーが起動中なので待つだけにする
    if _take_lock(ENGINE_LOCK, ENGINE_WAIT_SECONDS):
        debug("engine-start")
        subprocess.Popen(
            [exe],
            cwd=os.path.dirname(exe),
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    end = time.time() + wait
    while time.time() < end:
        if engine_alive():
            _remove(ENGINE_LOCK)
            return True
        time.sleep(0.3)
    debug("engine-timeout")
    return False


def fetch_speakers():
    """声の一覧 [(キャラ名, [(スタイル名, 番号), ...]), ...] を返す。歌声用は除く。取れなければ空。"""
    try:
        with urllib.request.urlopen(f"{HOST}/speakers", timeout=5) as res:
            speakers = json.loads(res.read().decode("utf-8"))
        out = []
        for sp in speakers:
            talk = [
                (st["name"], int(st["id"]))
                for st in sp["styles"]
                if st.get("type", "talk") in ("talk", "streaming_talk")
            ]
            if talk:
                out.append((sp["name"], talk))
        return out
    except Exception:
        return []


# ---------- 合成 ----------

def _post(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read()


def synthesize(text, voice):
    """1文をwavのバイト列にする。固定の文は、保存した音声を使い回す。"""
    path = None
    if text in CACHED_PHRASES:
        raw = f"{voice['speaker']}|{voice['speed']:.2f}|{voice['volume']:.2f}|{text}"
        path = os.path.join(CACHE_DIR, hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16] + ".wav")
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError:
            pass
    params = urllib.parse.urlencode({"text": text, "speaker": voice["speaker"]})
    query = json.loads(_post(f"{HOST}/audio_query?{params}"))
    query.update(speedScale=voice["speed"], volumeScale=voice["volume"], intonationScale=1.0)
    wav = _post(f"{HOST}/synthesis?speaker={voice['speaker']}", json.dumps(query).encode("utf-8"))
    if path:
        tmp = f"{path}.{os.getpid()}"
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(wav)
            os.replace(tmp, path)
        except OSError:
            _remove(tmp)
    return wav


def duration(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes)) as w:
        return w.getnframes() / w.getframerate()


def split_sentences(text):
    return [p.strip() for p in re.split(r"(?<=[。！？!?\n])", text) if p.strip()]


def gen_wavs(text, voice, max_seconds, stop=None, style="none"):
    """1文ずつ合成して、できた順に渡す。合計が上限を超える文で止め、締めの一言を付ける。"""
    total = 0.0
    for s in styles.add_endings(split_sentences(text), style):
        if stop is not None and stop.is_set():
            return
        wav = synthesize(s, voice)
        total += duration(wav)
        if total > max_seconds:
            yield synthesize(CUT_SUFFIX, voice)
            return
        yield wav


# ---------- 再生 ----------

def pad_silence(wav_bytes):
    """最後に無音を足す。"""
    with wave.open(io.BytesIO(wav_bytes)) as r:
        params, frames = r.getparams(), r.readframes(r.getnframes())
    silence = b"\x00" * (int(params.framerate * TAIL_SILENCE_SECONDS) * params.nchannels * params.sampwidth)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames + silence)
    return out.getvalue()


def play(wav_bytes, seq=None):
    """再生する。途中で新しい読み上げが始まったら、その場で止めてFalseを返す。"""
    padded = pad_silence(wav_bytes)
    fd, path = tempfile.mkstemp(prefix="shaberu_", suffix=".wav")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(padded)
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        end = time.time() + duration(padded) + PLAY_END_MARGIN
        while time.time() < end:
            if not is_current(seq):
                return False
            time.sleep(STOP_POLL_SECONDS)
        return True
    finally:
        winsound.PlaySound(None, winsound.SND_PURGE)
        _remove(path)


def run(text, seq=None, max_seconds=MAX_SECONDS, t0=None, style="none"):
    """別スレッドで次の文を合成しながら、できた文から順に再生する。最後まで読めたらTrue。
    style を渡すと、ときどき語尾を足す。"""
    settings = config.load()
    ready, stop, failed = queue.Queue(), threading.Event(), []

    def producer():
        try:
            if ensure_engine(settings["auto_start_engine"]):
                for wav in gen_wavs(text, settings, max_seconds, stop, style):
                    ready.put(wav)
            else:
                failed.append("engine")
        except Exception as e:  # 途中で失敗しても、そこまでの分は読む
            debug("synth-error", repr(e))
            failed.append(repr(e))
        finally:
            ready.put(None)

    threading.Thread(target=producer, daemon=True).start()
    first = True
    while True:
        try:
            wav = ready.get(timeout=0.2)
        except queue.Empty:
            if is_current(seq):
                continue
            wav = b""
        if wav is None:
            debug("play-end", failed or "")
            return not failed
        if not is_current(seq):
            stop.set()
            debug("superseded", f"seq={seq}")
            return False
        if first:
            debug("play-start", f"seq={seq} 遅れ={time.time() - (t0 or time.time()):.2f}s")
            first = False
        if not play(wav, seq):
            stop.set()
            debug("play-stopped", f"seq={seq}")
            return False


def speak(text, tool=None, t0=None, style="none"):
    """読み上げを予約して、すぐ戻る。tool は許可の確認・質問のときの道具の印。style は語尾の系統。"""
    text = text.replace("\x00", "").strip()
    if not text:
        return
    seq = claim(text, tool)
    debug("speak", f"seq={seq} {text}")
    if seq is None:
        return
    limit = PERMISSION_MAX_SECONDS if tool else MAX_SECONDS
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), str(seq), str(limit), repr(t0 or time.time()), style, text[:4000]],
        cwd=config.DATA_DIR,  # 作業中のフォルダをつかんだままにしない
        creationflags=DETACHED,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


if __name__ == "__main__":  # ワーカー: 通し番号 上限秒 開始時刻 系統 文
    run(sys.argv[5], int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]), sys.argv[4])
