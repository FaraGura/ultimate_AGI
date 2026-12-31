"""Словарь смыслов (RuWordNet): незнакомое слово Эхо смотрит сама и рассуждает дальше.

Запуск из корня проекта:  python -m pytest -q tests/test_thesaurus.py
Нужна data/thesaurus/thesaurus.db (tools/build_thesaurus.py); без неё тест пропускается.
"""
import os
import sys
import tempfile
import logging

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_thes_"), "test_memory.db")

from memory.thesaurus import Thesaurus

TH = Thesaurus()
pytestmark = pytest.mark.skipif(not TH.available(), reason="нет data/thesaurus/thesaurus.db")


def test_sense_choice_prefers_toddler_world():
    assert "птицы" in TH.title(TH.choose("крыло"))            # не «крыло партии» и не «крыло колеса»
    assert "обоняния" in TH.title(TH.choose("нос"))           # не «носок обуви»
    assert "животного" in TH.title(TH.choose("хвост"))
    assert ("хвост", "PART_OF", "животное") in TH.facts("хвост")


def test_echo_looks_up_unknown_words():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    a = core.generate_response("Хвост часть тела?")
    assert "словаре" in a and "часть тела" in a, a
    a = core.generate_response("Кит рыба?")
    assert "Думаю, нет" in a and "млекопитающее" in a, a
    a = core.generate_response("Кошка животное?")
    assert a.startswith("[ВЫВОД]") and "Да" in a and "словаре" in a, a
    # то, что сказал человек, словарь не перебивает
    core.generate_response("Гнурлик — это птица")
    assert core.look_up_word("гнурлик") == []
    core.shutdown()
