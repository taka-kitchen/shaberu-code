"""設定画面。番号を入力して選ぶ。選ぶたびに保存する。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 埋め込み版Pythonは自動で足さない
import config  # noqa: E402
import speech  # noqa: E402
import styles  # noqa: E402

SCENES = (("done", "完了"), ("permission", "許可"), ("question", "質問"), ("idle", "入力待ち"))
VOLUMES = (0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)
SAMPLE = "こんにちは。この声でお知らせするよ。"
NEXT_TALK = "この変更は、次に始める会話から、Claudeの返答に反映されます。"


def on_off(value):
    return "オン" if value else "オフ"


def ask(prompt, count):
    """1〜count の番号を聞いて返す。0・空欄は「戻る」で、Noneを返す。"""
    while True:
        text = input(prompt).strip()
        if text in ("", "0", "０"):
            return None
        if text.isdecimal() and 1 <= int(text) <= count:
            return int(text)
        print(f"0〜{count} の番号を入れてください。")


def choose(title, labels, current=None):
    """一覧から選んだ位置(0から)を返す。戻るときはNone。"""
    print(f"\n{title}")
    for i, label in enumerate(labels, 1):
        print(f" {i:2}. {label}{'  ← 今の設定' if i - 1 == current else ''}")
    print("  0. 戻る")
    n = ask("番号を入れて Enter: ", len(labels))
    return None if n is None else n - 1


def voice_name(number, speakers):
    for name, talk in speakers:
        for style, sid in talk:
            if sid == number:
                return f"{name}({style})"
    return "ずんだもん(ノーマル)" if number == 3 else f"番号 {number}"


def change_voice(s):
    print("\n声の一覧を読み込んでいます...")
    speakers = speech.fetch_speakers() if speech.ensure_engine(s["auto_start_engine"]) else []
    if not speakers:
        print("声の一覧を取れませんでした。VOICEVOXを起動してから、もう一度選んでください。")
        return
    here = next((i for i, (_, talk) in enumerate(speakers) if s["speaker"] in [sid for _, sid in talk]), None)
    i = choose("キャラを選んでください", [name for name, _ in speakers], here)
    if i is None:
        return
    name, talk = speakers[i]
    ids = [sid for _, sid in talk]
    j = 0 if len(talk) == 1 else choose(
        f"{name} の話し方を選んでください", [style for style, _ in talk], ids.index(s["speaker"]) if s["speaker"] in ids else None
    )
    if j is None:
        return
    s["speaker"] = ids[j]
    config.save(s)
    print(f"\n声を {name}({talk[j][0]}) にしました。")
    print(f"音声を動画などで公開するときは「VOICEVOX:{name}」と書き、{name} の利用規約を確認してください。")


def change_scenes(s):
    while True:
        i = choose("切り替える場面を選んでください", [f"{label}: {on_off(s['scenes'][key])}" for key, label in SCENES])
        if i is None:
            return
        key = SCENES[i][0]
        s["scenes"][key] = not s["scenes"][key]
        config.save(s)


def listen(s):
    print("\n読み上げています...")
    speech.stop_speech()
    seq = (speech.read_state() or {}).get("seq")
    if not speech.run(SAMPLE, seq) and speech.is_current(seq):
        print("声を出せませんでした。VOICEVOXを起動してから、もう一度お試しください。")


def show(s, speakers):
    scenes = " ".join(f"{label}:{on_off(s['scenes'][key])}" for key, label in SCENES)
    print(f"""
シャベルコード 設定
 1. 声                    {voice_name(s['speaker'], speakers)}
 2. 速さ                  {s['speed']}
 3. 音量                  {round(s['volume'] * 100)}%
 4. 話し方                {styles.NAMES[s['style']]}
 5. 読む場面              {scenes}
 6. 返答の要約を読む      {on_off(s['summary'])}
 7. VOICEVOXの自動起動    {on_off(s['auto_start_engine'])}
 8. 試聴
 0. 終了""")


def step(n):
    """選ばれた項目を1つ処理する。"""
    s = config.load()
    if n == 1:
        change_voice(s)
    elif n == 2:
        i = choose("速さを選んでください", list(config.SPEED_STEPS), config.SPEED_STEPS.index(s["speed"]))
        if i is not None:
            s["speed"] = config.SPEED_STEPS[i]
            config.save(s)
    elif n == 3:
        here = VOLUMES.index(s["volume"]) if s["volume"] in VOLUMES else None
        i = choose("音量を選んでください", [f"{round(v * 100)}%" for v in VOLUMES], here)
        if i is not None:
            s["volume"] = VOLUMES[i]
            config.save(s)
    elif n == 4:
        i = choose("話し方を選んでください", [styles.NAMES[k] for k in config.STYLES], config.STYLES.index(s["style"]))
        if i is not None:
            s["style"] = config.STYLES[i]
            config.save(s)
            print(f"\n{NEXT_TALK}")
    elif n == 5:
        change_scenes(s)
    elif n == 6:
        s["summary"] = not s["summary"]
        config.save(s)
        print(f"\n{NEXT_TALK}")
    elif n == 7:
        s["auto_start_engine"] = not s["auto_start_engine"]
        config.save(s)
    elif n == 8:
        listen(s)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        while True:
            speakers = speech.fetch_speakers() if speech.engine_alive() else []
            show(config.load(), speakers)
            text = input("番号を入れて Enter: ").strip()
            if text in ("0", "０"):
                return 0
            if text.isdecimal() and 1 <= int(text) <= 8:
                try:
                    step(int(text))
                except OSError as e:
                    print(f"\n設定を保存できませんでした: {e}")
            else:
                print("\n0〜8 の番号を入れてください。")
    except (EOFError, KeyboardInterrupt):
        return 0


if __name__ == "__main__":
    sys.exit(main())
