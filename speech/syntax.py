"""Синтаксис: кто к кому относится в предложении (дерево зависимостей).

Морфология (pymorphy3) знает отдельные слова. Синтаксис связывает их: «которой» относится
к «части тела», «или» соединяет «дереве» и «земле», «кит» — подлежащее при «рыба».

Устройство — переложенный на чистый Python разборщик Slovnet (проект Natasha, лицензия MIT,
data/syntax/LICENSE_slovnet_natasha.txt). Веса лежат в data/syntax/ в собственном формате Эхо,
собраны один раз скриптом tools/build_syntax_model.py. Здесь нет numpy и никаких библиотек —
только стандартный Python, поэтому разбор работает везде, где запускается Эхо.

Как считает (каждое слово — вектор чисел):
  1. слово → 300 чисел из сжатого словаря Navec (250 тыс. слов) + 30 чисел «формы» (Мама, мама, 5, «,»);
  2. три свёрточных слоя смотрят на слово вместе с соседями слева и справа;
  3. для каждого слова выбирается «хозяин» — слово, к которому оно относится (или корень);
  4. для каждой пары «слово — хозяин» выбирается тип связи: nsubj (подлежащее), obj (дополнение),
     acl:relcl (придаточное «который»), conj (однородное), case (предлог) и т. д. — всего 44.

    from speech.syntax import parse
    for t in parse("Крыло — это часть тела птицы, которой она летает."):
        print(t.id, t.text, t.head, t.rel)
"""
import gzip
import json
import os
import re
import threading
from collections import OrderedDict
from array import array
from operator import mul
from typing import List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "syntax")


class Token:
    __slots__ = ("id", "text", "head", "rel")

    def __init__(self, id: int, text: str, head: int, rel: str):
        self.id = id            # номер слова, с 1
        self.text = text
        self.head = head        # номер хозяина, 0 — корень предложения
        self.rel = rel          # тип связи с хозяином

    def __repr__(self):
        return f"{self.id}:{self.text}<{self.rel}:{self.head}>"


# ─── Токены и «форма» слова (как в slovnet.shape) ─────────────────
PUNCTS = ("!#$%&()[]\\/*+,.:;<=>?@^_{|}~" "-‐−‒⁃–—―" "`\"'«»„“ʼʻ”" "№…")
_TYPE = re.compile(r"(?P<RU>[а-яё]+)|(?P<EN>[a-z]+)|(?P<NUM>[+-]?\d+)|(?P<PUNCT>[%s]+)" % re.escape(PUNCTS),
                   re.IGNORECASE)
# слово (с дефисами внутри: «мама-птица», «кто-то»), число (3, 2.5), многоточие, любой другой знак
_TOKEN = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*|\d+(?:[.,]\d+)?|\.\.\.|…|\?!|!\?|\S")


def tokenize(text: str) -> List[str]:
    return _TOKEN.findall(text)


def _outline(w: str) -> str:
    if len(w) == 1:
        return "X" if w.isupper() else "x"
    if w.isupper():
        return "XX"
    if w.islower():
        return "xx"
    if w[0].isupper() and w[1:].islower():
        return "Xx"
    if "-" in w:
        a, b = w.split("-", 1)
        if len(a) > 1 and a[0].isupper() and a[1:].islower() and len(b) > 1 and b[0].isupper() and b[1:].islower():
            return "Xx-Xx"
    return "OTHER"


def word_shape(w: str) -> str:
    m = _TYPE.match(w)
    kind = m.lastgroup if m else "OTHER"
    if kind in ("RU", "EN"):
        return f"{kind}_{_outline(w)}"
    if kind == "PUNCT":
        return "PUNCT_" + (w if len(w) == 1 and w in PUNCTS else "OTHER")
    return kind


# ─── Модель ───────────────────────────────────────────────────────
def _read_parts(path: str, name: str) -> bytes:
    """Большой файл хранится кусками по 5 МБ (words.bin.part0, part1, …) — так его проще
    переносить между устройствами. Целый файл тоже читается, если он есть."""
    whole = os.path.join(path, name)
    if os.path.exists(whole):
        with open(whole, "rb") as f:
            return f.read()
    chunks, i = [], 0
    while os.path.exists(os.path.join(path, f"{name}.part{i}")):
        with open(os.path.join(path, f"{name}.part{i}"), "rb") as f:
            chunks.append(f.read())
        i += 1
    return b"".join(chunks)


def _dot(a, b):
    return sum(map(mul, a, b))


