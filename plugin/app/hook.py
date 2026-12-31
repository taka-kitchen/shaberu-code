"""Claude Codeのフックの入り口。 python hook.py <session|done|permission|idle|tool-end|prompt>

どんな失敗でも終了コード0で終わる。標準出力に書くのは session だけ(ほかはClaudeに渡ってしまうため)。
許可の判断には関わらない。
"""
import json
import os
import sys
import time

T0 = time.time()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 埋め込み版Pythonは自動で足さない


def main(kind):
    import config
    import speech
    import styles
    import texts

    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError:
        event = {}
    if not isinstance(event, dict):
        event = {}
    speech.debug("hook", f"{kind} {event.get('hook_event_name')} {event.get('tool_name') or ''}")

    if kind == "prompt":
        speech.stop_speech()
        return
    if kind == "tool-end":
        speech.stop_speech(only_tool=speech.tool_key(event))
        return

    settings = config.load()
    scenes = settings["scenes"]
    if kind == "session":
        if settings["summary"]:
            sys.stdout.reconfigure(encoding="utf-8")
            print(styles.session_prompt(settings["style"]))
    elif kind == "done" and scenes["done"]:
        text = texts.done_text(event, settings["summary"])
        style = "none" if text == texts.DONE_TEXT else settings["style"]  # 固定の一言には語尾を付けない
        speech.speak(text, t0=T0, style=style)
    elif kind == "idle" and scenes["idle"]:
        speech.speak(texts.IDLE_TEXT, t0=T0)
    elif kind == "permission":
        question = event.get("tool_name") == "AskUserQuestion"
        if scenes["question" if question else "permission"]:
            text = texts.question_text(event) if question else texts.permission_text(event)
            speech.speak(text, tool=speech.tool_key(event), t0=T0)


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "")
    except Exception as e:
        try:
            import speech
            speech.debug("hook-error", repr(e))
        except Exception:
            pass
    sys.exit(0)
