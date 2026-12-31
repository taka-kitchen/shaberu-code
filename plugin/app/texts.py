"""読み上げ文を作る(画面や音に依存しない。標準ライブラリのみ)。"""
import json
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
READING_FILE = os.path.join(_HERE, "reading.json")  # 読み方の対応表(拡張子・道具・英単語)
VOICE_MARK = "\U0001F5E3"  # 読み上げ用の一言の行の先頭に付く絵文字
PERMISSION_ASK = "許可をお願いします。"
DONE_TEXT = "作業が終わったよ"
IDLE_TEXT = "入力を待っているよ"



def _base(token):
    return re.split(r"[\\/]", token.strip("\"'"))[-1]


def _load_reading():
    try:
        with open(READING_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    lower = lambda d: {str(k).lower(): v for k, v in (d or {}).items() if not str(k).startswith("_")}
    return lower(data.get("extensions")), lower(data.get("words"))


def spoken_name(filename):
    """ファイル名を読み上げ用に直す。 speak_state.py → パイソンファイルのスピーク、ステート
    拡張子は種類の言い方に、_ - . は間をあけ、英単語は対応表(reading.json)で読みに直す。"""
    exts, words = _load_reading()
    name = filename.strip()
    if not name:
        return "ファイル"
    stem, ext = name, ""
    if "." in name.lstrip("."):
        stem, ext = name.rsplit(".", 1)
    parts = []
    for tok in re.split(r"[_\-\s.]+", stem):
        if tok:
            parts.append(words.get(tok.lower(), tok))
    body = "、".join(parts)
    if name.startswith(".") and not ext:
        body = "ドット、" + body  # .gitignore などの隠しファイル
    if not ext:
        return body or "ファイル"
    kind = exts.get(ext.lower(), ext)
    return f"{kind}ファイルの{body}" if body else f"{kind}ファイル"


# 「フォルダ/名前.拡張子」を見つける。フォルダ部分は読まずに捨て、名前だけを読み方に直す
_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])"
    r"(?:[A-Za-z]:[\\/])?(?:[A-Za-z0-9_\-.~]+[\\/])*"       # フォルダ(捨てる)。日本語は含めない
    r"([A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*\.[A-Za-z][A-Za-z0-9]*)"  # 名前.拡張子
)


def speak_filenames(text):
    """文の中のファイル名を、許可確認と同じ読み方に直す。文を区切る前に呼ぶ(「.」で切れないように)。"""
    return _FILENAME_RE.sub(lambda m: spoken_name(m.group(1)), text)


def spoken_tool(tool_name):
    """道具の名前を読み上げ用に直す(reading.json の tools)。対応表になければそのまま。"""
    try:
        with open(READING_FILE, encoding="utf-8") as f:
            tools = json.load(f).get("tools") or {}
    except (OSError, ValueError):
        tools = {}
    return tools.get(str(tool_name).lower(), tool_name)


def _names(command, limit=2):
    """コマンドから、ファイル名らしいものを最大limit個、名前だけにして返す。"""
    tokens = re.findall(r"\"[^\"]+\"|'[^']+'|\S+", command)
    found = []
    for t in tokens[1:]:
        if t.startswith("-"):
            continue
        b = _base(t)
        if re.search(r"\w", b) and ("." in b or "/" in t or "\\" in t) and "*" not in b:
            found.append(b)
    return found[-limit:]


def _is_local_only(command):
    hosts = re.findall(r"https?://([^/\s:\"']+)", command)
    return all(h in ("localhost", "127.0.0.1") for h in hosts)


