"""設定の読み書きと、データの置き場所(標準ライブラリのみ)。"""
import json
import os
import time

DATA_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local"), "ShaberuCode"
)
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

SPEED_STEPS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5)  # 選べる速さ
STYLES = ("none", "serious", "frank", "playful")

DEFAULTS = {
    "version": 1,
    "speaker": 3,  # ずんだもん(ノーマル)
    "speed": 1.0,
    "volume": 1.0,
    "scenes": {"done": True, "permission": True, "question": True, "idle": True},
    "summary": True,
    "auto_start_engine": True,
    "style": "none",
}


def _number(v, low, high):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        raise ValueError
    return v


def _flag(v):
    if not isinstance(v, bool):
        raise ValueError
    return v


def normalize(data):
    """全項目そろった設定を返す。ない・おかしい項目だけ初期値にする。"""
    data = data if isinstance(data, dict) else {}
    out = json.loads(json.dumps(DEFAULTS))
    checks = {
        "speaker": lambda v: int(_number(v, 0, 2**31)),
        "speed": lambda v: min(SPEED_STEPS, key=lambda s: abs(s - _number(v, 0.5, 2.5))),
        "volume": lambda v: float(_number(v, 0.0, 2.0)),
        "summary": _flag,
        "auto_start_engine": _flag,
    }
    for key, check in checks.items():
        try:
            out[key] = check(data[key])
        except (KeyError, ValueError):
            pass
    if data.get("style") in STYLES:
        out["style"] = data["style"]
    scenes = data.get("scenes")
    if isinstance(scenes, dict):
        for name in out["scenes"]:
            if isinstance(scenes.get(name), bool):
                out["scenes"][name] = scenes[name]
    return out


def load():
    """設定を読む。ファイルがない・壊れているときは初期値。例外は出さない。"""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return normalize(json.load(f))
    except (OSError, ValueError):
        return normalize({})


def save(data):
    """整えてから保存する。一時ファイルに書いてから置き換えるので、途中で壊れたファイルは残らない。"""
    data = normalize(data)
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = f"{SETTINGS_FILE}.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        for i in range(25):  # ほかのプロセスが読んでいる瞬間は置き換えに失敗するので、待ってやり直す
            try:
                os.replace(tmp, SETTINGS_FILE)
                break
            except PermissionError:
                if i == 24:
                    raise
                time.sleep(0.02)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return data
