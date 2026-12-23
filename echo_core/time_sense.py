"""Persistent temporal foundation for Echo.

Separates calendar time, process-local monotonic duration, event time and
recording time. This is infrastructure for temporal reasoning, not a claim
that Echo subjectively experiences time.
"""
from datetime import datetime, timezone, timedelta
import time


def _utc_now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def _parse_utc(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


class TimeSense:
    """A small persistent clock and ordered event timeline."""

    def __init__(self, db):
        self.db = db
        self._monotonic_origin = time.monotonic()
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS temporal_state (
                   id INTEGER PRIMARY KEY CHECK (id = 1),
                   last_seen_utc TEXT,
                   last_sequence INTEGER NOT NULL DEFAULT 0
               )"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS temporal_events (
                   sequence INTEGER PRIMARY KEY,
                   description TEXT NOT NULL,
                   occurred_at_utc TEXT NOT NULL,
                   recorded_at_utc TEXT NOT NULL,
                   source TEXT NOT NULL,
                   event_id TEXT
               )"""
        )
        try:
            self.db.execute("ALTER TABLE temporal_events ADD COLUMN event_id TEXT")
        except Exception:
            pass
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_temporal_event_id "
            "ON temporal_events(event_id) WHERE event_id IS NOT NULL AND event_id<>''"
        )
        # Структурированные наблюдения отделены от свободных событий:
        # один факт можно искать по объекту/свойству и сопоставлять во времени.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS temporal_observations (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   subject TEXT NOT NULL,
                   predicate TEXT NOT NULL,
                   value TEXT NOT NULL DEFAULT '',
                   polarity INTEGER NOT NULL DEFAULT 1,
                   occurred_at_utc TEXT NOT NULL,
                   occurred_until_utc TEXT,
                   time_precision TEXT NOT NULL DEFAULT 'moment',
                   recorded_at_utc TEXT NOT NULL,
                   source TEXT NOT NULL,
                   confidence REAL NOT NULL DEFAULT 0.5,
                   status TEXT NOT NULL DEFAULT 'reported',
                   source_text TEXT NOT NULL DEFAULT '',
                   event_id TEXT
               )"""
        )
        try:
            self.db.execute("ALTER TABLE temporal_observations ADD COLUMN event_id TEXT")
        except Exception:
            pass
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_temporal_observation_event "
            "ON temporal_observations(event_id) WHERE event_id IS NOT NULL AND event_id<>''"
        )
        # Each occurrence is a distinct happening, even when its event type
        # and participants match an earlier occurrence. Never deduplicate by text.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS temporal_occurrences (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   subject TEXT NOT NULL,
                   action TEXT NOT NULL,
                   object TEXT NOT NULL DEFAULT '',
                   occurred_at_utc TEXT,
                   occurred_until_utc TEXT,
                   time_precision TEXT NOT NULL DEFAULT 'moment',
                   recorded_at_utc TEXT NOT NULL,
                   source TEXT NOT NULL,
                   confidence REAL NOT NULL DEFAULT 0.5,
                   status TEXT NOT NULL DEFAULT 'reported',
                   source_text TEXT NOT NULL DEFAULT ''
               )"""
        )
        try:
            self.db.execute("ALTER TABLE temporal_occurrences ADD COLUMN event_id TEXT")
        except Exception:
            pass
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_temporal_occurrence_event "
            "ON temporal_occurrences(event_id) WHERE event_id IS NOT NULL"
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_temporal_occurrence_lookup "
            "ON temporal_occurrences(subject, action, occurred_at_utc)"
        )
        # Напоминания — отдельные запланированные события, переживающие перезапуск.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS temporal_reminders (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   description TEXT NOT NULL,
                   due_at_utc TEXT NOT NULL,
                   created_at_utc TEXT NOT NULL,
                   source TEXT NOT NULL DEFAULT 'dialogue',
                   status TEXT NOT NULL DEFAULT 'pending',
                   delivered_at_utc TEXT
               )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_temporal_reminders_due "
            "ON temporal_reminders(status, due_at_utc)"
        )
        # Additive migration: older point observations remain valid moments.
        for column, declaration in (
            ("occurred_until_utc", "TEXT"),
            ("time_precision", "TEXT NOT NULL DEFAULT 'moment'"),
        ):
            try:
                self.db.execute(f"ALTER TABLE temporal_observations ADD COLUMN {column} {declaration}")
            except Exception:
                pass
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_temporal_observation_lookup "
            "ON temporal_observations(subject, predicate, occurred_at_utc)"
        )
        row = self.db.fetchone(
            "SELECT last_seen_utc, last_sequence FROM temporal_state WHERE id=1"
        )
        now = _utc_now()
        previous = _parse_utc(row[0]) if row else None
        gap_seconds = (now - previous).total_seconds() if previous else None
        self.startup_continuity = {
            "previous_seen_at": _iso(previous) if previous else None,
            "resumed_at": _iso(now),
            "elapsed_seconds": max(0.0, gap_seconds) if gap_seconds is not None else None,
            "clock_moved_backwards": gap_seconds is not None and gap_seconds < -2.0,
            "is_first_start": previous is None,
        }
        self.db.execute(
            """INSERT INTO temporal_state (id, last_seen_utc, last_sequence)
               VALUES (1, ?, ?)
               ON CONFLICT(id) DO UPDATE SET last_seen_utc=excluded.last_seen_utc""",
            (_iso(now), int(row[1]) if row else 0),
        )

    def now(self):
        """Current wall-clock time in UTC, plus the local timezone-aware value."""
        current = _utc_now()
        return {
            "utc": _iso(current),
            "local": current.astimezone().isoformat(timespec="milliseconds"),
            "unix_seconds": current.timestamp(),
            "session_elapsed_seconds": max(0.0, time.monotonic() - self._monotonic_origin),
        }

    def elapsed_since(self, timestamp):
        """Return elapsed seconds from an ISO timestamp; None for invalid input."""
        past = _parse_utc(timestamp)
        if past is None:
            return None
        return (_utc_now() - past).total_seconds()

    def record_event(self, description, occurred_at=None, source="observation", event_id=None):
        """Append a dated event; a supplied ID makes retries idempotent."""
        description = str(description or "").strip()
        if not description:
            return None
        event_id = str(event_id).strip() if event_id is not None else None
        event_id = event_id or None
        occurred = _parse_utc(occurred_at) if occurred_at else _utc_now()
        if occurred is None:
            return None
        if event_id:
            existing = self.db.fetchone(
                "SELECT sequence, description, occurred_at_utc, recorded_at_utc, source "
                "FROM temporal_events WHERE event_id=?", (event_id,)
            )
            if existing:
                return {"sequence": existing[0], "description": existing[1],
                        "occurred_at": existing[2], "recorded_at": existing[3],
                        "source": existing[4]}
        recorded = _utc_now()
        row = self.db.fetchone(
            "SELECT last_sequence FROM temporal_state WHERE id=1"
        )
        stored = self.db.fetchone("SELECT COALESCE(MAX(sequence), 0) FROM temporal_events")
        sequence = max(int(row[0]) if row else 0, int(stored[0]) if stored else 0) + 1
        cursor = self.db.execute(
            """INSERT OR IGNORE INTO temporal_events
               (sequence, description, occurred_at_utc, recorded_at_utc, source, event_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sequence, description, _iso(occurred), _iso(recorded),
             str(source or "unspecified"), event_id),
        )
        if event_id:
            existing = self.db.fetchone(
                "SELECT sequence, description, occurred_at_utc, recorded_at_utc, source "
                "FROM temporal_events WHERE event_id=?", (event_id,)
            )
            if existing:
                if cursor.rowcount == 1:
                    # last_seen_utc — граница сессии, а не время события.
                    self.db.execute(
                        "UPDATE temporal_state SET last_sequence=? WHERE id=1",
                        (max(sequence, int(existing[0])),),
                    )
                return {"sequence": existing[0], "description": existing[1],
                        "occurred_at": existing[2], "recorded_at": existing[3],
                        "source": existing[4]}
        # last_seen_utc — отметка контрольной точки сессии, а не
        # время последнего события. Иначе любое событие внутри работы
        # подменяет границу между запусками и искажает оценку перерыва.
        if cursor.rowcount == 1:
            self.db.execute(
                "UPDATE temporal_state SET last_sequence=? WHERE id=1",
                (sequence,),
            )
        return {
            "sequence": sequence,
            "description": description,
            "occurred_at": _iso(occurred),
            "recorded_at": _iso(recorded),
            "source": str(source or "unspecified"),
        }

    def record_observation(self, subject, predicate, value="", occurred_at=None,
                           occurred_until=None, time_precision="moment",
                           source="user_statement", confidence=0.5,
                           status="reported", source_text="", polarity=True,
                           event_id=None):
        """Store a typed, time-bound claim without treating every claim as verified.

        status is one of observed/reported/hypothesis/confirmed. Source records
        where it came from; confidence and status preserve epistemic uncertainty.
        """
        subject = str(subject or "").strip().lower()
        predicate = str(predicate or "").strip().upper()
        value = str(value or "").strip().lower()
        if not subject or not predicate:
            return None
        allowed = {"observed", "reported", "hypothesis", "confirmed"}
        status = str(status or "reported").lower()
        if status not in allowed:
            status = "reported"
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.5
        occurred = _parse_utc(occurred_at) if occurred_at else _utc_now()
        occurred_end = _parse_utc(occurred_until) if occurred_until else None
        if occurred is None or (occurred_end is not None and occurred_end <= occurred):
            return None
        precision = str(time_precision or "moment").lower()
        if precision not in {"moment", "duration", "day", "approximate"}:
            precision = "moment"
        event_id = str(event_id).strip() if event_id is not None else None
        event_id = event_id or None
        recorded = _utc_now()
        cur = self.db.execute(
            """INSERT OR IGNORE INTO temporal_observations
               (subject, predicate, value, polarity, occurred_at_utc, occurred_until_utc,
                time_precision, recorded_at_utc, source, confidence, status, source_text, event_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (subject, predicate, value, 1 if polarity else 0, _iso(occurred),
             _iso(occurred_end) if occurred_end else None, precision, _iso(recorded),
             str(source or "unspecified"), confidence, status, str(source_text or ""), event_id),
        )
        row = None
        if event_id and cur.rowcount == 0:
            row = self.db.fetchone(
                "SELECT id, subject, predicate, value, polarity, occurred_at_utc, "
                "occurred_until_utc, time_precision, recorded_at_utc, source, confidence, status "
                "FROM temporal_observations WHERE event_id=?", (event_id,)
            )
        if row:
            return {
                "id": int(row[0]), "subject": row[1], "predicate": row[2], "value": row[3],
                "polarity": bool(row[4]), "occurred_at": row[5], "occurred_until": row[6],
                "time_precision": row[7], "recorded_at": row[8], "source": row[9],
                "confidence": row[10], "status": row[11],
            }
        return {
            "id": int(cur.lastrowid), "subject": subject, "predicate": predicate,
            "value": value, "polarity": bool(polarity), "occurred_at": _iso(occurred),
            "occurred_until": _iso(occurred_end) if occurred_end else None,
            "time_precision": precision, "recorded_at": _iso(recorded),
            "source": str(source or "unspecified"), "confidence": confidence, "status": status,
        }

    def record_occurrence(self, subject, action, object="", occurred_at=None,
                          occurred_until=None, time_precision="moment",
                          source="user_statement", confidence=0.5,
                          status="reported", source_text="", event_id=None):
        """Append one event instance. Identical repetitions remain separate rows."""
        subject = str(subject or "").strip().lower()
        action = str(action or "").strip().lower()
        object = str(object or "").strip().lower()
        if not subject or not action:
            return None
        occurred = _parse_utc(occurred_at) if occurred_at else None
        occurred_end = _parse_utc(occurred_until) if occurred_until else None
        if occurred_end is not None and occurred is not None and occurred_end <= occurred:
            return None
        precision = str(time_precision or "moment").lower()
        if precision not in {"moment", "duration", "day", "approximate", "unknown"}:
            precision = "unknown"
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.5
        allowed = {"observed", "reported", "hypothesis", "confirmed"}
        status = str(status or "reported").lower()
        if status not in allowed:
            status = "reported"
        recorded = _utc_now()
        cur = self.db.execute(
            """INSERT OR IGNORE INTO temporal_occurrences
               (subject, action, object, occurred_at_utc, occurred_until_utc,
                time_precision, recorded_at_utc, source, confidence, status, source_text, event_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (subject, action, object, _iso(occurred) if occurred else None,
             _iso(occurred_end) if occurred_end else None, precision, _iso(recorded),
             str(source or "unspecified"), confidence, status, str(source_text or ""),
             str(event_id) if event_id is not None else None),
        )
        occurrence_id = cur.lastrowid
        if not occurrence_id and event_id is not None:
            row = self.db.fetchone(
                "SELECT id FROM temporal_occurrences WHERE event_id=?", (str(event_id),)
            )
            occurrence_id = row[0] if row else None
        return {"id": int(occurrence_id) if occurrence_id else None,
                "subject": subject, "action": action, "object": object,
                "occurred_at": _iso(occurred) if occurred else None,
                "occurred_until": _iso(occurred_end) if occurred_end else None,
                "time_precision": precision, "recorded_at": _iso(recorded),
                "source": str(source or "unspecified"), "confidence": confidence,
                "status": status}

    def recent_occurrences(self, subject=None, action=None, limit=50):
        clauses, args = [], []
        if subject:
            clauses.append("subject = ?")
            args.append(str(subject).strip().lower())
        if action:
            clauses.append("action = ?")
            args.append(str(action).strip().lower())
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        sql = ("SELECT id, subject, action, object, occurred_at_utc, occurred_until_utc, "
               "time_precision, recorded_at_utc, source, confidence, status, source_text "
               "FROM temporal_occurrences")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY COALESCE(occurred_at_utc, recorded_at_utc) DESC, id DESC LIMIT ?"
        args.append(limit)
        rows = self.db.fetchall(sql, tuple(args))
        keys = ("id", "subject", "action", "object", "occurred_at", "occurred_until",
                "time_precision", "recorded_at", "source", "confidence", "status", "source_text")
        return [dict(zip(keys, row)) for row in rows]

    def find_observations(self, subject=None, predicate=None, since=None, until=None,
                          statuses=("observed", "reported", "confirmed"), limit=50):
        """Retrieve only stored claims matching the requested entity/time window."""
        clauses, args = [], []
        if subject:
            clauses.append("subject = ?")
            args.append(str(subject).strip().lower())
        if predicate:
            clauses.append("predicate = ?")
            args.append(str(predicate).strip().upper())
        if since:
            parsed = _parse_utc(since)
            if parsed:
                clauses.append("COALESCE(occurred_until_utc, occurred_at_utc) >= ?")
                args.append(_iso(parsed))
        if until:
            parsed = _parse_utc(until)
            if parsed:
                clauses.append("occurred_at_utc <= ?")
                args.append(_iso(parsed))
        statuses = tuple(str(x).lower() for x in (statuses or ()))
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append("status IN (" + placeholders + ")")
            args.extend(statuses)
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        sql = ("SELECT id, subject, predicate, value, polarity, occurred_at_utc, "
               "occurred_until_utc, time_precision, recorded_at_utc, source, confidence, "
               "status, source_text FROM temporal_observations")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY occurred_at_utc DESC, id DESC LIMIT ?"
        args.append(limit)
        rows = self.db.fetchall(sql, tuple(args))
        keys = ("id", "subject", "predicate", "value", "polarity", "occurred_at",
                "occurred_until", "time_precision", "recorded_at", "source",
                "confidence", "status", "source_text")
        return [dict(zip(keys, row)) for row in rows]

    def schedule_reminder(self, description, delay_seconds=None, remind_at=None,
                          source="dialogue"):
        """Планирует долговременное напоминание по задержке или абсолютному времени."""
        description = str(description or "").strip()
        if not description:
            return None
        if remind_at:
            due = _parse_utc(remind_at)
        elif delay_seconds is not None:
            try:
                delay = float(delay_seconds)
            except (TypeError, ValueError):
                return None
            if delay <= 0 or delay > 365 * 86400:
                return None
            due = _utc_now() + timedelta(seconds=delay)
        else:
            return None
        if due is None:
            return None
        created = _utc_now()
        cursor = self.db.execute(
            """INSERT INTO temporal_reminders
               (description, due_at_utc, created_at_utc, source, status)
               VALUES (?, ?, ?, ?, 'pending')""",
            (description[:1000], _iso(due), _iso(created), str(source or "unspecified")),
        )
        return {
            "id": int(cursor.lastrowid),
            "description": description[:1000],
            "due_at": _iso(due),
            "status": "pending",
        }

    def take_due_reminder(self):
        """Возвращает и отмечает одно наступившее напоминание для выдачи в диалог."""
        now = _iso(_utc_now())
        row = self.db.fetchone(
            """SELECT id, description, due_at_utc
               FROM temporal_reminders
               WHERE status = 'pending' AND due_at_utc <= ?
               ORDER BY due_at_utc ASC, id ASC LIMIT 1""",
            (now,),
        )
        if not row:
            return None
        delivered = _iso(_utc_now())
        cursor = self.db.execute(
            """UPDATE temporal_reminders
               SET status = 'delivered', delivered_at_utc = ?
               WHERE id = ? AND status = 'pending'""",
            (delivered, int(row[0])),
        )
        if cursor.rowcount != 1:
            return None
        return {
            "id": int(row[0]),
            "description": str(row[1]),
            "due_at": str(row[2]),
            "delivered_at": delivered,
            "status": "delivered",
        }

    def pending_reminders(self, limit=50):
        """Возвращает ближайшие ещё не выданные напоминания."""
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        rows = self.db.fetchall(
            """SELECT id, description, due_at_utc, created_at_utc, source
               FROM temporal_reminders
               WHERE status = 'pending'
               ORDER BY due_at_utc ASC, id ASC LIMIT ?""",
            (limit,),
        )
        return [
            {"id": row[0], "description": row[1], "due_at": row[2],
             "created_at": row[3], "source": row[4]}
            for row in rows
        ]

    def pending_hypotheses(self, limit=50):
        """Return future claims that still need an outcome check.

        Both predicted events and predicted states remain explicitly marked as
        hypotheses; overdue entries are surfaced for review, never auto-confirmed.
        """
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit = 50
        now = _iso(_utc_now())
        occurrence_rows = self.db.fetchall(
            """SELECT id, subject, action, object, occurred_at_utc, occurred_until_utc,
                      source, confidence, source_text
               FROM temporal_occurrences
               WHERE status = 'hypothesis' AND occurred_at_utc IS NOT NULL
               ORDER BY occurred_at_utc ASC, id ASC LIMIT ?""",
            (limit,),
        )
        observation_rows = self.db.fetchall(
            """SELECT id, subject, predicate, value, polarity, occurred_at_utc,
                      occurred_until_utc, source, confidence, source_text
               FROM temporal_observations
               WHERE status = 'hypothesis'
               ORDER BY occurred_at_utc ASC, id ASC LIMIT ?""",
            (limit,),
        )
        items = []
        for row in occurrence_rows:
            items.append({
                "kind": "event", "id": row[0], "subject": row[1],
                "action": row[2], "object": row[3], "due_at": row[4],
                "until": row[5], "source": row[6], "confidence": row[7],
                "source_text": row[8],
            })
        for row in observation_rows:
            items.append({
                "kind": "observation", "id": row[0], "subject": row[1],
                "predicate": row[2], "value": row[3], "polarity": bool(row[4]),
                "due_at": row[5], "until": row[6], "source": row[7],
                "confidence": row[8], "source_text": row[9],
            })
        for item in items:
            item["review_state"] = "pending" if item["due_at"] > now else "due_for_review"
        items.sort(key=lambda item: (item["due_at"], item["kind"], item["id"]))
        return items[:limit]

    def recent_events(self, limit=20):
        """Return recent events in chronological insertion order."""
        try:
            limit = max(1, min(200, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        rows = self.db.fetchall(
            """SELECT sequence, description, occurred_at_utc, recorded_at_utc, source
               FROM temporal_events ORDER BY sequence DESC LIMIT ?""",
            (limit,),
        )
        return [
            {"sequence": r[0], "description": r[1], "occurred_at": r[2],
             "recorded_at": r[3], "source": r[4]}
            for r in reversed(rows)
        ]

    def checkpoint(self):
        """Persist the latest known active time; safe to call before shutdown."""
        current = _iso(_utc_now())
        self.db.execute(
            """INSERT INTO temporal_state (id, last_seen_utc, last_sequence)
               VALUES (1, ?, 0)
               ON CONFLICT(id) DO UPDATE SET last_seen_utc=excluded.last_seen_utc""",
            (current,),
        )
        return current

    def snapshot(self):
        return {
            "now": self.now(),
            "continuity_since_previous_run": dict(self.startup_continuity),
            "recent_events": self.recent_events(10),
            "recent_occurrences": self.recent_occurrences(limit=10),
            "recent_observations": self.find_observations(limit=10),
            "pending_hypotheses": self.pending_hypotheses(limit=20),
        }
