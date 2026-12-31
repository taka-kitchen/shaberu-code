"""配布用のzipを作る。 python build.py

公式の埋め込み版Pythonを取ってきてハッシュ値を確かめ、組み立て、個人情報を検査してからzipにする。
"""
import hashlib
import os
import re
import shutil
import sys
import urllib.request
import zipfile

VERSION = "1.0"
PY_URL = "https://www.python.org/ftp/python/3.13.11/python-3.13.11-embed-amd64.zip"
PY_SHA256 = "1ec066fb61ba5e8c73e29e048cd07c26850f74585e3a116005135b31b8004890"

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
DIST = os.path.join(HERE, "dist")
NAME = f"ShaberuCode_v{VERSION}"
OUT = os.path.join(DIST, NAME)
WORDS_FILE = os.path.join(HERE, "local", "private_words.txt")


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def get_python():
    """埋め込み版Pythonのzipのパスを返す。前に取ったものがあれば使う。"""
    path = os.path.join(BUILD, os.path.basename(PY_URL))
    if not os.path.exists(path):
        os.makedirs(BUILD, exist_ok=True)
        print("取得:", PY_URL)
        urllib.request.urlretrieve(PY_URL, path + ".part")
        os.replace(path + ".part", path)
    if sha256(path) != PY_SHA256:
        sys.exit(f"Pythonのハッシュ値が違います。中止します: {path}")
    return path


def assemble(python_zip):
    """dist に、解凍後と同じ形のフォルダを作る。"""
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    plugin = os.path.join(OUT, "plugin")
    shutil.copytree(os.path.join(HERE, "plugin"), plugin, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    os.makedirs(os.path.join(OUT, ".claude-plugin"))
    for name in sorted(os.listdir(os.path.join(HERE, "package"))):
        sub = ".claude-plugin" if name == "marketplace.json" else ""
        shutil.copy(os.path.join(HERE, "package", name), os.path.join(OUT, sub, name))
    with zipfile.ZipFile(python_zip) as z:
        z.extractall(os.path.join(plugin, "python"))
    os.makedirs(os.path.join(plugin, "licenses"))
    shutil.copy(os.path.join(plugin, "python", "LICENSE.txt"), os.path.join(plugin, "licenses", "Python_LICENSE.txt"))


def files_in(folder):
    for base, _, names in os.walk(folder):
        for name in sorted(names):
            yield os.path.join(base, name)


def private_hits():
    """個人情報の言葉が入っているファイルを返す。公式のPython本体は、ハッシュ値を確かめたので見ない。"""
    with open(WORDS_FILE, encoding="utf-8") as f:
        words = [w for w in f.read().splitlines() if w.strip() and not w.startswith("#")]
    if not words:
        sys.exit("検査する言葉がありません。中止します。")
    pattern = re.compile("|".join(f"(?:{w})" for w in words), re.IGNORECASE)
    hits = []
    for path in files_in(OUT):
        rel = os.path.relpath(path, OUT)
        if rel.startswith(os.path.join("plugin", "python") + os.sep):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            m = pattern.search(rel) or pattern.search(f.read())
        if m:
            hits.append(f"{rel}: {m.group(0)}")
    return hits


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if not os.path.exists(WORDS_FILE):
        sys.exit(f"検査する言葉のファイルがありません。中止します: {WORDS_FILE}")
    assemble(get_python())
    hits = private_hits()
    if hits:
        sys.exit("個人情報が見つかりました。中止します。\n" + "\n".join(hits))
    path = OUT + ".zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files_in(OUT):
            z.write(f, os.path.relpath(f, DIST))
    print(f"{path}\n{os.path.getsize(path):,} バイト\nSHA-256: {sha256(path)}")


if __name__ == "__main__":
    main()
