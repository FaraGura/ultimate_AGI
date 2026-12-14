"""Фоновый теневой анализ обычных реплик.

Поток не отвечает собеседнику и не записывает кандидаты в подтверждённый граф.
Он сохраняет исходную реплику, происхождение и извлечённые кандидаты отдельно.
Оценки KnowledgeExtractor остаются эвристическими, а модальность не угадывается.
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
                   analyzed_at REAL NOT NULL,
                   source_kind TEXT NOT NULL DEFAULT 'dialogue_user',
                   source_role TEXT NOT NULL DEFAULT 'interlocutor',
                   modality TEXT NOT NULL DEFAULT 'unclassified',
                   confidence_basis TEXT NOT NULL DEFAULT 'extractor_heuristic',
                   error_text TEXT NOT NULL DEFAULT ''
               )"""
        )
        # Безопасная миграция старой таблицы: существующие записи сохраняются.
        columns = {
            row[1] for row in self.db.fetchall("PRAGMA table_info(shadow_observations)")
        }
        migrations = {
            "source_kind": "TEXT NOT NULL DEFAULT 'dialogue_user'",
            "source_role": "TEXT NOT NULL DEFAULT 'interlocutor'",
            "modality": "TEXT NOT NULL DEFAULT 'unclassified'",
            "confidence_basis": "TEXT NOT NULL DEFAULT 'extractor_heuristic'",
            "error_text": "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in migrations.items():
            if name not in columns:
                self.db.execute(
                    f"ALTER TABLE shadow_observations ADD COLUMN {name} {definition}"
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
            self._queue.put_nowait((value, time.time()))
            return True
        except queue.Full:
            self.logger.warning("[Теневое обучение] очередь заполнена; реплика пропущена")
            return False

    def _save_observation(self, source_text, candidates, status, created_at,
                          error_text=""):
        now = time.time()
        self.db.execute(
            """INSERT INTO shadow_observations
               (source_text, candidates_json, status, created_at, analyzed_at,
                source_kind, source_role, modality, confidence_basis, error_text)
               VALUES (?, ?, ?, ?, ?, 'dialogue_user', 'interlocutor',
                       'unclassified', 'extractor_heuristic', ?)""",
            (source_text, json.dumps(candidates, ensure_ascii=False),
             status, created_at, now, error_text[:1000]),
        )

    def _run(self):
        # После stop() продолжаем разбирать очередь до маркера завершения.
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
                source_text, created_at = item
                try:
                    extracted = self.extractor.extract_all(source_text)
                    safe_candidates = []
                    for candidate in extracted or []:
                        if not isinstance(candidate, dict):
                            continue
                        safe_candidates.append({
                            key: candidate.get(key)
                            for key in ("subject", "relation", "object", "type", "confidence")
                        })
                    status = "candidate" if safe_candidates else "no_candidate"
                    self._save_observation(source_text, safe_candidates, status, created_at)
                except Exception as exc:
                    self._save_observation(
                        source_text, [], "analysis_error", created_at, str(exc)
                    )
                    self.logger.error(
                        f"[Теневое обучение] ошибка анализа реплики: {exc}"
                    )
            except Exception as exc:
                self.logger.error(f"[Теневое обучение] ошибка записи: {exc}")
            finally:
                self._queue.task_done()

    def recent_observations(self, limit=50, status=None):
        """Возвращает журнал теневых наблюдений; не меняет подтверждённую память."""
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        if status:
            rows = self.db.fetchall(
                """SELECT id, source_text, candidates_json, status, created_at,
                          analyzed_at, source_kind, source_role, modality,
                          confidence_basis, error_text
                   FROM shadow_observations
                   WHERE status = ? ORDER BY id DESC LIMIT ?""",
                (str(status), limit),
            )
        else:
            rows = self.db.fetchall(
                """SELECT id, source_text, candidates_json, status, created_at,
                          analyzed_at, source_kind, source_role, modality,
                          confidence_basis, error_text
                   FROM shadow_observations ORDER BY id DESC LIMIT ?""",
                (limit,),
            )
        result = []
        for row in rows:
            try:
                candidates = json.loads(row[2] or "[]")
            except (TypeError, ValueError):
                candidates = []
            result.append({
                "id": row[0],
                "source_text": row[1],
                "candidates": candidates,
                "status": row[3],
                "created_at": row[4],
                "analyzed_at": row[5],
                "source_kind": row[6],
                "source_role": row[7],
                "modality": row[8],
                "confidence_basis": row[9],
                "error_text": row[10],
            })
        return result

    def stop(self, timeout=None):
        """Дожидается обработки принятой очереди до закрытия общей базы данных."""
        if not self._stopping.is_set():
            self._stopping.set()
            self._queue.put(None)
        self._thread.join(
            timeout=None if timeout is None else max(0.0, float(timeout))
        )
        if self._thread.is_alive():
            self.logger.warning(
                "[Теневое обучение] поток ещё работает; базу данных закрывать нельзя"
            )
            return False
        return True
