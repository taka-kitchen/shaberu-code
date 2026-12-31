import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin", "app")
_TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["LOCALAPPDATA"] = _TMP.name  # 本物の設定と状態に触らない
sys.path.insert(0, APP)
import config  # noqa: E402
import installer  # noqa: E402
import menu  # noqa: E402
import speech  # noqa: E402
import styles  # noqa: E402
import texts  # noqa: E402

os.makedirs(config.DATA_DIR, exist_ok=True)
VOICE = config.normalize({})


def wav(seconds):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * int(8000 * seconds))
    return out.getvalue()


class Texts(unittest.TestCase):
    def ask(self, tool, **tool_input):
        return texts.permission_text({"tool_name": tool, "tool_input": tool_input})

    def test_done(self):
        f = lambda m, **k: texts.done_text({"last_assistant_message": m}, **k)
        self.assertEqual(f("詳細\n\n🗣 仕様書を書き出した。確認してね!"), "仕様書を書き出した。確認してね!")
        self.assertEqual(f("🗣\ufe0f できた。"), "できた。")
        self.assertEqual(f("一言なし"), "作業が終わったよ")
        self.assertEqual(f("🗣 できた。", summary=False), "作業が終わったよ")
        self.assertEqual(texts.done_text({}), "作業が終わったよ")

    def test_permission(self):
        end = "許可をお願いします。"
        self.assertEqual(self.ask("Edit", file_path=r"C:\a\speak.py"), "パイソンファイルのスピークを書き換えていい? " + end)
        self.assertEqual(self.ask("Bash", command="git status"), "gitの状態を調べていい? " + end)
        self.assertEqual(self.ask("Bash", command="rm a.txt"), "注意。テキストファイルのaを削除する操作です。" + end)
        self.assertEqual(self.ask("Bash", command="pip install x"), "注意。ソフトをインストールする操作です。" + end)

    def test_permission_uses_voice_line_only_when_safe(self):
        line = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "🗣 speak.pyを直すね。"}]}})
        path = os.path.join(_TMP.name, "transcript.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(line + "\n")
        ev = {"tool_name": "Edit", "tool_input": {"file_path": "speak.py"}, "transcript_path": path}
        self.assertEqual(texts.permission_text(ev), "パイソンファイルのスピークを直すね。 許可をお願いします。")
        ev = {"tool_name": "Bash", "tool_input": {"command": "rm a.txt"}, "transcript_path": path}
        self.assertTrue(texts.permission_text(ev).startswith("注意。"))

    def test_question(self):
        q = {"question": "どれにする?", "options": [{"label": "A案", "description": "x"}, {"label": "B案"}]}
        self.assertEqual(texts.question_text({"tool_input": {"questions": [q]}}), "どれにする?選択肢は、A案、B案。")
        two = texts.question_text({"tool_input": {"questions": [q, q]}})
        self.assertTrue(two.startswith("一つ目、") and "二つ目、" in two)


class FullWidth(unittest.TestCase):
    """全角の「！」「？」も、文の終わりとして扱う。"""

    def test_marks(self):
        q = {"question": "どれ？", "options": [{"label": "青"}]}
        self.assertEqual(texts.question_text({"tool_input": {"questions": [q]}}), "どれ？選択肢は、青。")
        self.assertEqual(speech.split_sentences("できた！次は？はい"), ["できた！", "次は？", "はい"])
        with mock.patch.object(styles, "ENDING_PROB", 1):
            self.assertEqual(styles.add_ending("直した！", "frank"), "直した！")
            self.assertEqual(styles.add_endings(["直した！"], "serious"), ["直した！"])


class Config(unittest.TestCase):
    def test_bad_values_fall_back_one_by_one(self):
        c = config.normalize({"speaker": "x", "speed": 1.5, "volume": 9, "scenes": {"done": False, "idle": 1}, "style": "?"})
        self.assertEqual((c["speaker"], c["speed"], c["volume"], c["style"]), (3, 1.5, 1.0, "none"))
        self.assertEqual(c["scenes"], {"done": False, "permission": True, "question": True, "idle": True})
        self.assertEqual(config.normalize([]), config.DEFAULTS)
        self.assertEqual(config.normalize({"speed": 1.3})["speed"], 1.25)

    def test_save_and_broken_file(self):
        self.addCleanup(speech._remove, config.SETTINGS_FILE)
        config.save({"speaker": 8})
        self.assertEqual(config.load()["speaker"], 8)
        with open(config.SETTINGS_FILE, "w") as f:
            f.write("{こわれた")
        self.assertEqual(config.load(), config.DEFAULTS)


class State(unittest.TestCase):
    def setUp(self):
        speech.write_state({})

    def test_claim(self):
        a = speech.claim("あ")
        self.assertIsNone(speech.claim("あ"))
        b = speech.claim("い", tool="k1")
        self.assertGreater(b, a)
        self.assertIsNone(speech.claim("う", tool="k2"))  # 許可は5秒に1回
        self.assertFalse(speech.is_current(a))

    def test_stop(self):
        a = speech.claim("あ", tool="k1")
        self.assertFalse(speech.stop_speech(only_tool="k2"))
        self.assertTrue(speech.is_current(a))
        self.assertTrue(speech.stop_speech(only_tool="k1"))
        self.assertFalse(speech.is_current(a))
        self.assertIsNotNone(speech.claim("あ", tool="k1"))  # 止めた後は読み直せる

    def test_write_while_being_read(self):
        """再生中の読み取りとぶつかっても、書き込みに失敗せず、番号も見失わない。"""
        speech.write_state({"seq": 1})
        done, bad = threading.Event(), []

        def reader():
            while not done.is_set():
                if (speech.read_state() or {}).get("seq", 0) < 1:
                    bad.append(1)

        t = threading.Thread(target=reader)
        t.start()
        try:
            for i in range(200):
                speech.write_state({"seq": i + 1})
        finally:
            done.set()
            t.join()
        self.assertEqual(bad, [])


class Engine(BaseHTTPRequestHandler):
    seen = []

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(b'"0"')

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Engine.seen.append((self.path, body))
        self._send(b"{}" if self.path.startswith("/audio_query") else wav(6))

    def log_message(self, *a):
        pass


class Speech(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        p = mock.patch.object(speech, "HOST", f"http://127.0.0.1:{self.server.server_port}")
        p.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(p.stop)
        Engine.seen.clear()

    def test_limit_and_params(self):
        voice = dict(VOICE, speed=1.5, volume=0.5)
        out = list(speech.gen_wavs("一。二。三。四。", voice, 15.0))
        self.assertEqual(len(out), 3)  # 6秒が2つと、締めの一言
        sent = json.loads(next(b for p, b in Engine.seen if p.startswith("/synthesis")))
        self.assertEqual((sent["speedScale"], sent["volumeScale"], sent["intonationScale"]), (1.5, 0.5, 1.0))

    def test_cache(self):
        voice = dict(VOICE, speaker=77)
        speech.synthesize("注意。", voice)
        n = len(Engine.seen)
        speech.synthesize("注意。", voice)
        self.assertEqual(len(Engine.seen), n)
        speech.synthesize("注意。", dict(voice, speaker=78))
        self.assertGreater(len(Engine.seen), n)

    def test_new_speech_stops_old(self):
        speech.write_state({})
        seq = speech.claim("長い文。")
        threading.Timer(0.8, speech.stop_speech).start()
        start = time.time()
        self.assertFalse(speech.run("長い文。", seq))
        self.assertLess(time.time() - start, 3)


class NoEngine(unittest.TestCase):
    def test_silent_when_missing(self):
        with mock.patch.object(speech, "engine_alive", return_value=False), \
                mock.patch.object(speech, "find_engine_exe", return_value=None):
            self.assertFalse(speech.run("あ。"))

    def test_started_only_once(self):
        with mock.patch.object(speech, "engine_alive", return_value=False), \
                mock.patch.object(speech, "find_engine_exe", return_value=r"C:\x\run.exe"), \
                mock.patch.object(speech.subprocess, "Popen") as popen:
            speech.ensure_engine(wait=0.5)
            speech.ensure_engine(wait=0.5)
            speech._remove(speech.ENGINE_LOCK)
            self.assertEqual(popen.call_count, 1)


class Hook(unittest.TestCase):
    """本物の入り口を動かす。場面をすべてオフにして、音は出さない。"""

    def setUp(self):
        with open(config.SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump({"scenes": dict.fromkeys(("done", "permission", "question", "idle"), False)}, f)
        self.addCleanup(os.remove, config.SETTINGS_FILE)

    def call(self, kind, data=b"{}"):
        return subprocess.run([sys.executable, os.path.join(APP, "hook.py"), kind], input=data, capture_output=True, timeout=20)

    def test_output(self):
        r = self.call("session")
        self.assertEqual(r.stdout.decode("utf-8").strip().splitlines(), styles.session_prompt().splitlines())
        for kind in ("done", "permission", "idle", "tool-end", "prompt", "unknown"):
            for data in (b"{}", b"", b"[1]", b"\xff"):
                with self.subTest(kind=kind, data=data):
                    r = self.call(kind, data)
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))


class Styles(unittest.TestCase):
    def test_endings(self):
        with mock.patch.object(styles, "ENDING_PROB", 1):
            for style in ("frank", "playful"):
                for text in ("できたよ。", "いい?", "やった!", "終わりました。", ""):
                    self.assertEqual(styles.add_ending(text, style), text)
                for _ in range(20):
                    out = styles.add_ending("直した。", style)
                    self.assertIn(out, ["直した" + e for e in styles.ENDINGS[style]])
                    self.assertNotIn("のだ", styles.add_ending("完成だ。", style))
            frank = lambda t: {styles.add_ending(t, "frank") for _ in range(60)}
            self.assertEqual(frank("完成だ。"), {"完成だよー", "完成だって感じ!"})
            self.assertEqual(frank("作業完了。"), {"作業完了って感じ!"})  # 「完了よー」とは言わない
            self.assertEqual(styles.add_endings(["直した。"], "none"), ["直した。"])
            out = styles.add_endings(["直しました。", "問題ありません。"], "serious")
            self.assertEqual(out[:2], ["直しました。", "問題ありません。"])
            self.assertIn(out[2], styles.SERIOUS_CLOSINGS)

    def test_prompt_follows_style(self):
        self.assertEqual(len({styles.session_prompt(k) for k in config.STYLES}), 4)


class Menu(unittest.TestCase):
    SPEAKERS = [("甲", [("ふつう", 10), ("元気", 11)]), ("乙", [("ふつう", 20)])]

    def setUp(self):
        speech._remove(config.SETTINGS_FILE)
        self.addCleanup(speech._remove, config.SETTINGS_FILE)

    def play(self, *keys, speakers=SPEAKERS):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch("builtins.input", side_effect=[*keys, EOFError]), mock.patch("sys.stdout", out), \
                mock.patch.object(speech, "engine_alive", return_value=bool(speakers)), \
                mock.patch.object(speech, "find_engine_exe", return_value=None), \
                mock.patch.object(speech, "fetch_speakers", return_value=speakers), \
                mock.patch.object(speech, "run", return_value=True) as self.run_mock:
            self.assertEqual(menu.main(), 0)
        out.flush()
        return out.buffer.getvalue().decode("utf-8")

    def test_every_item(self):
        text = self.play("1", "1", "2", "2", "5", "3", "3", "4", "4", "5", "1", "4", "0", "6", "7", "8", "０")
        self.assertEqual(config.load(), {
            "version": 1, "speaker": 11, "speed": 1.5, "volume": 0.5, "style": "playful",
            "scenes": {"done": False, "permission": True, "question": True, "idle": False},
            "summary": False, "auto_start_engine": False,
        })
        self.assertIn("VOICEVOX:甲", text)
        self.assertIn("次に始める会話", text)
        self.run_mock.assert_called_once()

    def test_wrong_keys_and_back(self):
        self.play("9", "x", "", "1", "99", "0", "2", "", "0")
        self.assertEqual(config.load(), config.DEFAULTS)

    def test_no_engine(self):
        self.assertIn("VOICEVOXを起動してから", self.play("1", "0", speakers=[]))


class Installer(unittest.TestCase):
    """claude の代わりに、登録の有無だけを覚える偽物を使う。"""

    def go(self, action, installed, market, broken=None, answer=""):
        calls = []
        state = {"p": installed, "m": market}

        def fake(exe, *args):
            calls.append(args)
            if args[:2] == broken:
                return False, "BROKEN"
            if args == ("list",):
                return True, installer.PLUGIN if state["p"] else ""
            if args == ("marketplace", "list"):
                return True, installer.MARKET if state["m"] else ""
            return True, ""

        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(installer, "claude", fake), mock.patch.object(installer, "find_claude", return_value="c"), \
                mock.patch.object(speech, "run", return_value=True), mock.patch("builtins.input", return_value=answer), \
                mock.patch("sys.stdout", out):
            code = installer.main(action)
        out.flush()
        return code, [c for c in calls if c[-1] != "list"], out.buffer.getvalue().decode("utf-8")

    def test_install(self):
        add = [("marketplace", "add", installer.ROOT), ("install", installer.PLUGIN)]
        gone = [("uninstall", installer.PLUGIN), ("marketplace", "remove", installer.MARKET)]
        self.assertEqual(self.go("install", False, False)[:2], (0, add))
        self.assertEqual(self.go("install", True, True)[:2], (0, gone + add))

    def test_failure_is_shown(self):
        code, _, text = self.go("install", False, False, broken=("install", installer.PLUGIN))
        self.assertEqual(code, 1)
        self.assertIn("BROKEN", text)

    def test_uninstall_keeps_or_deletes_settings(self):
        config.save({"speed": 2.0})
        other = os.path.join(config.DATA_DIR, "other.txt")
        self.assertEqual(self.go("uninstall", True, True)[0], 0)
        self.assertEqual(config.load()["speed"], 2.0)
        with open(other, "w"):
            pass
        self.go("uninstall", False, False, answer="ｙ")
        self.assertEqual(os.listdir(config.DATA_DIR), ["other.txt"])  # 知らないファイルは消さない
        os.remove(other)
        self.assertTrue(installer.delete_data())
        self.assertFalse(os.path.exists(config.DATA_DIR))
        os.makedirs(config.DATA_DIR)


if __name__ == "__main__":
    unittest.main()
