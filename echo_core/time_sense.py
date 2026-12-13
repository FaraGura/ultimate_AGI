"""Persistent temporal foundation for Echo.

Separates calendar time, process-local monotonic duration, event time and
recording time. This is infrastructure for temporal reasoning, not a claim
that Echo subjectively experiences time.
"""
from datetime import datetime, timezone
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
                   source TEXT NOT NULL
               )"""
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

    def record_event(self, description, occurred_at=None, source="observation"):
        """Append a dated event; event time and ingestion time remain distinct."""
        description = str(description or "").strip()
        if not description:
            return None
        occurred = _parse_utc(occurred_at) if occurred_at else _utc_now()
        if occurred is None:
            return None
        recorded = _utc_now()
        row = self.db.fetchone(
            "SELECT last_sequence FROM temporal_state WHERE id=1"
        )
        sequence = (int(row[0]) if row else 0) + 1
        self.db.execute(
            """INSERT INTO temporal_events
               (sequence, description, occurred_at_utc, recorded_at_utc, source)
               VALUES (?, ?, ?, ?, ?)""",
            (sequence, description, _iso(occurred), _iso(recorded), str(source or "unspecified")),
        )
        self.db.execute(
            "UPDATE temporal_state SET last_sequence=?, last_seen_utc=? WHERE id=1",
            (sequence, _iso(recorded)),
        )
        return {
            "sequence": sequence,
            "description": description,
            "occurred_at": _iso(occurred),
            "recorded_at": _iso(recorded),
            "source": str(source or "unspecified"),
        }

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
        }
