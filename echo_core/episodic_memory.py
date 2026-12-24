# echo_core/episodic_memory.py
"""
Episodic Memory v1.0 — событийная память диалогов (Этап 1 ТЗ).

Запоминает каждый обмен как событие (user_text + echo_response), а не просто текст.
Поддержка:
- SQLite FTS5 полнотекстовый поиск (с fallback на LIKE).
- ACT-R decay: weight = recency × importance × utility × confidence × frequency.
  Пакетное обновление через LIMIT+OFFSET (порциями), не всей таблицы.
- Асинхронный буфер записи: накопление в RAM, сброс пакетом раз в 10 минут
  или при достижении порога. Thread-safe. Sync-fallback при переполнении.

Без LLM. Только CPU + диск.
"""

import math
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any

from utils.utils_logger import get_logger


class EpisodicMemory:
    # --- Параметры ACT-R decay ---
    HALF_LIFE_DAYS = 1.0          # период полураспа recency: за 1 день вес падает вдвое
    DECAY_BATCH_SIZE = 100        # сколько строк обновлять за один проход
    DECAY_INTERVAL_SEC = 3600     # перерасчёт весов — раз в час

    # --- Параметры буфера записи ---
    BUFFER_FLUSH_INTERVAL_SEC = 30    # было 10 мин: при закрытии окна раньше эпизоды терялись
    BUFFER_FLUSH_THRESHOLD = 50       # сброс при накоплении 50 эпизодов
    BUFFER_HARD_LIMIT = 500           # при превышении — принудительная sync-запись

    def __init__(self, db):
        self.db = db
        self.logger = get_logger("Episodic")

        # RAM-буфер ожидающих записи эпизодов
        self._buffer: deque = deque()
        self._lock = threading.Lock()
        self._ensure_episode_keys()

        # Управление фоновыми потоками
        self._stop_event = threading.Event()
        self._writer_thread: Optional[threading.Thread] = None
        self._decay_thread: Optional[threading.Thread] = None

    def _ensure_episode_keys(self) -> None:
        """Add a stable identifier without rewriting existing episode rows."""
        columns = {row[1] for row in self.db.fetchall("PRAGMA table_info(episodic_log)")}
        if "episode_key" not in columns:
            self.db.execute("ALTER TABLE episodic_log ADD COLUMN episode_key TEXT")
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_episodic_log_episode_key "
            "ON episodic_log(episode_key) WHERE episode_key IS NOT NULL"
        )
        # Канонический журнал жизни: полные исходные реплики не зависят от
        # весов ACT-R, консолидации и доступности поискового индекса.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS life_history (
                   episode_key TEXT PRIMARY KEY,
                   user_text TEXT NOT NULL,
                   echo_response TEXT NOT NULL,
                   importance REAL NOT NULL DEFAULT 0.5,
                   created TEXT,
                   content_hash TEXT NOT NULL,
                   preserved_at TEXT NOT NULL
               )"""
        )
        # Финальная формулировка ответа хранится отдельным append-only слоем:
        # исходная запись life_history остаётся неизменной.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS episode_finalizations (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   episode_key TEXT NOT NULL,
                   echo_response TEXT NOT NULL,
                   response_hash TEXT NOT NULL,
                   finalized_at TEXT NOT NULL
               )"""
        )
        # Версии ответа могут возвращаться к прежней формулировке (A → B → A).
        # Дедуплицируем только подряд идущие одинаковые финализации.
        self.db.execute("DROP INDEX IF EXISTS idx_episode_finalizations_hash")
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_episode_finalizations_hash "
            "ON episode_finalizations(episode_key, response_hash)"
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_episode_finalizations_latest "
            "ON episode_finalizations(episode_key, id DESC)"
        )
        self.db.execute(
            """CREATE TRIGGER IF NOT EXISTS trg_episode_finalizations_no_update
               BEFORE UPDATE ON episode_finalizations
               BEGIN SELECT RAISE(ABORT, 'episode_finalizations is append-only'); END"""
        )
        self.db.execute(
            """CREATE TRIGGER IF NOT EXISTS trg_episode_finalizations_no_delete
               BEFORE DELETE ON episode_finalizations
               BEGIN SELECT RAISE(ABORT, 'episode_finalizations is append-only'); END"""
        )
        # Старым эпизодам без стабильного ключа выдаём его один раз,
        # чтобы и они попали в непрерывную автобиографическую историю.
        unkeyed = self.db.fetchall(
            "SELECT id FROM episodic_log WHERE episode_key IS NULL ORDER BY id"
        )
        for (legacy_id,) in unkeyed:
            self.db.execute(
                "UPDATE episodic_log SET episode_key=? WHERE id=? AND episode_key IS NULL",
                (str(uuid.uuid4()), legacy_id),
            )
        # Восстанавливаем журнал из всех существующих эпизодов при миграции.
        legacy_rows = self.db.fetchall(
            "SELECT episode_key, user_text, echo_response, importance, created "
            "FROM episodic_log WHERE episode_key IS NOT NULL"
        )
        self._preserve_life_rows(legacy_rows)
        # Исторические записи неизменяемы. Новые интерпретации и оценки
        # должны храниться отдельно, а не редактировать первоисточник.
        self.db.execute(
            """CREATE TRIGGER IF NOT EXISTS trg_life_history_no_update
               BEFORE UPDATE ON life_history
               BEGIN SELECT RAISE(ABORT, 'life_history is append-only'); END"""
        )
        self.db.execute(
            """CREATE TRIGGER IF NOT EXISTS trg_life_history_no_delete
               BEFORE DELETE ON life_history
               BEGIN SELECT RAISE(ABORT, 'life_history is append-only'); END"""
        )

    @staticmethod
    def _life_hash(user_text: str, echo_response: str) -> str:
        import hashlib
        payload = (str(user_text or "") + "\\0" + str(echo_response or "")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _preserve_life_rows(self, rows) -> int:
        if not rows:
            return 0
        now_iso = datetime.now().isoformat()
        payload = [
            (
                str(key), str(user_text or ""), str(echo_response or ""),
                float(importance or 0.5), created,
                self._life_hash(user_text, echo_response), now_iso,
            )
            for key, user_text, echo_response, importance, created in rows
            if key
        ]
        if not payload:
            return 0
        self.db.executemany(
            """INSERT OR IGNORE INTO life_history
               (episode_key, user_text, echo_response, importance, created,
                content_hash, preserved_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            payload,
        )
        return len(payload)

    @staticmethod
    def _response_hash(echo_response: str) -> str:
        import hashlib
        return hashlib.sha256(str(echo_response or "").encode("utf-8")).hexdigest()

    def _latest_final_response(self, episode_key: str, fallback: str) -> str:
        row = self.db.fetchone(
            "SELECT echo_response FROM episode_finalizations "
            "WHERE episode_key=? ORDER BY id DESC LIMIT 1",
            (str(episode_key),),
        )
        return str(row[0]) if row else fallback

    def finalize_episode(self, episode_key: Optional[str], echo_response: str) -> bool:
        """Append the response actually delivered without rewriting the original episode."""
        if not episode_key:
            return False
        self.flush()
        response = str(echo_response or "")
        response_hash = self._response_hash(response)
        now_iso = datetime.now().isoformat()
        try:
            latest = self.db.fetchone(
                "SELECT response_hash FROM episode_finalizations "
                "WHERE episode_key=? ORDER BY id DESC LIMIT 1",
                (str(episode_key),),
            )
            if not latest or latest[0] != response_hash:
                self.db.execute(
                    "INSERT INTO episode_finalizations "
                    "(episode_key, echo_response, response_hash, finalized_at) "
                    "VALUES (?, ?, ?, ?)",
                    (str(episode_key), response, response_hash, now_iso),
                )
            # episodic_log is a rebuildable working index, not the immutable source.
            self.db.execute(
                "UPDATE episodic_log SET echo_response=? WHERE episode_key=?",
                (response, str(episode_key)),
            )
            return True
        except Exception as exc:
            self.logger.error(f"Не удалось закрепить итог ответа эпизода {episode_key}: {exc}")
            return False

    def get_life_history_index(self, limit: int = 500) -> List[Dict[str, Any]]:
        """Return a bounded working index; the complete source remains in life_history."""
        rows = self.db.fetchall(
            "SELECT episode_key, created, importance FROM life_history "
            "ORDER BY created DESC, episode_key DESC LIMIT ?",
            (max(1, int(limit)),)
        )
        return [
            {"episode_id": row[0], "created": row[1], "importance": row[2]}
            for row in rows
        ]

    def life_history_status(self) -> Dict[str, Any]:
        """Check immutable journal integrity without changing any stored record."""
        rows = self.db.fetchall(
            "SELECT episode_key, user_text, echo_response, content_hash "
            "FROM life_history ORDER BY episode_key"
        )
        damaged = []
        for key, user_text, echo_response, expected_hash in rows:
            actual_hash = self._life_hash(user_text, echo_response)
            if actual_hash != expected_hash:
                damaged.append(str(key))
        return {
            "records": len(rows),
            "verified": len(rows) - len(damaged),
            "damaged_count": len(damaged),
            "damaged_episode_keys": damaged[:20],
            "integrity_ok": not damaged,
            "policy": "append_only",
        }

    # ==================================================================
    # Публичный API
    # ==================================================================
    def has_episode_for_turn(self, turn_id: Optional[str]) -> bool:
        if not turn_id:
            return False
        episode_key = str(uuid.uuid5(
            uuid.NAMESPACE_URL, f"echo-dialogue-turn:{turn_id}"
        ))
        return self.db.fetchone(
            "SELECT 1 FROM life_history WHERE episode_key=? LIMIT 1",
            (episode_key,),
        ) is not None

    def record_episode(self, user_text: str, echo_response: str, importance: float = 0.5,
                       turn_id: Optional[str] = None) -> Optional[str]:
        """
        Добавляет эпизод в RAM-буфер. Реальная запись в SQLite — фоновым потоком.
        При переполнении буфера — немедленная sync-запись (защита от потери данных).
        """
        if not user_text and not echo_response:
            return None

        importance = max(0.0, min(importance, 1.0))
        # Один входящий ход — один эпизод. Ответ может измениться при
        # повторной обработке после сбоя, но идентичность самого события нет.
        episode_key = (
            str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"echo-dialogue-turn:{turn_id}",
            ))
            if turn_id else str(uuid.uuid4())
        )
        episode = (episode_key, user_text or "", echo_response or "", importance)

        # Повторная запись того же хода не должна создавать второй буферный
        # элемент или повторно запускать счётчик консолидации.
        if turn_id:
            existing = self.db.fetchone(
                "SELECT 1 FROM life_history WHERE episode_key=? LIMIT 1",
                (episode_key,),
            )
            if existing:
                return episode_key

        # Сначала синхронно фиксируем оригинал в append-only журнале.
        # RAM-буфер и фоновый writer остаются только рабочим поисковым индексом:
        # аварийное завершение до flush не должно терять последний разговор.
        try:
            self._preserve_life_rows([(
                episode_key, user_text or "", echo_response or "",
                importance, datetime.now().isoformat(),
            )])
        except Exception as e:
            self.logger.error(
                f"Не удалось синхронно сохранить эпизод {episode_key} в журнал жизни: {e}"
            )

        with self._lock:
            self._buffer.append(episode)
            overflow = len(self._buffer) > self.BUFFER_HARD_LIMIT

        if overflow:
            self.logger.warning("Буфер EpisodicMemory переполнен — принудительная sync-запись.")
            self.flush()

        return episode_key

    def get_episode_by_key(self, episode_key: str) -> Optional[Dict[str, Any]]:
        """Resolve a stable autobiographical reference to its stored episode."""
        if not episode_key or not str(episode_key).strip():
            return None
        self.flush()
        row = self.db.fetchone(
            "SELECT id, episode_key, user_text, echo_response, importance, weight, created "
            "FROM episodic_log WHERE episode_key = ? LIMIT 1",
            (str(episode_key),)
        )
        # Защищённый журнал является первоисточником. Рабочий индекс может
        # менять веса/метаданные, но не имеет права менять содержание эпизода.
        preserved = self.db.fetchone(
            "SELECT episode_key, user_text, echo_response, importance, created, content_hash "
            "FROM life_history WHERE episode_key = ? LIMIT 1",
            (str(episode_key),)
        )
        if preserved:
            expected_hash = preserved[5]
            if self._life_hash(preserved[1], preserved[2]) == expected_hash:
                return {
                    "id": row[0] if row else None,
                    "episode_key": preserved[0], "user_text": preserved[1],
                    "echo_response": self._latest_final_response(preserved[0], preserved[2]),
                    "importance": preserved[3],
                    "weight": row[5] if row else 1.0,
                    "created": preserved[4], "source": "life_history",
                    "integrity_ok": True,
                }
            if row and self._life_hash(row[2], row[3]) == expected_hash:
                self.logger.warning(
                    f"Повреждена запись журнала жизни {episode_key}; "
                    "использую совпадающую проверенную копию рабочего индекса."
                )
                return {
                    "id": row[0], "episode_key": row[1], "user_text": row[2],
                    "echo_response": row[3], "importance": row[4], "weight": row[5],
                    "created": row[6], "source": "verified_episodic_copy",
                    "integrity_ok": True,
                }
            self.logger.error(
                f"Не удалось проверить целостность автобиографического эпизода {episode_key}."
            )
            return {
                "id": row[0] if row else None, "episode_key": preserved[0],
                "user_text": None, "echo_response": None,
                "importance": preserved[3], "weight": row[5] if row else 0.0,
                "created": preserved[4], "source": "life_history_corrupted",
                "integrity_ok": False,
            }
        if not row:
            return None
        return {
            "id": row[0], "episode_key": row[1], "user_text": row[2],
            "echo_response": row[3], "importance": row[4], "weight": row[5],
            "created": row[6], "source": "episodic_index",
        }

    def get_recent_context(self, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Возвращает последние эпизоды (по last_accessed DESC).
        При чтении обновляет last_accessed и access_count (ACT-R recency/frequency).
        """
        self.flush()

        rows = self.db.fetchall(
            """SELECT e.id, h.episode_key, h.user_text, h.echo_response,
                      h.importance, COALESCE(e.weight, 1.0), h.content_hash
               FROM life_history h
               LEFT JOIN episodic_log e ON e.episode_key = h.episode_key
               ORDER BY COALESCE(e.last_accessed, h.created) DESC LIMIT ?""",
            (limit,)
        )

        result = []
        now_iso = datetime.now().isoformat()
        ids_to_touch = []
        for ep_id, episode_key, user_text, echo_response, importance, weight, expected_hash in rows:
            if self._life_hash(user_text, echo_response) != expected_hash:
                self.logger.error(
                    f"Пропущен повреждённый автобиографический эпизод {episode_key}."
                )
                continue
            result.append({
                "id": ep_id,
                "episode_key": episode_key,
                "user_text": user_text,
                "echo_response": self._latest_final_response(episode_key, echo_response),
                "importance": importance,
                "weight": weight,
                "source": "life_history",
            })
            if ep_id is not None:
                ids_to_touch.append(ep_id)

        if ids_to_touch:
            placeholders = ",".join("?" * len(ids_to_touch))
            self.db.execute(
                f"UPDATE episodic_log SET last_accessed = ?, access_count = access_count + 1 "
                f"WHERE id IN ({placeholders})",
                (now_iso, *ids_to_touch)
            )

        return result

    def search(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Полнотекстовый поиск по эпизодам. Использует FTS5 если доступен,
        иначе падает на LIKE-поиск.
        """
        if not query or not query.strip():
            return []
        self.flush()

        import re as _re
        tokens = [t for t in _re.findall(r"\w+", query.lower()) if len(t) >= 2]
        rows = None
        if self.db.fts5_available() and tokens:
            # Сырой текст ломает синтаксис MATCH («?», «-», кавычки) — экранируем
            fts_query = " OR ".join(f'"{t}"*' for t in tokens)
            try:
                rows = self.db.fetchall(
                    "SELECT e.id, e.episode_key, e.user_text, e.echo_response, e.importance, e.weight "
                    "FROM episodic_fts f JOIN episodic_log e ON e.id = f.rowid "
                    "WHERE episodic_fts MATCH ? ORDER BY bm25(episodic_fts) LIMIT ?",
                    (fts_query, limit)
                )
            except Exception as e:
                self.logger.warning(f"FTS-поиск не удался ({e}), использую LIKE.")
                rows = None
        if rows is None:
            like = f"%{query}%"
            rows = self.db.fetchall(
                "SELECT id, episode_key, user_text, echo_response, importance, weight "
                "FROM episodic_log "
                "WHERE user_text LIKE ? OR echo_response LIKE ? "
                "ORDER BY last_accessed DESC LIMIT ?",
                (like, like, limit)
            )

        # Поиск по каноническому журналу; FTS/LIKE-индекс ниже используется
        # только как дополнительный источник, если исходник ещё не найден.
        results = []
        found_keys = set()
        preserved_rows = self.db.fetchall(
            "SELECT episode_key, user_text, echo_response, importance, created, content_hash "
            "FROM life_history WHERE user_text LIKE ? OR echo_response LIKE ? "
            "ORDER BY created DESC LIMIT ?",
            (f"%{query}%", f"%{query}%", limit),
        )
        protected_keys = set()
        for key, user_text, echo_response, importance, created, expected_hash in preserved_rows:
            protected_keys.add(key)
            if self._life_hash(user_text, echo_response) != expected_hash:
                self.logger.error(
                    f"Поиск пропустил повреждённый автобиографический эпизод {key}."
                )
                continue
            final_response = self._latest_final_response(key, echo_response)
            results.append({
                "id": None, "episode_key": key, "user_text": user_text,
                "echo_response": final_response, "importance": importance,
                "weight": 1.0, "created": created, "source": "life_history",
            })
            found_keys.add(key)
        finalized_matches = self.db.fetchall(
            "SELECT f.episode_key, h.user_text, f.echo_response, h.importance, h.created "
            "FROM episode_finalizations f JOIN life_history h ON h.episode_key=f.episode_key "
            "WHERE f.echo_response LIKE ? "
            "AND f.id=(SELECT MAX(f2.id) FROM episode_finalizations f2 "
            "         WHERE f2.episode_key=f.episode_key) "
            "ORDER BY f.id DESC LIMIT ?",
            (f"%{query}%", limit),
        )
        for key, user_text, final_response, importance, created in finalized_matches:
            if key in found_keys:
                continue
            results.append({
                "id": None, "episode_key": key, "user_text": user_text,
                "echo_response": final_response, "importance": importance,
                "weight": 1.0, "created": created, "source": "episode_finalization",
            })
            found_keys.add(key)
        for row in rows:
            if row[1] in found_keys or row[1] in protected_keys:
                continue
            results.append({
                "id": row[0], "episode_key": row[1], "user_text": row[2],
                "echo_response": row[3], "importance": row[4],
                "weight": row[5], "source": "episodic_index",
            })
            found_keys.add(row[1])
        return results[:max(1, int(limit))]

    def get_all_episodes(self) -> List[Dict[str, Any]]:
        """
        Возвращает все незаконсолидированные эпизоды для фазы сна.
        Каждый эпизод содержит базовые поля и извлечённые concepts.
        """
        self.flush()
        rows = self.db.fetchall(
            "SELECT id, user_text, echo_response, importance "
            "FROM episodic_log WHERE consolidated_to_id IS NULL"
        )
        episodes = []
        for ep_id, user_text, echo_response, importance in rows:
            words = (user_text + " " + echo_response).split()
            concepts = [w.strip(".,!?():;\"'-") for w in words if len(w) > 3]
            episodes.append({
                "id": ep_id,
                "concepts": concepts,
                "action": user_text[:100],
                "target": echo_response[:100],
                "importance": importance,
            })
        return episodes

    def get_unconsolidated(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Эпизоды, ещё не сжатые консолидацией (Этап 6)."""
        rows = self.db.fetchall(
            "SELECT id, user_text, echo_response, importance "
            "FROM episodic_log WHERE consolidated_to_id IS NULL "
            "ORDER BY last_accessed DESC LIMIT ?",
            (limit,)
        )
        return [
            {"id": r[0], "user_text": r[1], "echo_response": r[2], "importance": r[3]}
            for r in rows
        ]

    def mark_consolidated(self, source_id: int, target_id: Optional[int]) -> None:
        """Помечает эпизод как сжатый в consolidated_to_id (Этап 6)."""
        self.db.execute(
            "UPDATE episodic_log SET consolidated_to_id = ? WHERE id = ?",
            (target_id, source_id)
        )

    # ==================================================================
    # Фоновые потоки
    # ==================================================================
    def start(self) -> None:
        """Запускает фоновые потоки: writer (сброс буфера) и decay (перерасчёт весов)."""
        if self._writer_thread and self._writer_thread.is_alive():
            return
        self._stop_event.clear()

        self._writer_thread = threading.Thread(
            target=self._writer_loop, name="EpisodicWriter", daemon=True
        )
        self._decay_thread = threading.Thread(
            target=self._decay_loop, name="EpisodicDecay", daemon=True
        )
        self._writer_thread.start()
        self._decay_thread.start()
        self.logger.info("EpisodicMemory запущена (writer + decay потоки).")

    def stop(self) -> None:
        """Дожидается writer/decay перед flush и закрытием общей SQLite."""
        self._stop_event.set()
        for t in (self._writer_thread, self._decay_thread):
            if t and t.is_alive() and t is not threading.current_thread():
                # Тайм-аут здесь опасен: EchoCore может закрыть SQLite, пока
                # поток ещё выполняет flush или пакетный перерасчёт весов.
                t.join()
        self._writer_thread = None
        self._decay_thread = None
        self.flush()
        self.logger.info("EpisodicMemory остановлена.")

    def flush(self) -> int:
        """
        Принудительно сбрасывает накопленный буфер в SQLite пакетом.
        Возвращает количество записанных эпизодов. Thread-safe.
        """
        with self._lock:
            if not self._buffer:
                return 0
            batch = list(self._buffer)
            self._buffer.clear()

        if not batch:
            return 0

        now_iso = datetime.now().isoformat()
        params_seq = [
            (episode_key, user_text, echo_response, importance, now_iso, importance, now_iso)
            for (episode_key, user_text, echo_response, importance) in batch
        ]
        try:
            self.db.executemany(
                "INSERT OR IGNORE INTO episodic_log "
                "(episode_key, user_text, echo_response, weight, last_accessed, importance, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                params_seq
            )
            self._preserve_life_rows([
                (episode_key, user_text, echo_response, importance, now_iso)
                for episode_key, user_text, echo_response, importance in batch
            ])
            self.logger.info(
                f"EpisodicMemory: записано {len(params_seq)} эпизодов "
                "и сохранены исходники в журнале жизни."
            )
            return len(params_seq)
        except Exception as e:
            with self._lock:
                for item in batch:
                    self._buffer.appendleft(item)
            self.logger.error(f"Ошибка пакетной записи эпизодов: {e}")
            return 0

    # ==================================================================
    # Внутренние циклы потоков
    # ==================================================================
    def _writer_loop(self) -> None:
        """Сброс буфера раз в BUFFER_FLUSH_INTERVAL_SEC или при достижении порога."""
        while not self._stop_event.is_set():
            for _ in range(self.BUFFER_FLUSH_INTERVAL_SEC):
                if self._stop_event.is_set():
                    break
                with self._lock:
                    size = len(self._buffer)
                if size >= self.BUFFER_FLUSH_THRESHOLD:
                    break
                time.sleep(1)
            self.flush()

    def _decay_loop(self) -> None:
        """Перерасчёт ACT-R весов раз в DECAY_INTERVAL_SEC, пакетно."""
        while not self._stop_event.is_set():
            for _ in range(self.DECAY_INTERVAL_SEC):
                if self._stop_event.is_set():
                    break
                time.sleep(1)
            try:
                self._apply_decay_batch()
            except Exception as e:
                self.logger.error(f"Ошибка ACT-R decay: {e}")

    # ==================================================================
    # ACT-R decay
    # ==================================================================
    def _apply_decay_batch(self) -> int:
        """
        Перерасчёт weight = recency × importance × utility × confidence × frequency
        для пачки строк (LIMIT+OFFSET). Возвращает число обновлённых строк.
        """
        now = datetime.now()
        updated_total = 0
        offset = 0

        while not self._stop_event.is_set():
            rows = self.db.fetchall(
                "SELECT id, last_accessed, importance, access_count "
                "FROM episodic_log ORDER BY id LIMIT ? OFFSET ?",
                (self.DECAY_BATCH_SIZE, offset)
            )
            if not rows:
                break

            updates = []
            for ep_id, last_accessed, importance, access_count in rows:
                weight = self._compute_weight(now, last_accessed, importance, access_count)
                updates.append((weight, ep_id))

            if updates:
                self.db.executemany(
                    "UPDATE episodic_log SET weight = ? WHERE id = ?",
                    updates
                )
                updated_total += len(updates)
            offset += self.DECAY_BATCH_SIZE

        if updated_total:
            self.logger.info(f"ACT-R decay: обновлено весов {updated_total}.")
        return updated_total

    def _compute_weight(
        self, now: datetime, last_accessed: Optional[str],
        importance: float, access_count: int
    ) -> float:
        """
        weight = recency × importance × utility × confidence × frequency
        Все множители в [0, 1], итог в [0, 1].
        """
        recency = self._recency_factor(now, last_accessed)
        imp = max(0.0, min(float(importance or 0.5), 1.0))
        freq = 1.0 - math.exp(-0.3 * max(0, int(access_count or 0)))
        utility = 1.0 - math.exp(-0.1 * max(0, int(access_count or 0)))
        confidence = imp
        return max(0.0, min(1.0, recency * imp * utility * confidence * freq))

    def _recency_factor(self, now: datetime, last_accessed: Optional[str]) -> float:
        """Экспоненциальный спад: за HALF_LIFE_DAYS вес падает вдвое."""
        if not last_accessed:
            return 0.1
        try:
            accessed = datetime.fromisoformat(str(last_accessed))
        except (ValueError, TypeError):
            return 0.1

        age_days = max(0.0, (now - accessed).total_seconds() / 86400.0)
        return 0.5 ** (age_days / self.HALF_LIFE_DAYS)


# ==================================================================
# ВСТРОЕННЫЕ ТЕСТЫ
# ==================================================================
if __name__ == "__main__":
    import sqlite3
    import tempfile

    class TestDB:
        def __init__(self):
            self.conn = sqlite3.connect(":memory:", check_same_thread=False)
            self.lock = threading.Lock()
            self.conn.execute("""CREATE TABLE episodic_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_text TEXT, echo_response TEXT, weight REAL DEFAULT 0.5,
                access_count INTEGER DEFAULT 0, last_accessed TEXT,
                importance REAL DEFAULT 0.5, consolidated_to_id INTEGER, created TEXT
            )""")
            self._fts5_available = False
            self.conn.commit()

        def execute(self, q, p=()):
            with self.lock:
                cur = self.conn.execute(q, p)
                self.conn.commit()
                return cur

        def executemany(self, q, p):
            with self.lock:
                cur = self.conn.executemany(q, p)
                self.conn.commit()
                return cur

        def fetchone(self, q, p=()):
            with self.lock:
                return self.conn.execute(q, p).fetchone()

        def fetchall(self, q, p=()):
            with self.lock:
                return self.conn.execute(q, p).fetchall()

        def fts5_available(self):
            return self._fts5_available

    db = TestDB()
    mem = EpisodicMemory(db)

    mem.record_episode("Привет", "Здравствуй.", importance=0.6)
    mem.record_episode("Расскажи о себе", "Я Эхо.", importance=0.9)
    written = mem.flush()
    assert written == 2, f"Ожидалось 2 эпизода, записано {written}"
    print(f"[OK] Тест 1 (запись+flush): {written} эпизода")

    ctx = mem.get_recent_context(limit=5)
    assert len(ctx) == 2
    cnt = db.fetchone("SELECT access_count FROM episodic_log WHERE user_text = 'Привет'")[0]
    assert cnt == 1
    print(f"[OK] Тест 2 (get_recent_context): access_count = {cnt}")

    mem._apply_decay_batch()
    w = db.fetchone("SELECT weight FROM episodic_log WHERE user_text = 'Привет'")[0]
    assert 0.0 <= w <= 1.0
    print(f"[OK] Тест 3 (ACT-R decay): weight = {w:.4f}")

    found = mem.search("себе")
    assert len(found) == 1
    print(f"[OK] Тест 4 (search LIKE): найдено {len(found)}")

    mem.mark_consolidated(1, 99)
    cons = db.fetchone("SELECT consolidated_to_id FROM episodic_log WHERE id = 1")[0]
    assert cons == 99
    print("[OK] Тест 5 (mark_consolidated)")

    all_eps = mem.get_all_episodes()
    print(f"[OK] Тест 6 (get_all_episodes): получено {len(all_eps)} эпизодов")

    print("\n[OK] Все тесты EpisodicMemory v1.0 пройдены.")