"""Независимый фоновый контур размышления над завершёнными ходами диалога.

Основной поток передаёт сюда неизменяемый снимок хода и сразу продолжает общение.
Фоновые задачи сохраняются в SQLite, не отменяются новой репликой и не меняют
подтверждённые знания. Извлечённые сведения остаются кандидатами с происхождением.
"""
import json
import queue
import threading
import time
import uuid


class ShadowLearning:
    def __init__(self, db, extractor, logger, max_queue=256):
        self.db = db
        self.extractor = extractor
        self.logger = logger
        self._queue = queue.Queue(maxsize=max_queue)
        self._stopping = threading.Event()
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_thought_tasks (
                   id TEXT PRIMARY KEY,
                   payload_json TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'pending',
                   created_at REAL NOT NULL,
                   updated_at REAL NOT NULL,
                   error_text TEXT NOT NULL DEFAULT ''
               )"""
        )
        self.db.execute(
            """CREATE INDEX IF NOT EXISTS idx_shadow_thought_tasks_status
               ON shadow_thought_tasks(status, created_at)"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_observations (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   source_text TEXT NOT NULL,
                   candidates_json TEXT NOT NULL DEFAULT '[]',
                   context_json TEXT NOT NULL DEFAULT '{}',
                   status TEXT NOT NULL DEFAULT 'analyzed',
                   created_at REAL NOT NULL,
                   analyzed_at REAL NOT NULL,
                   source_kind TEXT NOT NULL DEFAULT 'dialogue_user',
                   source_role TEXT NOT NULL DEFAULT 'interlocutor',
                   modality TEXT NOT NULL DEFAULT 'unclassified',
                   confidence_basis TEXT NOT NULL DEFAULT 'extractor_heuristic',
                   error_text TEXT NOT NULL DEFAULT '',
                   turn_id TEXT NOT NULL DEFAULT ''
               )"""
        )
        columns = {
            row[1] for row in self.db.fetchall("PRAGMA table_info(shadow_observations)")
        }
        migrations = {
            "source_kind": "TEXT NOT NULL DEFAULT 'dialogue_user'",
            "source_role": "TEXT NOT NULL DEFAULT 'interlocutor'",
            "modality": "TEXT NOT NULL DEFAULT 'unclassified'",
            "confidence_basis": "TEXT NOT NULL DEFAULT 'extractor_heuristic'",
            "error_text": "TEXT NOT NULL DEFAULT ''",
            "turn_id": "TEXT NOT NULL DEFAULT ''",
            "context_json": "TEXT NOT NULL DEFAULT '{}'",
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
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_shadow_observations_turn "
            "ON shadow_observations(turn_id) WHERE turn_id <> ''"
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_reflections (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   task_id TEXT NOT NULL,
                   reflection_type TEXT NOT NULL,
                   current_candidate_json TEXT NOT NULL,
                   related_observation_id INTEGER,
                   related_candidate_json TEXT NOT NULL DEFAULT '{}',
                   note TEXT NOT NULL DEFAULT '',
                   created_at REAL NOT NULL,
                   FOREIGN KEY(task_id) REFERENCES shadow_thought_tasks(id)
               )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_reflections_task "
            "ON shadow_reflections(task_id, created_at)"
        )
        # Общие свойства разных субъектов хранятся как гипотезы,
        # отдельно от подтверждённого графа знаний.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_patterns (
                   pattern_key TEXT PRIMARY KEY,
                   relation TEXT NOT NULL,
                   object_value TEXT NOT NULL,
                   members_json TEXT NOT NULL,
                   evidence_json TEXT NOT NULL,
                   evidence_count INTEGER NOT NULL DEFAULT 0,
                   status TEXT NOT NULL DEFAULT 'hypothesis',
                   first_seen REAL NOT NULL,
                   last_seen REAL NOT NULL
               )"""
        )
        # Неразрешённые группы свидетельств, собранные во время сна.
        # Они сохраняют происхождение и не попадают в подтверждённые знания.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_sleep_focus (
                   focus_key TEXT PRIMARY KEY,
                   subject TEXT NOT NULL,
                   relation TEXT NOT NULL,
                   focus_type TEXT NOT NULL,
                   evidence_json TEXT NOT NULL,
                   evidence_count INTEGER NOT NULL DEFAULT 0,
                   status TEXT NOT NULL DEFAULT 'open',
                   first_seen REAL NOT NULL,
                   last_seen REAL NOT NULL
               )"""
        )
        focus_columns = {
            row[1] for row in self.db.fetchall("PRAGMA table_info(shadow_sleep_focus)")
        }
        focus_migrations = {
            "review_count": "INTEGER NOT NULL DEFAULT 0",
            "last_reviewed": "REAL",
            "resolution_basis": "TEXT NOT NULL DEFAULT ''",
            "resolved_at": "REAL",
            "user_responses_json": "TEXT NOT NULL DEFAULT '[]'",
            "pending_question_id": "TEXT NOT NULL DEFAULT ''",
            "pending_question_text": "TEXT NOT NULL DEFAULT ''",
            "last_asked": "REAL",
            "ask_count": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, definition in focus_migrations.items():
            if name not in focus_columns:
                self.db.execute(
                    f"ALTER TABLE shadow_sleep_focus ADD COLUMN {name} {definition}"
                )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS shadow_focus_hypothesis_reviews (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   focus_key TEXT NOT NULL,
                   version INTEGER NOT NULL,
                   hypotheses_json TEXT NOT NULL,
                   created_at REAL NOT NULL,
                   UNIQUE(focus_key, version)
               )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_focus_hypothesis_reviews "
            "ON shadow_focus_hypothesis_reviews(focus_key, version)"
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_sleep_focus_status "
            "ON shadow_sleep_focus(status, last_seen)"
        )
        self._thread = threading.Thread(
            target=self._run, name="EchoShadowThinking", daemon=True
        )
        self._thread.start()

    @staticmethod
    def _json_safe(value, depth=0):
        """Ограничивает снимок простыми данными и не переносит живые объекты Mind."""
        if depth > 5:
            return "[depth-limit]"
        if value is None or isinstance(value, (str, int, float, bool)):
            if isinstance(value, str):
                return value[:4000]
            return value
        if isinstance(value, dict):
            return {
                str(k)[:80]: ShadowLearning._json_safe(v, depth + 1)
                for k, v in list(value.items())[:40]
                if isinstance(k, (str, int, float, bool))
            }
        if isinstance(value, (list, tuple, set)):
            return [ShadowLearning._json_safe(v, depth + 1) for v in list(value)[:40]]
        return str(value)[:500]

    def submit_turn(self, snapshot):
        """Надёжно фиксирует задачу до возврата; тяжёлый анализ остаётся фоновым."""
        if self._stopping.is_set() or not isinstance(snapshot, dict):
            return False
        payload = self._json_safe(snapshot)
        user_text = str(payload.get("user_text") or "").strip()
        if not user_text:
            return False
        task_id = str(payload.get("turn_id") or uuid.uuid4().hex)
        payload["turn_id"] = task_id
        try:
            # Сначала долговечная запись в SQLite. Небольшая задержка допустима:
            # принятый ход не должен исчезнуть при заполненной RAM-очереди
            # или аварийном завершении процесса до запуска worker.
            self._persist_task(payload)
        except Exception as exc:
            self.logger.error(
                f"[Теневое мышление] не удалось сохранить задачу {task_id}: {exc}"
            )
            return False
        try:
            # Очередь здесь только будит worker. Если она заполнена, задача
            # уже сохранена со статусом pending и будет подобрана опросом БД.
            self._queue.put_nowait(task_id)
        except queue.Full:
            self.logger.warning(
                "[Теневое мышление] очередь сигналов заполнена; "
                f"задача {task_id} сохранена и ожидает обработки в SQLite"
            )
        return True

    def submit(self, text):
        """Совместимость со старой точкой вызова: создаёт упрощённую задачу."""
        value = str(text or "").strip()
        if not value:
            return False
        return self.submit_turn({
            "turn_id": uuid.uuid4().hex,
            "user_text": value,
            "echo_reply": "",
            "initial_thoughts": [],
            "action": {"source": "legacy_submit"},
            "created_at": time.time(),
        })

    def _persist_task(self, payload):
        task_id = str(payload.get("turn_id") or uuid.uuid4().hex)
        now = time.time()
        self.db.execute(
            """INSERT OR IGNORE INTO shadow_thought_tasks
               (id, payload_json, status, created_at, updated_at, error_text)
               VALUES (?, ?, 'pending', ?, ?, '')""",
            (task_id, json.dumps(payload, ensure_ascii=False), now, now),
        )
        return task_id

    def _next_pending(self):
        row = self.db.fetchone(
            "SELECT id FROM shadow_thought_tasks WHERE status='pending' "
            "ORDER BY created_at, id LIMIT 1"
        )
        return row[0] if row else None

    def _save_observation(self, payload, candidates, status, error_text=""):
        now = time.time()
        source_text = str(payload.get("user_text") or "")
        candidates_json = json.dumps(candidates, ensure_ascii=False)
        context_json = json.dumps({
            "echo_reply": payload.get("echo_reply", ""),
            "initial_thoughts": payload.get("initial_thoughts", []),
            "action": payload.get("action", {}),
        }, ensure_ascii=False)
        turn_id = str(payload.get("turn_id") or "")
        error_text = str(error_text)[:1000]

        # Один ход — одна запись. При повторном анализе обновляем её:
        # INSERT OR IGNORE оставлял бы навсегда пустой analysis_error.
        existing = self.db.fetchone(
            "SELECT id FROM shadow_observations WHERE turn_id=? AND turn_id<>'' LIMIT 1",
            (turn_id,),
        ) if turn_id else None
        if existing:
            self.db.execute(
                """UPDATE shadow_observations
                   SET source_text=?, candidates_json=?, context_json=?, status=?,
                       analyzed_at=?, source_kind='dialogue_turn',
                       source_role='interlocutor', modality='unclassified',
                       confidence_basis='extractor_heuristic', error_text=?
                   WHERE id=?""",
                (source_text, candidates_json, context_json, status, now,
                 error_text, existing[0]),
            )
            return int(existing[0])

        self.db.execute(
            """INSERT OR IGNORE INTO shadow_observations
               (source_text, candidates_json, context_json, status, created_at, analyzed_at,
                source_kind, source_role, modality, confidence_basis, error_text, turn_id)
               VALUES (?, ?, ?, ?, ?, ?, 'dialogue_turn', 'interlocutor',
                       'unclassified', 'extractor_heuristic', ?, ?)""",
            (
                source_text, candidates_json, context_json, status,
                float(payload.get("created_at") or now), now, error_text, turn_id,
            ),
        )
        return None

    @staticmethod
    def _candidate_key(candidate):
        return tuple(
            str(candidate.get(key) or "").strip().casefold()
            for key in ("subject", "relation", "object")
        )

    def _compare_with_history(self, task_id, candidates):
        """Сопоставляет новые кандидаты с прошлым опытом, не меняя базу знаний."""
        reflections = []
        for candidate in candidates:
            subject, relation, obj = self._candidate_key(candidate)
            if not subject or not relation or not obj:
                continue
            rows = self.db.fetchall(
                """SELECT id, candidates_json FROM shadow_observations
                   WHERE status='candidate' AND turn_id<>(
                       SELECT turn_id FROM shadow_thought_tasks WHERE id=?
                   )
                   ORDER BY analyzed_at DESC LIMIT 200""",
                (task_id,),
            )
            for observation_id, raw in rows:
                try:
                    previous_candidates = json.loads(raw or "[]")
                except (TypeError, ValueError):
                    continue
                for previous in previous_candidates:
                    if not isinstance(previous, dict):
                        continue
                    old_subject, old_relation, old_obj = self._candidate_key(previous)
                    if not old_obj:
                        continue
                    if old_subject == subject and old_relation == relation:
                        if old_obj == obj:
                            kind = "repeated_support"
                            note = (
                                "Та же связь встретилась в другом эпизоде. "
                                "Это повторное свидетельство, но не самостоятельное доказательство истины."
                            )
                        else:
                            kind = "contextual_variation"
                            note = (
                                "У того же субъекта и отношения найдено другое значение. "
                                "Это может зависеть от условий или контекста; противоречие не установлено."
                            )
                    elif old_relation == relation and old_obj == obj and old_subject != subject:
                        kind = "shared_pattern"
                        note = (
                            "Разные субъекты связаны с одним объектом тем же отношением. "
                            "Это наблюдаемая общность и возможная закономерность, "
                            "но пока не общий закон и не подтверждённое знание."
                        )
                    else:
                        continue
                    reflections.append({
                        "type": kind,
                        "candidate": candidate,
                        "related_observation_id": observation_id,
                        "related_candidate": previous,
                        "note": note,
                    })
        return reflections

    def _save_reflections(self, task_id, reflections):
        # Повторный запуск незавершённой задачи заменяет её результат,
        # а не размножает одинаковые размышления.
        self.db.execute("DELETE FROM shadow_reflections WHERE task_id=?", (task_id,))
        now = time.time()
        for item in reflections:
            self.db.execute(
                """INSERT INTO shadow_reflections
                   (task_id, reflection_type, current_candidate_json,
                    related_observation_id, related_candidate_json, note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    item["type"],
                    json.dumps(item["candidate"], ensure_ascii=False),
                    item["related_observation_id"],
                    json.dumps(item["related_candidate"], ensure_ascii=False),
                    item["note"],
                    now,
                ),
            )

    def _process_task(self, task_id):
        row = self.db.fetchone(
            "SELECT payload_json, status FROM shadow_thought_tasks WHERE id=?",
            (task_id,),
        )
        if not row or row[1] == "completed":
            return
        try:
            payload = json.loads(row[0] or "{}")
            self.db.execute(
                "UPDATE shadow_thought_tasks SET status='analyzing', updated_at=?, error_text='' WHERE id=?",
                (time.time(), task_id),
            )
            # Только реплика собеседника является источником фактических кандидатов.
            # Ответ и мысли Эхо — контекст эпизода, но не самостоятельное доказательство.
            extracted = self.extractor.extract_all(str(payload.get("user_text") or ""))
            candidates = []
            for candidate in extracted or []:
                if not isinstance(candidate, dict):
                    continue
                candidates.append({
                    key: candidate.get(key)
                    for key in ("subject", "relation", "object", "type", "confidence")
                })

            # Отдельный проход по прошлым эпизодам. Совпадения и расхождения
            # сохраняются как наблюдения для будущей проверки, а не как факты.
            reflections = self._compare_with_history(task_id, candidates)
            self._save_observation(
                payload, candidates,
                "candidate" if candidates else "observed"
            )
            self._save_reflections(task_id, reflections)
            self.db.execute(
                "UPDATE shadow_thought_tasks SET status='completed', updated_at=? WHERE id=?",
                (time.time(), task_id),
            )
        except Exception as exc:
            try:
                payload = json.loads(row[0] or "{}")
                turn_id = str(payload.get("turn_id") or "")
                existing_observation = self.db.fetchone(
                    "SELECT 1 FROM shadow_observations WHERE turn_id=? AND turn_id<>'' LIMIT 1",
                    (turn_id,),
                ) if turn_id else None
                # Не затираем уже извлечённые кандидаты, если ошибка произошла
                # на более позднем этапе (например, при записи размышлений).
                if not existing_observation:
                    self._save_observation(payload, [], "analysis_error", str(exc))
            except Exception:
                pass
            self.db.execute(
                "UPDATE shadow_thought_tasks SET status='analysis_error', updated_at=?, error_text=? WHERE id=?",
                (time.time(), str(exc)[:1000], task_id),
            )
            self.logger.error(f"[Теневое мышление] задача {task_id}: {exc}")

    def _run(self):
        # Очередь не является единственным хранилищем: после перезапуска
        # незавершённые задачи подбираются из SQLite и не теряются.
        self.db.execute(
            "UPDATE shadow_thought_tasks SET status='pending', updated_at=? WHERE status='analyzing'",
            (time.time(),),
        )
        while True:
            from_queue = True
            try:
                task_id = self._queue.get(timeout=0.25)
            except queue.Empty:
                from_queue = False
                task_id = self._next_pending()
                if task_id is None:
                    if self._stopping.is_set():
                        break
                    continue
            try:
                if task_id is None:
                    # Маркер остановки — только сигнал пробуждения. Сначала
                    # дочитываем все сохранённые задачи.
                    task_id = self._next_pending()
                    if task_id is None:
                        if self._stopping.is_set():
                            break
                        continue
                elif isinstance(task_id, dict):
                    task_id = self._persist_task(task_id)
                self._process_task(task_id)
            except Exception as exc:
                self.logger.error(f"[Теневое мышление] ошибка фонового цикла: {exc}")
            finally:
                if from_queue:
                    self._queue.task_done()

    def consolidate_sleep_evidence(self, observation_limit=1000, evidence_limit=12):
        """Собирает повторяющиеся и расходящиеся свидетельства в открытые вопросы.

        Сравнение группирует только одинаковые субъект и отношение. Разные
        значения не объявляются логическим противоречием: контекст остаётся
        доступен для последующего разбора. База подтверждённых знаний не меняется.
        """
        try:
            observation_limit = max(20, min(5000, int(observation_limit)))
        except (TypeError, ValueError):
            observation_limit = 1000
        try:
            evidence_limit = max(2, min(50, int(evidence_limit)))
        except (TypeError, ValueError):
            evidence_limit = 12

        rows = self.db.fetchall(
            """SELECT id, source_text, candidates_json, created_at,
                      source_kind, source_role, modality, confidence_basis
               FROM shadow_observations
               WHERE status IN ('candidate', 'observed')
               ORDER BY analyzed_at DESC, id DESC LIMIT ?""",
            (observation_limit,),
        )
        groups = {}
        for row in rows:
            observation_id, source_text, raw, created_at, source_kind, source_role, modality, confidence_basis = row
            try:
                candidates = json.loads(raw or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(candidates, list):
                continue
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                subject, relation, obj = self._candidate_key(candidate)
                if not subject or not relation or not obj:
                    continue
                key = (subject, relation)
                group = groups.setdefault(key, {
                    "subject": str(candidate.get("subject") or "").strip(),
                    "relation": str(candidate.get("relation") or "").strip(),
                    "targets": {},
                })
                target = group["targets"].setdefault(obj, [])
                if any(item["observation_id"] == observation_id for item in target):
                    continue
                target.append({
                    "observation_id": observation_id,
                    "object": str(candidate.get("object") or "").strip(),
                    "source_text": str(source_text or "")[:1200],
                    "created_at": created_at,
                    "source_kind": source_kind,
                    "source_role": source_role,
                    "modality": modality,
                    "confidence_basis": confidence_basis,
                    "confidence": candidate.get("confidence"),
                    "candidate_type": candidate.get("type"),
                })

        now = time.time()
        summary = {"groups": 0, "divergent": 0, "repeated": 0, "patterns": [], "focuses": []}
        for (subject_key, relation_key), group in groups.items():
            targets = group["targets"]
            observation_ids = {
                item["observation_id"]
                for evidence in targets.values()
                for item in evidence
            }
            if len(observation_ids) < 2:
                continue
            focus_type = "divergent_evidence" if len(targets) > 1 else "repeated_support"
            evidence = []
            for target_evidence in targets.values():
                evidence.extend(target_evidence)
            evidence.sort(
                key=lambda item: (float(item.get("created_at") or 0), item["observation_id"]),
                reverse=True,
            )
            evidence = evidence[:evidence_limit]
            focus_key = json.dumps(
                [subject_key, relation_key], ensure_ascii=False, separators=(",", ":")
            )
            evidence_json = json.dumps(evidence, ensure_ascii=False)
            self.db.execute(
                """INSERT INTO shadow_sleep_focus
                   (focus_key, subject, relation, focus_type, evidence_json,
                    evidence_count, status, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)
                   ON CONFLICT(focus_key) DO UPDATE SET
                       subject=excluded.subject,
                       relation=excluded.relation,
                       focus_type=excluded.focus_type,
                       evidence_json=excluded.evidence_json,
                       evidence_count=excluded.evidence_count,
                       status=CASE
                           WHEN shadow_sleep_focus.status='resolved'
                                AND shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN 'open'
                           ELSE shadow_sleep_focus.status
                       END,
                       resolution_basis=CASE
                           WHEN shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN ''
                           ELSE shadow_sleep_focus.resolution_basis
                       END,
                       resolved_at=CASE
                           WHEN shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN NULL
                           ELSE shadow_sleep_focus.resolved_at
                       END,
                       pending_question_id=CASE
                           WHEN shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN ''
                           ELSE shadow_sleep_focus.pending_question_id
                       END,
                       pending_question_text=CASE
                           WHEN shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN ''
                           ELSE shadow_sleep_focus.pending_question_text
                       END,
                       last_asked=CASE
                           WHEN shadow_sleep_focus.evidence_json<>excluded.evidence_json
                           THEN NULL
                           ELSE shadow_sleep_focus.last_asked
                       END,
                       last_seen=excluded.last_seen""",
                (
                    focus_key, group["subject"], group["relation"], focus_type,
                    evidence_json, len(observation_ids), now, now,
                ),
            )
            summary["groups"] += 1
            summary["divergent" if focus_type == "divergent_evidence" else "repeated"] += 1
            summary["focuses"].append({
                "subject": group["subject"],
                "relation": group["relation"],
                "type": focus_type,
                "evidence_count": len(observation_ids),
                "target_count": len(targets),
            })
        summary["patterns"] = self._consolidate_shared_patterns(
            observation_limit=observation_limit, evidence_limit=evidence_limit
        )
        return summary

    def _consolidate_shared_patterns(self, observation_limit=1000, evidence_limit=12):
        """Выявляет общие связи у разных субъектов; сохраняет только гипотезы."""
        rows = self.db.fetchall(
            """SELECT id, source_text, candidates_json, created_at
               FROM shadow_observations
               WHERE status='candidate'
               ORDER BY analyzed_at DESC, id DESC LIMIT ?""",
            (observation_limit,),
        )
        groups = {}
        for observation_id, source_text, raw, created_at in rows:
            try:
                candidates = json.loads(raw or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(candidates, list):
                continue
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                subject, relation, obj = self._candidate_key(candidate)
                if not subject or not relation or not obj:
                    continue
                group = groups.setdefault((relation, obj), {"members": {}, "evidence": []})
                group["members"].setdefault(subject, str(candidate.get("subject") or "").strip())
                group["evidence"].append({
                    "observation_id": observation_id,
                    "subject": str(candidate.get("subject") or "").strip(),
                    "source_text": str(source_text or "")[:1200],
                    "created_at": created_at,
                })

        now = time.time()
        patterns = []
        for (relation, obj), group in groups.items():
            members = list(group["members"].values())
            evidence = group["evidence"]
            episode_ids = {item["observation_id"] for item in evidence}
            if len(members) < 2 or len(episode_ids) < 2:
                continue
            evidence.sort(
                key=lambda item: (float(item.get("created_at") or 0), item["observation_id"]),
                reverse=True,
            )
            evidence = evidence[:evidence_limit]
            pattern_key = json.dumps([relation, obj], ensure_ascii=False, separators=(",", ":"))
            self.db.execute(
                """INSERT INTO shadow_patterns
                   (pattern_key, relation, object_value, members_json, evidence_json,
                    evidence_count, status, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, 'hypothesis', ?, ?)
                   ON CONFLICT(pattern_key) DO UPDATE SET
                       members_json=excluded.members_json,
                       evidence_json=excluded.evidence_json,
                       evidence_count=excluded.evidence_count,
                       last_seen=excluded.last_seen""",
                (
                    pattern_key, relation, obj,
                    json.dumps(members, ensure_ascii=False),
                    json.dumps(evidence, ensure_ascii=False),
                    len(episode_ids), now, now,
                ),
            )
            patterns.append({
                "relation": relation, "object": obj, "members": members,
                "evidence_count": len(episode_ids), "status": "hypothesis",
            })
        return patterns

    def recent_shared_patterns(self, limit=20):
        try:
            limit = max(1, min(200, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        rows = self.db.fetchall(
            """SELECT relation, object_value, members_json, evidence_json,
                      evidence_count, status, first_seen, last_seen
               FROM shadow_patterns ORDER BY last_seen DESC LIMIT ?""",
            (limit,),
        )
        result = []
        for relation, obj, members_raw, evidence_raw, count, status, first_seen, last_seen in rows:
            try:
                members = json.loads(members_raw or "[]")
            except (TypeError, ValueError):
                members = []
            try:
                evidence = json.loads(evidence_raw or "[]")
            except (TypeError, ValueError):
                evidence = []
            result.append({
                "relation": relation, "object": obj, "members": members,
                "evidence": evidence, "evidence_count": count,
                "status": status, "first_seen": first_seen, "last_seen": last_seen,
            })
        return result

    @staticmethod
    def _sleep_focus_priority(focus, now=None):
        """Приоритет открытого вопроса: расхождение, опоры, свежесть и история."""
        now = time.time() if now is None else float(now)
        try:
            count = max(0, int(focus.get("evidence_count", 0)))
        except (TypeError, ValueError):
            count = 0
        try:
            last_seen = float(focus.get("last_seen") or now)
        except (TypeError, ValueError):
            last_seen = now
        age_days = max(0.0, now - last_seen) / 86400.0
        freshness = 1.0 / (1.0 + age_days / 7.0)
        divergence = 0.45 if focus.get("type") == "divergent_evidence" else 0.15
        support = min(0.30, count * 0.06)
        try:
            reviews = max(0, int(focus.get("review_count", 0)))
        except (TypeError, ValueError):
            reviews = 0
        repetition_penalty = min(0.25, reviews * 0.04)
        return round(max(0.0, min(1.0,
            0.25 + divergence + support + 0.20 * freshness - repetition_penalty
        )), 3)

    def prioritized_sleep_focus(self, limit=20, status="open"):
        """Выбирает наиболее полезные нерешённые вопросы, не закрывая их."""
        focuses = self.recent_sleep_focus(limit=500, status=status)
        now = time.time()
        for focus in focuses:
            focus["priority"] = self._sleep_focus_priority(focus, now)
        focuses.sort(
            key=lambda item: (
                item.get("priority", 0.0),
                item.get("last_seen", 0.0),
                item.get("evidence_count", 0),
            ),
            reverse=True,
        )
        try:
            limit = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        return focuses[:limit]

    def record_sleep_focus_review(self, focus_key, assessment="needs_more_evidence"):
        """Фиксирует факт рассмотрения вопроса, но не объявляет его решённым."""
        allowed = {"investigating", "needs_more_evidence"}
        if assessment not in allowed:
            return False
        now = time.time()
        self.db.execute(
            """UPDATE shadow_sleep_focus
               SET status='open', review_count=review_count+1, last_reviewed=?
               WHERE focus_key=? AND status<>'resolved'""",
            (now, str(focus_key)),
        )
        return True

    def resolve_sleep_focus(
        self, focus_key, resolution_basis, supporting_observation_ids,
        resolved_target=None,
    ):
        """Закрывает вопрос только по явному разбору с проверяемыми опорами.

        Само количество повторений не считается доказательством. Для закрытия
        нужны текстовое основание и минимум два разных исходных эпизода,
        присутствующих в сохранённой группе свидетельств.
        """
        basis = str(resolution_basis or "").strip()
        if len(basis) < 20:
            return False
        if not isinstance(supporting_observation_ids, (list, tuple, set)):
            return False
        try:
            selected = {int(value) for value in supporting_observation_ids}
        except (TypeError, ValueError):
            return False
        if len(selected) < 2:
            return False
        row = self.db.fetchone(
            """SELECT evidence_json, focus_type, status
               FROM shadow_sleep_focus WHERE focus_key=?""",
            (str(focus_key),),
        )
        if not row or row[2] == "resolved":
            return False
        try:
            evidence = json.loads(row[0] or "[]")
        except (TypeError, ValueError):
            return False
        by_id = {}
        for item in evidence:
            if isinstance(item, dict):
                try:
                    observation_id = int(item.get("observation_id"))
                except (TypeError, ValueError):
                    continue
                by_id.setdefault(observation_id, []).append(item)
        if not selected.issubset(set(by_id)):
            return False
        if resolved_target is not None:
            target = str(resolved_target).strip().casefold()
            if not target:
                return False
            supporting = {
                observation_id for observation_id in selected
                if any(str(item.get("object") or "").strip().casefold() == target
                       for item in by_id[observation_id])
            }
            if len(supporting) < 2:
                return False
        elif row[1] == "divergent_evidence":
            # Для расхождения нельзя закрыть вопрос, не указав, какая версия
            # поддержана выбранными эпизодами и почему.
            return False
        self.db.execute(
            """UPDATE shadow_sleep_focus
               SET status='resolved', resolution_basis=?, resolved_at=?,
                   last_reviewed=?, review_count=review_count+1,
                   pending_question_id='', pending_question_text=''
               WHERE focus_key=? AND status<>'resolved'""",
            (basis[:2000], time.time(), time.time(), str(focus_key)),
        )
        return True

    def next_user_sleep_question(self, core, reminder_seconds=86400):
        """Выдаёт один открытый вопрос человеку и сохраняет точную формулировку.

        Незакрытый вопрос остаётся ожидающим ответа; повторно он задаётся
        только как напоминание после большого интервала.
        """
        now = time.time()
        pending = self.db.fetchone(
            """SELECT focus_key, pending_question_id, pending_question_text, last_asked
               FROM shadow_sleep_focus
               WHERE status='open' AND pending_question_id<>''
               ORDER BY last_asked ASC LIMIT 1"""
        )
        if pending:
            last_asked = float(pending[3] or 0.0)
            if now - last_asked < max(3600, float(reminder_seconds)):
                return ""
            self.db.execute(
                "UPDATE shadow_sleep_focus SET last_asked=? WHERE focus_key=?",
                (now, pending[0]),
            )
            return str(pending[2] or "")

        focuses = self.prioritized_sleep_focus(limit=100, status="open")
        for focus in focuses:
            if int(focus.get("evidence_count") or 0) < 2:
                continue
            row = self.db.fetchone(
                """SELECT last_asked, pending_question_id
                   FROM shadow_sleep_focus WHERE focus_key=?""",
                (str(focus.get("focus_key") or ""),),
            )
            if not row or row[1]:
                continue
            if row[0] is not None and now - float(row[0]) < 7200:
                continue
            evidence = focus.get("evidence") or []
            variants = list(dict.fromkeys(
                str(item.get("object") or "").strip()
                for item in evidence
                if isinstance(item, dict) and str(item.get("object") or "").strip()
            ))
            subject = str(focus.get("subject") or "").strip()
            relation = str(focus.get("relation") or "").strip()
            if not subject or not relation or not variants:
                continue
            try:
                first = core._fact_to_text({
                    "source": subject, "relation": relation, "target": variants[0]
                }).strip()
            except Exception:
                first = f"{subject} — {relation} — {variants[0]}"
            if focus.get("type") == "divergent_evidence" and len(variants) > 1:
                try:
                    second = core._fact_to_text({
                        "source": subject, "relation": relation, "target": variants[1]
                    }).strip()
                except Exception:
                    second = f"{subject} — {relation} — {variants[1]}"
                question = (
                    "Я пока не могу разрешить одно расхождение. "
                    f"Как ты различаешь случаи «{first}» и «{second}» — "
                    "это разные условия или одно наблюдение я связала неверно?"
                )
            else:
                question = (
                    "Я продолжаю разбираться с одной закономерностью. "
                    f"В нескольких эпизодах повторялась связь: «{first}». "
                    f"Как ты объяснишь эту связь применительно к «{subject}»?"
                )
            question_id = uuid.uuid4().hex
            self.db.execute(
                """UPDATE shadow_sleep_focus
                   SET pending_question_id=?, pending_question_text=?,
                       last_asked=?, ask_count=ask_count+1
                   WHERE focus_key=? AND status='open'
                     AND pending_question_id=''""",
                (question_id, question, now, focus["focus_key"]),
            )
            return question
        return ""

    def pending_sleep_question(self):
        """Возвращает точный вопрос, ожидающий ответа собеседника."""
        row = self.db.fetchone(
            """SELECT focus_key, pending_question_id, pending_question_text
               FROM shadow_sleep_focus
               WHERE status='open' AND pending_question_id<>''
               ORDER BY last_asked ASC LIMIT 1"""
        )
        if not row:
            return None
        return {
            "focus_key": str(row[0]),
            "action_id": str(row[1]),
            "text": str(row[2] or ""),
        }

    def record_sleep_focus_reply(
        self, focus_key, action_id, reply_text, discourse_relation
    ):
        """Привязывает содержательный ответ собеседника к заданному вопросу сна.

        Ответ хранится отдельно от исходных наблюдений: он важен для разбора,
        но не превращается автоматически в подтверждённый факт.
        """
        focus_key = str(focus_key or "")
        action_id = str(action_id or "")
        reply_text = str(reply_text or "").strip()
        if not focus_key or not action_id or not reply_text:
            return False
        row = self.db.fetchone(
            "SELECT user_responses_json FROM shadow_sleep_focus WHERE focus_key=?",
            (focus_key,),
        )
        if not row:
            return False
        try:
            responses = json.loads(row[0] or "[]")
        except (TypeError, ValueError):
            responses = []
        if not isinstance(responses, list):
            responses = []
        if any(isinstance(item, dict) and item.get("action_id") == action_id
               for item in responses):
            return True
        responses.append({
            "action_id": action_id,
            "text": reply_text[:2000],
            "discourse_relation": self._json_safe(discourse_relation or {}),
            "received_at": time.time(),
            "status": "pending_reflection",
        })
        self.db.execute(
            """UPDATE shadow_sleep_focus
               SET user_responses_json=?, pending_question_id='',
                   pending_question_text='', last_reviewed=?
               WHERE focus_key=?""",
            (json.dumps(responses[-30:], ensure_ascii=False), time.time(), focus_key),
        )
        return True

    def analyze_sleep_focus_reply(self, focus_key, action_id, analysis):
        """Прикрепляет структурный разбор к конкретному ответу человека."""
        row = self.db.fetchone(
            "SELECT user_responses_json FROM shadow_sleep_focus WHERE focus_key=?",
            (str(focus_key or ""),),
        )
        if not row:
            return False
        try:
            responses = json.loads(row[0] or "[]")
        except (TypeError, ValueError):
            return False
        if not isinstance(responses, list):
            return False
        found = False
        for item in reversed(responses):
            if isinstance(item, dict) and item.get("action_id") == str(action_id):
                item["analysis"] = self._json_safe(analysis or {})
                item["status"] = "analyzed_pending"
                item["analyzed_at"] = time.time()
                found = True
                break
        if not found:
            return False
        self.db.execute(
            "UPDATE shadow_sleep_focus SET user_responses_json=?, last_reviewed=? WHERE focus_key=?",
            (json.dumps(responses[-30:], ensure_ascii=False), time.time(), str(focus_key)),
        )
        return True

    def set_sleep_focus_followup(self, focus_key, question_text):
        """Сохраняет уточняющий вопрос, не закрывая исходную исследовательскую тему."""
        question = str(question_text or "").strip()
        if not question:
            return False
        question_id = uuid.uuid4().hex
        now = time.time()
        self.db.execute(
            """UPDATE shadow_sleep_focus
               SET pending_question_id=?, pending_question_text=?,
                   last_asked=?, ask_count=ask_count+1, status='open'
               WHERE focus_key=?""",
            (question_id, question[:2000], now, str(focus_key or "")),
        )
        return True

    def save_sleep_hypothesis_review(self, focus_key, review):
        """Сохраняет неизменяемую версию сравнения конкурирующих гипотез."""
        key = str(focus_key or "")
        if not key:
            return None
        row = self.db.fetchone(
            "SELECT COALESCE(MAX(version), 0) FROM shadow_focus_hypothesis_reviews "
            "WHERE focus_key=?",
            (key,),
        )
        version = int(row[0] or 0) + 1 if row else 1
        self.db.execute(
            """INSERT INTO shadow_focus_hypothesis_reviews
               (focus_key, version, hypotheses_json, created_at)
               VALUES (?, ?, ?, ?)""",
            (key, version, json.dumps(
                self._json_safe(review or {}), ensure_ascii=False
            ), time.time()),
        )
        return version

    def recent_sleep_hypothesis_reviews(self, focus_key, limit=10):
        try:
            limit = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            limit = 10
        rows = self.db.fetchall(
            """SELECT version, hypotheses_json, created_at
               FROM shadow_focus_hypothesis_reviews
               WHERE focus_key=? ORDER BY version DESC LIMIT ?""",
            (str(focus_key or ""), limit),
        )
        result = []
        for version, raw, created_at in reversed(rows):
            try:
                review = json.loads(raw or "{}")
            except (TypeError, ValueError):
                review = {}
            result.append({
                "version": version,
                "review": review,
                "created_at": created_at,
            })
        return result

    def recent_sleep_focus(self, limit=50, status="open"):
        """Возвращает сохранённые вопросы сна вместе с исходными свидетельствами."""
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        if status:
            rows = self.db.fetchall(
                """SELECT focus_key, subject, relation, focus_type, evidence_json,
                          evidence_count, status, first_seen, last_seen,
                          review_count, last_reviewed, resolution_basis, resolved_at,
                          user_responses_json
                   FROM shadow_sleep_focus WHERE status=?
                   ORDER BY last_seen DESC LIMIT ?""",
                (str(status), limit),
            )
        else:
            rows = self.db.fetchall(
                """SELECT focus_key, subject, relation, focus_type, evidence_json,
                          evidence_count, status, first_seen, last_seen,
                          review_count, last_reviewed, resolution_basis, resolved_at,
                          user_responses_json
                   FROM shadow_sleep_focus ORDER BY last_seen DESC LIMIT ?""",
                (limit,),
            )
        result = []
        for row in rows:
            try:
                evidence = json.loads(row[4] or "[]")
            except (TypeError, ValueError):
                evidence = []
            try:
                user_responses = json.loads(row[13] or "[]")
            except (TypeError, ValueError):
                user_responses = []
            result.append({
                "focus_key": row[0], "subject": row[1], "relation": row[2],
                "type": row[3], "evidence": evidence, "evidence_count": row[5],
                "status": row[6], "first_seen": row[7], "last_seen": row[8],
                "review_count": row[9], "last_reviewed": row[10],
                "resolution_basis": row[11], "resolved_at": row[12],
                "user_responses": user_responses if isinstance(user_responses, list) else [],
            })
        return result

    def recent_tasks(self, limit=50, status=None):
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        if status:
            rows = self.db.fetchall(
                """SELECT id, payload_json, status, created_at, updated_at, error_text
                   FROM shadow_thought_tasks WHERE status=? ORDER BY created_at DESC LIMIT ?""",
                (str(status), limit),
            )
        else:
            rows = self.db.fetchall(
                """SELECT id, payload_json, status, created_at, updated_at, error_text
                   FROM shadow_thought_tasks ORDER BY created_at DESC LIMIT ?""",
                (limit,),
            )
        result = []
        for row in rows:
            try:
                payload = json.loads(row[1] or "{}")
            except (TypeError, ValueError):
                payload = {}
            result.append({
                "id": row[0], "snapshot": payload, "status": row[2],
                "created_at": row[3], "updated_at": row[4], "error_text": row[5],
            })
        return result

    def recent_reflections(self, limit=100, task_id=None, reflection_type=None):
        """Возвращает найденные межэпизодные связи и возможные расхождения."""
        try:
            limit = max(1, min(1000, int(limit)))
        except (TypeError, ValueError):
            limit = 100
        query = """SELECT id, task_id, reflection_type, current_candidate_json,
                          related_observation_id, related_candidate_json, note, created_at
                   FROM shadow_reflections"""
        clauses, params = [], []
        if task_id:
            clauses.append("task_id=?")
            params.append(str(task_id))
        if reflection_type:
            clauses.append("reflection_type=?")
            params.append(str(reflection_type))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self.db.fetchall(query, tuple(params))
        result = []
        for row in rows:
            try:
                current = json.loads(row[3] or "{}")
            except (TypeError, ValueError):
                current = {}
            try:
                related = json.loads(row[5] or "{}")
            except (TypeError, ValueError):
                related = {}
            result.append({
                "id": row[0], "task_id": row[1], "type": row[2],
                "candidate": current, "related_observation_id": row[4],
                "related_candidate": related, "note": row[6], "created_at": row[7],
            })
        return result

    def recent_observations(self, limit=50, status=None):
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        query = """SELECT id, source_text, candidates_json, context_json, status, created_at,
                          analyzed_at, source_kind, source_role, modality,
                          confidence_basis, error_text, turn_id
                   FROM shadow_observations"""
        params = ()
        if status:
            query += " WHERE status=?"
            params = (str(status),)
        query += " ORDER BY id DESC LIMIT ?"
        params += (limit,)
        rows = self.db.fetchall(query, params)
        result = []
        for row in rows:
            try:
                candidates = json.loads(row[2] or "[]")
            except (TypeError, ValueError):
                candidates = []
            try:
                context = json.loads(row[3] or "{}")
            except (TypeError, ValueError):
                context = {}
            result.append({
                "id": row[0], "source_text": row[1], "candidates": candidates,
                "context": context if isinstance(context, dict) else {},
                "status": row[4], "created_at": row[5], "analyzed_at": row[6],
                "source_kind": row[7], "source_role": row[8], "modality": row[9],
                "confidence_basis": row[10], "error_text": row[11], "turn_id": row[12],
            })
        return result

    def stop(self, timeout=None):
        """Дожидается всех сохранённых задач перед закрытием общей базы данных."""
        if not self._stopping.is_set():
            self._stopping.set()
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
        self._thread.join(
            timeout=None if timeout is None else max(0.0, float(timeout))
        )
        if self._thread.is_alive():
            self.logger.warning(
                "[Теневое мышление] поток ещё работает; базу данных закрывать нельзя"
            )
            return False
        return True
