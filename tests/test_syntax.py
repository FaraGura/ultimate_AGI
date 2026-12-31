"""Синтаксис и чтение по дереву: «который», «часть», «или», «обычно/часто», «у X есть Y».

Запуск из корня проекта:  python -m pytest -q tests/test_syntax.py
Использует временную базу — рабочую unified_memory_v14.db не трогает.
"""
import os
import sys
import tempfile
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_syn_"), "test_memory.db")

from speech import syntax


def tree(text):
    return {(t.text, t.rel, t.head) for t in syntax.parse(text)}


def test_parser_builds_tree():
    assert syntax.available()
    t = tree("Гнездо находится на дереве или земле.")
    assert ("Гнездо", "nsubj", 2) in t and ("земле", "conj", 4) in t
    # без точки дерево то же, что с точкой
    assert [(x.rel, x.head) for x in syntax.parse("Слон большой")] == [("nsubj", 2), ("root", 0)]


def test_reader_reads_roles():
    import pymorphy3
    from speech.reader import Reader
    r = Reader(pymorphy3.MorphAnalyzer())
    cases = {
        "Крыло — это часть тела птицы.": [("крыло", "PART_OF", "тело")],
        "Котёнок — это детёныш, который похож на кошку.": [("котёнок", "IS_A", "детёныш"),
                                                           ("котёнок", "SIMILAR_TO", "кошка")],
        "Гнездо — это место, где птенец растёт.": [("гнездо", "IS_A", "место"), ("птенец", "LOCATED_IN", "гнездо")],
        "Гнездо находится на дереве или земле.": [("гнездо", "LOCATED_IN", "дерево"),
                                                  ("гнездо", "LOCATED_IN", "земля")],
        "Сооружение часто прямоугольное.": [("сооружение", "CAN_BE", "прямоугольный")],
        "Дом обычно большой.": [("дом", "HAS_PROPERTY", "большой")],
        "Ноги нужны для опоры.": [("нога", "USED_FOR", "опора")],
        "У птицы есть клюв.": [("птица", "HAS", "клюв")],
        "Самка не является предметом.": [("самка", "NOT_IS_A", "предмет")],
        "Хвост — это часть животного, который помогает ему балансировать.":
            [("хвост", "PART_OF", "животное"), ("хвост", "CAN_DO", "помогать балансировать")],
        "Крыло часть тела.": [("крыло", "PART_OF", "тело")],
    }
    for text, want in cases.items():
        assert r.read(text) == want, (text, r.read(text))
    assert r.read("Он предназначен для жилья.") == []          # «он» — неизвестно кто: не выдумывает


def test_learns_and_answers_by_tree():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    core.set_teaching_mode(True)
    for line in ["Крыло — это часть тела птицы", "Котёнок — это детёныш, который похож на кошку",
                 "Ноги нужны для опоры", "Сооружение часто прямоугольное"]:
        assert core.generate_response(line) == "ok", line
    core.set_teaching_mode(False)
    a = core.generate_response("Крыло часть тела?")
    assert "Да" in a and "часть тела" in a, a
    a = core.generate_response("Котёнок похож на кошку?")
    assert "Да" in a, a
    a = core.generate_response("Что такое нога?")
    assert "нужна для опоры" in a, a
    a = core.generate_response("Лапа — это часть тела")
    assert "лапа — часть тела" in a, a
    core.shutdown()


if __name__ == "__main__":
    test_parser_builds_tree()
    test_reader_reads_roles()
    test_learns_and_answers_by_tree()
    print("OK")
