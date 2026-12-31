"""Сборка тезауруса Эхо из RuWordNet 2.0 (тезаурус русского языка, НИВЦ МГУ).

Запуск (один раз, разработчиком):
    python tools/build_thesaurus.py путь/к/ruwordnet-2021.db
Результат — data/thesaurus/thesaurus.db: компактная база в формате Эхо. Её читает memory/thesaurus.py.

Исходник (ruwordnet-2021.db, ~100 МБ) — SQLite из пакета python-ruwordnet
(https://github.com/avidale/python-ruwordnet/releases). Готовая база Эхо лежит только на этом
компьютере и в репозиторий не попадает (см. .gitignore).
"""
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "data", "thesaurus")
OUT = os.path.join(OUT_DIR, "thesaurus.db")


def key(word: str) -> str:
    return word.lower().replace("ё", "е").strip()


def main(src: str):
    os.makedirs(OUT_DIR, exist_ok=True)
    if os.path.exists(OUT):
        os.remove(OUT)
    a = sqlite3.connect(src)
    b = sqlite3.connect(OUT)
    b.executescript("""
        CREATE TABLE synset (id TEXT PRIMARY KEY, title TEXT, pos TEXT, gloss TEXT);
        CREATE TABLE word (word TEXT, synset TEXT, lemma TEXT);
        CREATE TABLE rel (a TEXT, type TEXT, b TEXT);
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    b.executemany("INSERT INTO synset VALUES (?,?,?,?)",
                  ((i, t.lower(), p, (d or "").strip()) for i, t, d, p in
                   a.execute("SELECT id, title, definition, part_of_speech FROM synset")))
    b.executemany("INSERT INTO word VALUES (?,?,?)",
                  ((key(n), s, (l or n).lower()) for n, l, s in a.execute("SELECT name, lemma, synset_id FROM sense")))
    rels = [("hypernym_relation", "hyponym_id", "hypernym_id", "hyper"),
            ("meronymy_relation", "meronym_id", "holonym_id", "part"),
            ("antonymy_relation", "left_id", "right_id", "anto"),
            ("cause_relation", "cause_id", "effect_id", "cause"),
            ("entailment_relation", "premise_id", "conclusion_id", "entail"),
            ("instance_relation", "instance_id", "class_id", "instance"),
            ("domain_relation", "domain_item_id", "domain_id", "domain"),
            ("pos_synonymy_relation", "left_id", "right_id", "pos_syn")]
    for table, x, y, t in rels:
        b.executemany("INSERT INTO rel VALUES (?,?,?)", ((p, t, q) for p, q in a.execute(f"SELECT {x}, {y} FROM {table}")))
    b.executescript("""
        CREATE INDEX idx_word ON word(word);
        CREATE INDEX idx_word_syn ON word(synset);
        CREATE INDEX idx_rel_a ON rel(a, type);
        CREATE INDEX idx_rel_b ON rel(b, type);
    """)
    b.execute("INSERT INTO meta VALUES ('source', 'RuWordNet 2.0 (2021)')")
    b.commit()
    b.execute("VACUUM")
    b.close()
    print("готово:", OUT, os.path.getsize(OUT) // 2 ** 20, "МБ")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "ruwordnet-2021.db"))
