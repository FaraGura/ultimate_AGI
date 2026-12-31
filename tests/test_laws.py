"""Законы природы: ответы не помнятся, а выводятся (memory/laws.py, speech/physics.py).

Запуск из корня проекта:  python -m pytest -q tests/test_laws.py
"""
import math
import os
import sys
import tempfile
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_laws_"), "test_memory.db")

from memory.laws import Laws


def test_derives_chains_from_laws():
    L = Laws()
    mars = L.bodies["марс"]
    t, steps = L.derive({"M": mars["M"], "R": mars["R"], "h": 10.0}, "t")
    assert abs(t - 2.316) < 0.01 and [s["law"] for s in steps] == ["gravity_surface", "fall_height"]
    earth = L.bodies["земля"]
    v2, _ = L.derive({"M": earth["M"], "R": earth["R"]}, "v2")
    assert abs(v2 - 11186) < 20
    rng, _ = L.derive({"M": earth["M"], "R": earth["R"], "v0": 10.0, "ang": math.radians(45)}, "L")
    assert abs(rng - 10.2) < 0.1


def test_echo_answers_and_learns_planets():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    a = core.generate_response("За сколько секунд упадёт камень с 10 метров на Марсе?")
    assert a.startswith("[ЗАКОНЫ]") and "2,32" in a, a
    a = core.generate_response("Как быстро упадёт камень массой 3 кг с 10 метров на Земле?")
    assert "1,43" in a and "не важна" in a, a
    a = core.generate_response("У планеты Кеплер масса 3 массы Земли и радиус 9000 км.")
    assert "Запомнила планету Кеплер" in a, a
    a = core.generate_response("Как быстро упадёт камень с 10 метров на Кеплере?")
    assert "На Кеплере" in a and "1,16" in a, a
    a = core.generate_response("Как ты это узнала?")
    assert "закон" in a, a
    core.shutdown()