class SyntaxModel:
    def __init__(self, path: str = DATA):
        with open(os.path.join(path, "model.json"), encoding="utf8") as f:
            meta = json.load(f)
        self.rels = meta["rels"]
        self.shape_ids = {s: i for i, s in enumerate(meta["shapes"])}
        flat = array("f")
        with open(os.path.join(path, "model.bin"), "rb") as f:
            flat.frombytes(f.read())
        ix = meta["arrays"]

        def get(name):
            info = ix[name]
            shape, off = info["shape"], info["offset"]
            size = 1
            for d in shape:
                size *= d
            data = flat[off:off + size].tolist()
            if len(shape) == 1:
                return data
            row = size // shape[0]
            return [data[i * row:(i + 1) * row] for i in range(shape[0])]

        self.shape_emb = get("shape_emb")
        self.layers = []
        for i in range(meta["layers"]):
            self.layers.append((get(f"conv{i}.w"), get(f"conv{i}.b"), meta["padding"][i],
                                get(f"norm{i}.weight"), get(f"norm{i}.bias"),
                                get(f"norm{i}.mean"), get(f"norm{i}.std")))
        self.parts = {}
        for part in ("head", "rel"):
            kernel = get(f"{part}.kernel")                       # 32 x 32 (head) или 32 x 1440 (rel)
            cols = [list(c) for c in zip(*kernel)]               # по столбцам — для скалярных произведений
            self.parts[part] = (get(f"{part}.head.w"), get(f"{part}.head.b"),
                                get(f"{part}.tail.w"), get(f"{part}.tail.b"),
                                get(f"{part}.root"), cols)

        # слова: сжатые векторы (product quantization) — слово хранится 100 байтами-номерами кусочков
        self.qdim, self.chunk = meta["qdim"], meta["chunk"]
        codes = array("f")
        with open(os.path.join(path, "codes.bin"), "rb") as f:
            codes.frombytes(f.read())
        cent = meta["centroids"]
        c = codes.tolist()
        step = self.chunk
        self.codes = [[c[(q * cent + k) * step:(q * cent + k + 1) * step] for k in range(cent)]
                      for q in range(self.qdim)]
        self.word_index = _read_parts(path, "words.bin")
        with gzip.open(os.path.join(path, "words.txt.gz"), "rt", encoding="utf8") as f:
            words = f.read().split("\n")
        self.word_ids = {w: i for i, w in enumerate(words)}
        self.unk = self.word_ids["<unk>"]

    # ── шаги сети ──
    def _embed(self, word: str) -> list:
        wid = self.word_ids.get(word.lower(), self.unk)
        row = self.word_index[wid * self.qdim:(wid + 1) * self.qdim]
        vec = []
        codes = self.codes
        for q, k in enumerate(row):
            vec.extend(codes[q][k])
        vec.extend(self.shape_emb[self.shape_ids.get(word_shape(word), self.shape_ids["OTHER"])])
        return vec

    @staticmethod
    def _layer(xs, layer):
        weight, bias, pad, nw, nb, nm, ns = layer
        zero = [0.0] * len(xs[0])
        padded = [zero] * pad + xs + [zero] * pad
        k = len(padded) - len(xs) + 1           # ширина окна (3)
        out = []
        for t in range(len(xs)):
            window = []
            for j in range(k):
                window.extend(padded[t + j])
            row = []
            for f, w in enumerate(weight):
                v = _dot(w, window) + bias[f]
                if v < 0.0:
                    v = 0.0
                row.append((v - nm[f]) / ns[f] * nw[f] + nb[f])
            out.append(row)
        return out

    @staticmethod
    def _ff(w, b, x):
        out = []
        for row, bias in zip(w, b):
            v = _dot(row, x) + bias
            out.append(v if v > 0.0 else 0.0)
        return out

    def parse_words(self, words: List[str]) -> List[Token]:
        if not words:
            return []
        xs = [self._embed(w) for w in words]
        for layer in self.layers:
            xs = self._layer(xs, layer)

        # хозяин каждого слова
        hw, hb, tw, tb, root, kcols = self.parts["head"]
        full = [root] + xs
        heads = [self._ff(hw, hb, x) for x in full]
        tails = [self._ff(tw, tb, x) for x in full]
        head_ids = []
        for i in range(1, len(full)):
            hk = [_dot(heads[i], col) for col in kcols]
            scores = [_dot(hk, t) for t in tails]
            head_ids.append(max(range(len(scores)), key=scores.__getitem__))

        # тип связи
        hw, hb, tw, tb, root, kcols = self.parts["rel"]
        full = [root] + xs
        hidden = len(hw)
        rels = []
        for i, h in enumerate(head_ids):
            hv = self._ff(hw, hb, full[h])
            tv = self._ff(tw, tb, xs[i])
            x = [_dot(hv, col) for col in kcols]
            scores = [_dot(x[r * hidden:(r + 1) * hidden], tv) for r in range(len(x) // hidden)]
            rels.append(self.rels[max(range(len(scores)), key=scores.__getitem__)])
        return [Token(i + 1, w, h, r) for i, (w, h, r) in enumerate(zip(words, head_ids, rels))]


_model: Optional[SyntaxModel] = None
_lock = threading.Lock()
_failed = False


def available() -> bool:
    return os.path.exists(os.path.join(DATA, "model.bin")) and not _failed and (
        os.path.exists(os.path.join(DATA, "words.bin")) or os.path.exists(os.path.join(DATA, "words.bin.part0")))


def model() -> Optional[SyntaxModel]:
    """Модель грузится один раз, при первом разборе (около секунды)."""
    global _model, _failed
    if _model is None and not _failed:
        with _lock:
            if _model is None and not _failed:
                try:
                    _model = SyntaxModel()
                except Exception:
                    _failed = True
    return _model


_cache: "OrderedDict[str, List[Token]]" = OrderedDict()
CACHE_SIZE = 2000


def parse(text: str) -> List[Token]:
    """Разбор одного предложения. Без модели — пустой список (Эхо работает и без синтаксиса).
    Повторные фразы не разбираются заново: последние 2000 разборов помнятся."""
    key = text.strip()
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return [Token(t.id, t.text, t.head, t.rel) for t in hit]
    m = model()
    if not m:
        return []
    words = tokenize(key)
    # сеть училась на предложениях с точкой: без неё дерево заметно хуже («Слон большой» теряет корень)
    added = bool(words) and words[-1] not in (".", "!", "?", "…", "...", "?!", "!?")
    toks = m.parse_words(words + ["."] if added else words)
    if added:
        toks = toks[:-1]
    _cache[key] = toks
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return [Token(t.id, t.text, t.head, t.rel) for t in toks]
