"""Сборка синтаксической модели Эхо из Slovnet + Navec (Natasha).

Запускается ОДИН раз разработчиком, на машине, где стоят numpy, slovnet, navec и natasha:
    python tools/build_syntax_model.py
Результат — data/syntax/ в собственном формате Эхо. Сама Эхо читает его без numpy и
без каких-либо библиотек: speech/syntax.py.

Что берём (лицензия MIT, авторы — проект Natasha, Александр Кукушкин):
  - navec_news_v1_1B_250K_300d_100q — сжатые векторы 250 тыс. слов (product quantization);
  - slovnet_syntax_news_v1 — свёрточная сеть + биаффинный разбор зависимостей.
"""
import gzip
import json
import os
import shutil
import sys
import tarfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "syntax")


def natasha_data():
    import natasha.data as d
    base = os.path.dirname(d.__file__)
    return (os.path.join(base, "emb", "navec_news_v1_1B_250K_300d_100q.tar"),
            os.path.join(base, "model", "slovnet_syntax_news_v1.tar"))


def main():
    navec_path, syntax_path = natasha_data()
    os.makedirs(OUT, exist_ok=True)

    # ── модель синтаксиса ──
    tar = tarfile.open(syntax_path)
    model = json.loads(tar.extractfile("model.json").read())
    vocab = {name: gzip.decompress(tar.extractfile(f"vocabs/{name}.gz").read()).decode("utf8").splitlines()
             for name in ("word", "shape", "rel")}

    def arr(w):
        a = np.frombuffer(tar.extractfile(f"arrays/{w['array']}.bin").read(), w["dtype"])
        return a.reshape(w["shape"]).astype(np.float32)

    blobs, index = [], {}
    offset = 0

    def put(name, a):
        nonlocal offset
        a = np.ascontiguousarray(a, dtype=np.float32)
        index[name] = {"shape": list(a.shape), "offset": offset}
        blobs.append(a.tobytes())
        offset += a.size

    put("shape_emb", arr(model["emb"]["shape"]["weight"]))
    layers = model["encoder"]["layers"]
    for i, layer in enumerate(layers):
        w = arr(layer["conv"]["weight"])            # filters x in x kernel
        put(f"conv{i}.w", w.transpose(0, 2, 1))     # filters x kernel x in — окно «соседи подряд»
        put(f"conv{i}.b", arr(layer["conv"]["bias"]))
        for k in ("weight", "bias", "mean", "std"):
            put(f"norm{i}.{k}", arr(layer["norm"][k]))
    for part in ("head", "rel"):
        m = model[part]
        for side in ("head", "tail"):
            put(f"{part}.{side}.w", arr(m[side]["proj"]["weight"]).T)   # out x in
            put(f"{part}.{side}.b", arr(m[side]["proj"]["bias"]))
        put(f"{part}.root", arr(m["root"]))
        put(f"{part}.kernel", arr(m["kernel"]))
    with open(os.path.join(OUT, "model.bin"), "wb") as f:
        for b in blobs:
            f.write(b)

    # ── слова: сжатые векторы Navec ──
    ntar = tarfile.open(navec_path)
    names = ntar.getnames()
    pq_name = next(n for n in names if n.endswith("pq.bin"))
    vocab_name = next(n for n in names if n.endswith("vocab.bin"))
    buf = ntar.extractfile(pq_name).read()
    vectors, dim, qdim, centroids = np.frombuffer(buf[:16], np.uint32)
    indexes = buf[16:16 + vectors * qdim]
    codes = np.frombuffer(buf[16 + vectors * qdim:], np.float32).reshape(qdim, centroids, -1)
    part = 5000040                                     # кусками по ~5 МБ (кратно 100 байтам — одной строке слова)
    for i in range(0, len(indexes), part):
        with open(os.path.join(OUT, f"words.bin.part{i // part}"), "wb") as f:
            f.write(indexes[i:i + part])               # vectors x qdim, uint8
    with open(os.path.join(OUT, "codes.bin"), "wb") as f:
        f.write(codes.astype(np.float32).tobytes())   # qdim x centroids x chunk
    # словарь Navec должен совпадать со словарём модели — проверяем
    from navec import Navec
    navec = Navec.load(navec_path)
    assert navec.vocab.words == vocab["word"], "словари Navec и Slovnet не совпали"
    with gzip.open(os.path.join(OUT, "words.txt.gz"), "wt", encoding="utf8") as f:
        f.write("\n".join(vocab["word"]))

    meta = {
        "source": "slovnet_syntax_news_v1 + navec_news_v1_1B_250K_300d_100q (Natasha, MIT)",
        "words": int(vectors), "qdim": int(qdim), "centroids": int(centroids), "chunk": int(codes.shape[-1]),
        "layers": len(layers), "padding": [int(l["conv"]["padding"]) for l in layers],
        "shapes": vocab["shape"], "rels": vocab["rel"], "arrays": index,
    }
    with open(os.path.join(OUT, "model.json"), "w", encoding="utf8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    lic = os.path.join(os.path.dirname(os.path.dirname(np.__file__)), "slovnet-0.6.0.dist-info", "LICENSE")
    if os.path.exists(lic):
        shutil.copy(lic, os.path.join(OUT, "LICENSE_slovnet_natasha.txt"))
    print("готово:", OUT, sorted(os.listdir(OUT)))


if __name__ == "__main__":
    sys.exit(main())
