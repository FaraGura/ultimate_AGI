# echo_core/memory_guard.py
"""
MemoryGuard — защита памяти Эхо от потерь (идея из Странника: снимки + бэкапы + восстановление).

Два уровня защиты:
1. Снимок выученного (лёгкий, при каждом выключении): всё, чему Эхо научили люди и
   ИИ-учитель, + имена — в JSON на десятки килобайт. Это «геном» обучения: из него
   можно заново вырастить выученное в любой базе (tools/restore_learned.py).
   Хранится 20 последних снимков.
2. Полная копия базы (тяжёлая, раз в сутки, в фоне): онлайн-бэкап SQLite порциями,
   не мешает Эхо работать. Хранятся 2 последние копии.
"""
import glob
import json
import os
import sqlite3
import threading
import time
from datetime import datetime

KEEP_SNAPSHOTS = 20
KEEP_BACKUPS = 2
BACKUP_EVERY_SECONDS = 24 * 3600


def _db_path(conn) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    return row[2] if row else ""


def _rotate(pattern: str, keep: int):
    files = sorted(glob.glob(pattern))
    for old in files[:-keep] if keep else files:
        try:
            os.remove(old)
        except OSError:
            pass


class MemoryGuard:
    def __init__(self, core, root_dir: str):
        self.core = core
        self.db = core.db
        self.snap_dir = os.path.join(root_dir, "data", "snapshots")
        self.backup_dir = os.path.join(root_dir, "_backups", "memory")
        self._backup_thread = None

    # ─── 1. Снимок выученного ────────────────────────────────────
    def snapshot_learned(self, reason: str = "shutdown") -> str:
        rows = self.db.fetchall(
            "SELECT subject, relation, object, method, source_text, status, created, updated "
            "FROM learning_journal ORDER BY created")
        if not rows:
            return ""
        state = {}
        try:
            for key, value in self.db.fetchall("SELECT key, value FROM persistent_state"):
                if key in ("self_name", "user_name"):
                    state[key] = value
        except Exception:
            pass
        data = {
            "format": "echo_learned_snapshot/1",
            "created": datetime.now().isoformat(timespec="seconds"),
            "reason": reason,
            "state": state,
            "facts": [dict(zip(("subject", "relation", "object", "method", "source_text",
                                "status", "created", "updated"), r)) for r in rows],
        }
        os.makedirs(self.snap_dir, exist_ok=True)
        path = os.path.join(self.snap_dir, f"learned_{datetime.now():%Y%m%d_%H%M%S}.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)  # атомарно: недописанный снимок не появится
        _rotate(os.path.join(self.snap_dir, "learned_*.json"), KEEP_SNAPSHOTS)
        return path

    # ─── 2. Полная копия базы ────────────────────────────────────
    def last_backup_age(self) -> float:
        files = sorted(glob.glob(os.path.join(self.backup_dir, "memory_*.db")))
        return time.time() - os.path.getmtime(files[-1]) if files else float("inf")

    def backup_if_due(self, force: bool = False):
        """Запускает фоновую копию, если последней больше суток (или force)."""
        if self._backup_thread and self._backup_thread.is_alive():
            return
        if not force and self.last_backup_age() < BACKUP_EVERY_SECONDS:
            return
        src_path = _db_path(self.db.conn)
        if not src_path or not os.path.exists(src_path):
            return
        import shutil
        os.makedirs(self.backup_dir, exist_ok=True)
        free = shutil.disk_usage(self.backup_dir).free
        if free < 3 * os.path.getsize(src_path):
            self.core.logger.warning("[MemoryGuard] Мало места на диске — полная копия памяти пропущена.")
            return
        self._backup_thread = threading.Thread(target=self._backup, args=(src_path,), daemon=True)
        self._backup_thread.start()

    def _backup(self, src_path: str):
        os.makedirs(self.backup_dir, exist_ok=True)
        final = os.path.join(self.backup_dir, f"memory_{datetime.now():%Y%m%d_%H%M%S}.db")
        tmp = final + ".part"
        for stale in glob.glob(os.path.join(self.backup_dir, "*.part")):
            try:
                os.remove(stale)  # недописанная копия с прошлого раза
            except OSError:
                pass
        try:
            src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, check_same_thread=False)
            dst = sqlite3.connect(tmp)
            # порциями по 2000 страниц с паузой — Эхо продолжает отвечать
            src.backup(dst, pages=2000, sleep=0.02)
            ok = dst.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            dst.close()
            src.close()
            if ok:
                os.replace(tmp, final)
                _rotate(os.path.join(self.backup_dir, "memory_*.db"), KEEP_BACKUPS)
                self.core.logger.info(f"[MemoryGuard] Полная копия памяти: {final}")
            else:
                os.remove(tmp)
                self.core.logger.error("[MemoryGuard] Копия не прошла проверку целостности — удалена.")
        except Exception as e:
            self.core.logger.error(f"[MemoryGuard] Ошибка копирования памяти: {e}")
            try:
                os.remove(tmp)
            except OSError:
                pass


    # ─── 3. Проверка и подготовка восстановления ─────────────────
    def inspect_backups(self):
        """Проверяет резервные копии, не открывая их для записи и не меняя рабочую БД."""
        reports = []
        pattern = os.path.join(self.backup_dir, "memory_*.db")
        for path in sorted(glob.glob(pattern), reverse=True):
            report = {
                "path": path,
                "name": os.path.basename(path),
                "created_at": datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds"),
                "size_bytes": os.path.getsize(path),
                "integrity_ok": False,
                "life_history": "unavailable",
                "life_history_records": 0,
                "damaged_episode_keys": [],
                "errors": [],
            }
            conn = None
            try:
                conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                check = conn.execute("PRAGMA quick_check").fetchone()
                if not check or check[0] != "ok":
                    report["errors"].append("sqlite_quick_check_failed")
                else:
                    report["integrity_ok"] = True

                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                if "life_history" in tables:
                    import hashlib
                    rows = conn.execute(
                        "SELECT episode_key, user_text, echo_response, content_hash FROM life_history"
                    ).fetchall()
                    damaged = []
                    for key, user_text, echo_response, expected in rows:
                        payload = (str(user_text or "") + "\\\\0" + str(echo_response or "")).encode("utf-8")
                        actual = hashlib.sha256(payload).hexdigest()
                        if actual != expected:
                            damaged.append(str(key))
                    report["life_history_records"] = len(rows)
                    report["damaged_episode_keys"] = damaged[:20]
                    report["life_history"] = "ok" if not damaged else "damaged"
                else:
                    report["life_history"] = "not_present_in_backup"
            except Exception as exc:
                report["integrity_ok"] = False
                report["errors"].append(str(exc))
            finally:
                if conn is not None:
                    conn.close()
            report["restorable_candidate"] = (
                report["integrity_ok"] and report["life_history"] in ("ok", "not_present_in_backup")
            )
            reports.append(report)
        return reports

    def prepare_recovery_candidate(self, backup_name: str):
        """Копирует выбранную проверенную БД в отдельный файл; рабочую БД не заменяет."""
        name = os.path.basename(str(backup_name or ""))
        if name != backup_name or not name.startswith("memory_") or not name.endswith(".db"):
            raise ValueError("Укажите имя резервной копии memory_*.db без пути.")
        source = os.path.join(self.backup_dir, name)
        if not os.path.isfile(source):
            raise FileNotFoundError("Резервная копия не найдена.")

        reports = {item["name"]: item for item in self.inspect_backups()}
        report = reports.get(name)
        if not report or not report.get("restorable_candidate"):
            raise ValueError("Копия не прошла проверку; подготовка восстановления отменена.")

        import shutil
        recovery_dir = os.path.join(self.backup_dir, "recovery_candidates")
        os.makedirs(recovery_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate = os.path.join(recovery_dir, f"candidate_{stamp}_{name}")
        temp = candidate + ".part"
        try:
            shutil.copy2(source, temp)
            conn = sqlite3.connect(f"file:{temp}?mode=ro", uri=True)
            try:
                check = conn.execute("PRAGMA quick_check").fetchone()
                if not check or check[0] != "ok":
                    raise RuntimeError("Проверка подготовленной копии не пройдена.")
            finally:
                conn.close()
            os.replace(temp, candidate)
        except Exception:
            try:
                os.remove(temp)
            except OSError:
                pass
            raise

        return {
            "candidate_path": candidate,
            "source_backup": source,
            "source_created_at": report["created_at"],
            "source_life_history": report["life_history"],
            "active_database_changed": False,
            "requires_explicit_switch": True,
        }


def restore_learned(core, snapshot_path: str) -> int:
    """Заново учит Эхо всему из снимка (только активные факты). Возвращает число фактов."""
    with open(snapshot_path, encoding="utf-8") as f:
        data = json.load(f)
    restored = 0
    for fact in data.get("facts", []):
        if fact.get("status") not in ("active", None):
            continue
        core._current_user_text = fact.get("source_text") or ""
        if core._learn_fact(fact["subject"], fact["relation"], fact["object"],
                            method=fact.get("method") or "restored"):
            restored += 1
    for key, value in (data.get("state") or {}).items():
        core.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)", (key, value))
    return restored
