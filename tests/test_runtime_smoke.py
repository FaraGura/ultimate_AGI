"""Тест запуска: ядро корректно останавливается и стартует заново в том же процессе
(фоновые потоки остановлены, база закрыта, память сохранилась).

Идея теста — из ветки товарища (Fara, коммит «Stabilize runtime»), адаптирована.
Запуск из корня проекта:  python tests/test_runtime_smoke.py
"""
import os
import sys
import tempfile
import threading
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_rt_"), "test_memory.db")

from echo_core.echo_core import EchoCore

BACKGROUND = {"EpisodicWriter", "EpisodicDecay", "HomeostasisMonitor", "ProactivePulse"}


def test_shutdown_and_restart_in_one_process():
    core = EchoCore()
    assert core.generate_response("Кошка это животное")
    core.shutdown()
    assert core.db.conn is None                                  # база закрыта
    alive = {t.name for t in threading.enumerate()} & BACKGROUND
    assert not alive, alive                                      # фоновые потоки остановлены
    core.shutdown()                                              # повторный вызов безопасен

    core2 = EchoCore()
    answer = core2.generate_response("Кошка животное?")
    assert "Да" in answer, answer                                # память пережила перезапуск
    core2.shutdown()


if __name__ == "__main__":
    test_shutdown_and_restart_in_one_process()
    print("✅ test_shutdown_and_restart_in_one_process")
    print("\n=== Ядро чисто останавливается и перезапускается ===")
