"""Фоновый теневой анализ обычных реплик.

Поток не отвечает собеседнику и не записывает кандидаты в подтверждённый граф.
Он независимо извлекает возможные пропозиции и складывает их в журнал
shadow_observations для последующей проверки/консолидации.
"""
import json
import queue
import threading
import time


class ShadowLearning:
    def __init__(self, db, extractor, logger, max_queue=256):
        self.db = db
        self.extractor = extractor
        self.logger = logger
        self._queue = queue.Queue(maxsize=max_queue)
        self._stopping = threading.Event()
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_observations (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   source_text TEXT NOT NULL,
                   candidates_json TEXT NOT NULL DEFAULT '[]',
                   status TEXT NOT NULL DEFAULT 'analyzed',
                   created_at REAL NOT NULL,
                   analyzed_at REAL NOT NULL
               )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_observations_status "
            "ON shadow_observations(status, created_at)"
        )
        self._thread = threading.Thread(
            target=self._run, name="EchoShadowLearning", daemon=True
        )
        self._thread.start()

    def submit(self, text):
        """Быстро передаёт реплику в очередь; не задерживает выдачу ответа."""
        value = str(text or "").strip()
        if not value or self._stopping.is_set():
            return False
        try:
            self._queue.put_nowait(value)
            return True
        except queue.Full:
            # Не блокируем разговор из-за накопившейся фоновой очереди.
            self.logger.warning("[Теневое обучение] очередь заполнена; реплика пропущена")
            return False

    def _run(self):
        # После stop() продолжаем разбирать очередь до маркера завершения.
        # Это не позволяет потерять уже принятые реплики при закрытии Эхо.
        while True:
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                if self._stopping.is_set():
                    break
                continue
            try:
                if item is None:
                    break
                candidates = self.extractor.extract_all(item)
                safe_candidates = []
                for candidate in candidates or []:
                    if not isinstance(candidate, dict):
                        continue
                    safe_candidates.append({
                        key: candidate.get(key)
                        for key in ("subject", "relation", "object", "type", "confidence")
                    })
                now = time.time()
                self.db.execute(
                    """INSERT INTO shadow_observations
                       (source_text, candidates_json, status, created_at, analyzed_at)
                       VALUES (?, ?, 'analyzed', ?, ?)""",
                    (item, json.dumps(safe_candidates, ensure_ascii=False), now, now),
                )
            except Exception as exc:
                self.logger.error(f"[Теневое обучение] ошибка анализа реплики: {exc}")
            finally:
                self._queue.task_done()

    def stop(self, timeout=None):
        """Дожидается обработки принятой очереди до закрытия общей базы данных."""
        if not self._stopping.is_set():
            self._stopping.set()
            # put() ожидает освобождения места, пока рабочий поток обрабатывает очередь.
            # Это безопасно при штатном завершении и не блокирует обычный диалог.
            self._queue.put(None)
        self._thread.join(
            timeout=None if timeout is None else max(0.0, float(timeout))
        )
        if self._thread.is_alive():
            self.logger.warning("[Теневое обучение] поток ещё работает; базу данных закрывать нельзя")
            return False
        return True