def classify_command(command):
    """(危険の種類 or None, 内容の言葉) を返す。パスやコマンドは読まず、何をするかに直す。"""
    c = command
    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'", "''", c)  # 引用符の中の > などは無視する

    def target_of(pattern):
        """その操作をしている部分(; && | で区切った1つ)だけからファイル名を拾う。"""
        for seg in re.split(r"&&|\|\||[;|\n]", c):
            if re.search(pattern, seg):
                names = _names(seg)
                if names:
                    return "と".join(spoken_name(n) for n in names)
        return "ファイル"

    # --- はっきり言う種類 ---
    delete_pat = r"(^|[\s;&|(])(rm|del|erase|rmdir|rd|ri|Remove-Item)(\s|$)|git\s+(clean|reset\s+--hard)|git\s+branch\s+-D"
    if re.search(delete_pat, c):
        return "delete", f"{target_of(delete_pat)}を削除する操作です"
    if re.search(
        r"\b(npm|pnpm|yarn|pip3?|pipx|winget|choco|scoop|brew|apt(-get)?|cargo|gem)\s+(install|add|i)\b|Install-Module|-m\s+pip\s+install",
        c,
    ):
        return "install", "ソフトをインストールする操作です"
    if re.search(r"\bgit\s+push\b|\b(scp|rsync|sftp|ftp)\b", c):
        return "send", "外部へ送信する操作です"
    if re.search(r"\b(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b", c) and not _is_local_only(c):
        return "net", "外部のサイトと通信する操作です"
    if (
        re.search(r"(?<![\d&>])>(?!>|&|=)\s*\S", unquoted)
        or re.search(r"(^|[\s;&|(])(mv|move|Move-Item|Set-Content|Out-File)(\s|$)|sed\s+-i|git\s+checkout\s+--", c)
    ):
        redirect = re.search(r"(?<![\d&>])>(?!>|&|=)\s*(\"[^\"]+\"|'[^']+'|\S+)", unquoted + " ")
        m2 = re.search(r"(?<![\d&>])>(?!>|&|=)\s*(\"[^\"]+\"|'[^']+'|\S+)", c)
        if redirect and m2:  # 書き出し先の名前を言う
            return "overwrite", f"{spoken_name(_base(m2.group(1)))}を上書きする操作です"
        return "overwrite", f"{target_of(r'(mv|move|Move-Item|Set-Content|Out-File|sed|git)')}を上書きする操作です"
    # --- ふつうの操作 ---
    if re.search(r"\bgit\s+commit\b", c):
        return None, "コミットしていい?"
    if re.search(r"\bgit\s+(status|diff|log|show|branch)\b", c):
        return None, "gitの状態を調べていい?"
    m = re.search(r"\b(python3?|py|node)\b(?:\s+-\S+)*\s+(\S+\.(?:py|js))", c)
    if m:
        return None, f"{spoken_name(_base(m.group(2)))}を実行していい?"
    if re.search(r"\b(python3?|py)\b", c):
        return None, "Pythonを実行していい?"
    if re.search(r"\bnpm\s+(run|test|start)\b", c):
        return None, "npmのスクリプトを実行していい?"
    if re.search(r"\b(curl|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b", c):
        return None, "ローカルのサーバーに接続していい?"
    if re.search(
        r"(^|[\s;&|(])(ls|dir|cat|type|head|tail|grep|rg|find|Get-ChildItem|Get-Content|Get-Item|Select-String|Test-Path)(\s|$)", c
    ):
        return None, "ファイルを調べていい?"
    if re.search(r"(^|[\s;&|(])(mkdir|md|New-Item)(\s|$)", c):
        return None, "ファイルかフォルダを作っていい?"
    return None, "コマンドを実行していい?"


