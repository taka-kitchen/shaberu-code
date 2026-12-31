"""話し方の系統ごとの語尾と、Claudeに渡す指示文。"""
import random

NAMES = {"none": "未選択", "serious": "まじめ系", "frank": "フランク系", "playful": "おふざけ系"}
ENDING_PROB = 0.15  # 語尾を付ける確率

SERIOUS_CLOSINGS = ("以上です。", "ご確認ください。")  # 文にはつなげず、最後に別の文として足す
ENDINGS = {
    "frank": ("よー", "って感じ!"),
    "playful": ("ってわけよ!", "のだ!"),
}
# 語尾を付けない文の終わり(丁寧な文や、すでに語尾がある文)
_NO_ENDING = ("よ", "ね", "か", "です", "ます", "でした", "ました", "ません", "でしょう", "ください")
_PLAIN = tuple("たるくすつむうぐぶい")
# 自然につながる文の終わりが決まっている語尾。「〜」はVOICEVOXが読まないので「ー」で伸ばす
_ONLY_AFTER = {"のだ!": _PLAIN, "よー": _PLAIN + ("だ",)}

_TONES = {
    "none": "",
    "serious": "\n- 口調は「です・ます」の丁寧な言い方にする。",
    "frank": "\n- 口調は友達に話すような、くだけた言い方にする。なるべく「〜した」「〜だ」のような言い切りで終える。",
    "playful": "\n- 口調は大げさで陽気な言い方にする。ただし内容は正確に。なるべく「〜した」「〜だ」のような言い切りで終える。",
}


def add_ending(sentence, style):
    """言い切りの文に、ときどき語尾を足す。"""
    if style not in ENDINGS or sentence[-1:] in "!?!?":
        return sentence
    body = sentence.rstrip("。")
    if not body or body.endswith(_NO_ENDING) or random.random() >= ENDING_PROB:
        return sentence
    choices = [e for e in ENDINGS[style] if body.endswith(_ONLY_AFTER.get(e, ""))]
    return body + random.choice(choices)


def add_endings(sentences, style):
    """文の並びに、系統に合わせた語尾や締めを足す。"""
    out = [add_ending(s, style) for s in sentences]
    if style == "serious" and out and out[-1][-1:] not in "!?!?" and random.random() < ENDING_PROB:
        out.append(random.choice(SERIOUS_CLOSINGS))
    return out


def session_prompt(style="none"):
    """会話の開始時にClaudeへ渡す指示文。"""
    return """[シャベルコード] 返答は音声でも読み上げられます。次の決まりで、読み上げ用の一言を書いてください。
- 返答の最後に、🗣で始まる1行を書く。返答の要点を1〜2文、40字前後でまとめる。
- 利用者の許可が要りそうな操作の前にも、何をするかを🗣で始まる1行で書く。
- 英単語・コマンド・URL・記号・絵文字は入れない。「!」「?」は使ってよい。
- ファイル名だけは例外で、「report.txt」のようにそのまま書く(ひらがなやカタカナに直さない)。フォルダのパスは書かない。
- 数字は漢数字で書く。
- 利用者自身の指示と食い違うときは、利用者の指示を優先する。""" + _TONES.get(style, "")
