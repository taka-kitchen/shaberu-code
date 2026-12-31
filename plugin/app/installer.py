"""導入と解除。 python installer.py <install|uninstall>

Claude Codeの公式コマンド(claude plugin ...)を呼ぶだけで、利用者の設定ファイルを直接書き換えることはない。
"""
import os
import shutil
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import config  # noqa: E402
import speech  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(_HERE))  # 解凍したフォルダ
MARKET = "taka-kitchen"
PLUGIN = f"shaberu-code@{MARKET}"


def find_claude():
    path = shutil.which("claude")
    if path:
        return path
    path = os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")
    return path if os.path.isfile(path) else None


def claude(exe, *args):
    """claude plugin ... を実行して、(成功したか, 出力) を返す。"""
    try:
        r = subprocess.run(
            [exe, "plugin", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return r.returncode == 0, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def fail(what, out):
    print(f"\n{what}に失敗しました。Claude Code の表示は次のとおりです。\n")
    print(out or "(表示なし)")
    print("\nClaude Code をすべて閉じてから、もう一度お試しください。")
    print("直らないときは、Claude Code を新しい版にしてからお試しください。")
    return 1


def remove(exe):
    """登録されていれば外す。(成功したか, 出力) を返す。"""
    for listing, name, args in (
        (("list",), PLUGIN, ("uninstall", PLUGIN)),
        (("marketplace", "list"), MARKET, ("marketplace", "remove", MARKET)),
    ):
        ok, out = claude(exe, *listing)
        if ok and name not in out:
            continue
        if ok:
            ok, out = claude(exe, *args)
        if not ok:
            return False, out
    return True, ""


def install(exe):
    print("シャベルコードを導入しています...")
    ok, out = remove(exe)  # 入れ直しや、フォルダを動かした後でも使えるように
    if not ok:
        return fail("前の登録の解除", out)
    ok, out = claude(exe, "marketplace", "add", ROOT)
    if not ok:
        return fail("登録", out)
    ok, out = claude(exe, "install", PLUGIN)
    if not ok:
        return fail("導入", out)
    print("導入できました。声を確かめます(VOICEVOXの起動に10秒ほどかかることがあります)...")
    if speech.run("シャベルコードの準備ができたよ。"):
        print("声が聞こえたら準備完了です。")
    elif not speech.engine_alive() and not speech.find_engine_exe():
        print("VOICEVOXが見つかりませんでした。VOICEVOXを入れて、一度起動してください。導入はできています。")
    else:
        print("声を出せませんでした。VOICEVOXを起動してから、もう一度お試しください。導入はできています。")
    print("\nClaude Code を開き直してください。\nこのフォルダを動かすと使えなくなります。動かしたときは、もう一度「導入.bat」を実行してください。")
    return 0


def delete_data():
    """データフォルダから、このツールが作ったものだけを消す。全部消えたらTrue。"""
    if not os.path.isdir(config.DATA_DIR):
        return True
    speech.stop_speech()
    time.sleep(0.5)  # 読み上げ中のワーカーが止まるのを待つ
    shutil.rmtree(speech.CACHE_DIR, ignore_errors=True)
    for name in os.listdir(config.DATA_DIR):
        if name.startswith(("settings.json", "state.json", "state.lock", "engine.lock", "debug.log")):
            speech._remove(os.path.join(config.DATA_DIR, name))
    try:
        os.rmdir(config.DATA_DIR)
    except OSError:
        return False
    return True


def uninstall(exe):
    print("シャベルコードを解除しています...")
    ok, out = remove(exe)
    if not ok:
        return fail("解除", out)
    print("解除できました。Claude Code を開き直してください。\n")
    try:
        answer = input("声や速さなどの設定も削除しますか? 削除するなら y、残すなら そのまま Enter: ")
    except EOFError:
        answer = ""
    if answer.strip().lower() in ("y", "ｙ"):
        print("設定を削除しました。" if delete_data() else f"一部を削除できませんでした: {config.DATA_DIR}")
    else:
        print("設定は残しました。")
    return 0


def main(action):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    exe = find_claude()
    if not exe:
        print("Claude Code が見つかりませんでした。先に Claude Code(単体版)を入れてください。")
        return 1
    return install(exe) if action == "install" else uninstall(exe)


if __name__ == "__main__":
    if sys.argv[1:] not in (["install"], ["uninstall"]):
        sys.exit("usage: installer.py install|uninstall")
    sys.exit(main(sys.argv[1]))