def describe(tool_name, tool_input):
    """(危険の種類 or None, 内容の言葉) を返す。"""
    ti = tool_input or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    name = spoken_name(_base(path)) if path else "ファイル"
    if tool_name == "Write":
        if path and os.path.exists(path):
            return "overwrite", f"{name}を上書きする操作です"
        return None, f"{name}を新しく作っていい?"
    if tool_name in ("Edit", "MultiEdit", "NotebookEdit"):
        return None, f"{name}を書き換えていい?"
    if tool_name == "Read":
        return None, f"{name}を読んでいい?"
    if tool_name in ("Bash", "PowerShell"):
        return classify_command(ti.get("command") or "")
    if tool_name in ("WebFetch", "WebSearch"):
        return "net", "外部のサイトと通信する操作です"
    if tool_name in ("Agent", "Task"):
        return None, "サブエージェントを動かしていい?"
    if tool_name.startswith("mcp__"):
        return "net", "外部のツールを使う操作です"
    return None, f"{spoken_tool(tool_name)}を使っていい?"


def last_voice_line(text):
    """文章の中から、最後の🗣の行(🗣を除いた中身)を返す。なければNone。"""
    for ln in reversed((text or "").splitlines()):
        ln = ln.strip()
        if ln.startswith(VOICE_MARK):
            # 絵文字の後ろに、見えない文字(U+FE0F)が付くことがある
            return ln[len(VOICE_MARK):].lstrip("\ufe0f").strip() or None
    return None


def find_voice_line(transcript_path, last_only=False):
    """Claudeの直近の発言(まだ道具の結果が返ってきていない範囲)から🗣の行を探す。
    last_only=Trueなら、最後の発言1つだけを見る(作業完了用)。"""
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 400_000))
            raw = f.read().decode("utf-8", errors="ignore")
    except (OSError, TypeError):
        return None
    for line in reversed(raw.splitlines()):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        kind = obj.get("type")
        if kind == "user":
            return None  # ここより前は別の操作
        if kind != "assistant":
            continue
        content = (obj.get("message") or {}).get("content")
        texts = [content] if isinstance(content, str) else [
            b.get("text", "") for b in (content or []) if isinstance(b, dict) and b.get("type") == "text"
        ]
        for text in reversed(texts):
            found = last_voice_line(text)
            if found:
                return found
        if last_only and texts:
            return None  # 最後の発言に🗣がなければ、なしとする
    return None


def done_text(event, summary=True):
    """返答の完了の読み上げ文。直近の返答の最後の🗣の行。なければ固定の一言。
    summary=False(要約の読み上げがオフ)なら、常に固定の一言。"""
    if not summary:
        return DONE_TEXT
    voice = last_voice_line(event.get("last_assistant_message"))
    if not voice:
        voice = find_voice_line(event.get("transcript_path"), last_only=True)
    return speak_filenames(voice) if voice else DONE_TEXT


def question_text(event):
    """AskUserQuestionの読み上げ文。全部の質問を順に、質問文と選択肢の名前だけ(説明は読まない)。
    複数のときは「一つ目、二つ目」と番号を付ける。長すぎれば、20秒の上限で途中で止まる。"""
    qs = (event.get("tool_input") or {}).get("questions") or []
    if not qs:
        return "質問があるよ。"
    nums = "一二三四五六七八九"
    parts = []
    for i, q in enumerate(qs):
        text = str(q.get("question", "")).strip()
        if text[-1:] not in "。！？!?":
            text += "。"
        labels = [str(o.get("label", "")).strip() for o in q.get("options") or [] if isinstance(o, dict)]
        labels = [x for x in labels if x]
        if labels:
            text += "選択肢は、" + "、".join(labels) + "。"
        if len(qs) > 1:
            text = f"{nums[i] if i < len(nums) else i + 1}つ目、{text}"
        parts.append(text)
    return speak_filenames("".join(parts))


def permission_text(event):
    """許可確認の読み上げ文を作る。危険な操作は🗣を使わず、はっきり言う。"""
    danger, what = describe(event.get("tool_name", ""), event.get("tool_input"))
    if danger:
        return f"注意。{what}。{PERMISSION_ASK}"
    voice = find_voice_line(event.get("transcript_path"))
    if voice:
        return f"{speak_filenames(voice).rstrip()} {PERMISSION_ASK}"
    return f"{what} {PERMISSION_ASK}"
