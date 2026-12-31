"""Урок «слова и их значения» на настоящей памяти Эхо — с экзаменом до и после.

  python tools\\train_words.py          (или двойной щелчок по tools\\train_words.bat)

1. Копия базы памяти в _backups\\before_train_words_<дата>.db (если хватает места на диске).
2. Экзамен ДО урока — что Эхо понимает сама, по тому, что уже знает.
3. Урок (tools/curriculum_words.py): определения, значения слов, противоположности, факты.
4. Экзамен ПОСЛЕ — вопросы, которых в уроке не было: понимает ли она слова.
Всё пишется в logs\\train_words.log. Окно Эхо во время урока должно быть закрыто.
"""
import os
import shutil
import sqlite3
import sys
import time
import logging
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

LOG = os.path.join(ROOT, "logs", "train_words.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)
out = open(LOG, "w", encoding="utf-8")


def log(line: str = ""):
    out.write(line + "\n")
    out.flush()


def backup(db_path: str) -> bool:
    size = os.path.getsize(db_path)
    free = shutil.disk_usage(ROOT).free
    if free < size * 2 + 500 * 1024 * 1024:
        log(f"НЕТ МЕСТА для копии базы: свободно {free // 2**20} МБ, нужно ~{size * 2 // 2**20} МБ. Урок не начат.")
        return False
    dst_dir = os.path.join(ROOT, "_backups")
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, f"before_train_words_{datetime.now():%Y-%m-%d_%H%M}.db")
    src = sqlite3.connect(db_path)
    tgt = sqlite3.connect(dst)
    with tgt:
        src.backup(tgt)
    src.close()
    tgt.close()
    log(f"Копия базы: {dst} ({os.path.getsize(dst) // 2**20} МБ)")
    return True


def exam(core, title: str, EXAM, check) -> int:
    log(f"\n===== {title} =====")
    ok = 0
    for q, must, must_not in EXAM:
        a = core.generate_response(q)
        good = check(a, must, must_not)
        ok += good
        log(f"{'✅' if good else '❌'} {q}\n     {a}")
    log(f"Итог: {ok} из {len(EXAM)}")
    return ok


def main():
    import memory.memory_db as memory_db
    db_path = memory_db.DATABASE_FILE
    log(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Урок «слова и значения». База: {db_path}")
    if not os.path.exists(db_path):
        log("База памяти не найдена — урок не начат.")
        return 1
    if not backup(db_path):
        return 1
    from echo_core.echo_core import EchoCore
    from tools.curriculum_words import EXAM, LESSON, check
    t0 = time.time()
    core = EchoCore()
    try:
        before = exam(core, "ЭКЗАМЕН ДО УРОКА", EXAM, check)
        log("\n===== УРОК =====")
        for line in LESSON:
            log(f"> {line}\n     {core.generate_response(line)}")
        after = exam(core, "ЭКЗАМЕН ПОСЛЕ УРОКА", EXAM, check)
        log(f"\nДо урока: {before}/{len(EXAM)}, после: {after}/{len(EXAM)}. Время: {int(time.time() - t0)} с.")
    finally:
        core.shutdown()
    log("TRAIN_DONE")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:
        import traceback
        log("ОШИБКА: " + repr(e))
        log(traceback.format_exc())
        code = 1
    out.close()
    sys.exit(code)
