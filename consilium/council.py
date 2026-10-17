# -*- coding: utf-8 -*-
"""
Совет ИИ — конференция нескольких ИИ с человеком-председателем.

Человек вбрасывает идею → ИИ спорят между собой по раундам → когда ≥ порога
(по умолчанию 80%) согласны, координатор пишет ИТОГ и совет ждёт решения
председателя: «Одобрить» или поправка (обсуждение продолжается).
Председатель может в любой момент остановить совет и вмешаться.

Только стандартная библиотека Python 3.8+ (ничего ставить не нужно).
Запуск:  python council.py   → открыть http://127.0.0.1:8765
"""
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "council_config.json")
LOGS_DIR = os.path.join(HERE, "logs")
DECISIONS_PATH = os.path.join(HERE, "decisions.md")
HUMAN = "Председатель"
SYSTEM = "Совет"

STATUS_RE = re.compile(r"СТАТУС\s*:\s*(СОГЛАСЕН|ВОЗРАЖАЮ|ТУПИК)", re.IGNORECASE)


# ─────────────────────────── Конфигурация ───────────────────────────
def load_config() -> dict:
    path = CONFIG_PATH
    if not os.path.exists(path):
        path = os.path.join(HERE, "council_config.example.json")
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("port", 8765)
    cfg.setdefault("consensus_threshold", 0.8)
    cfg.setdefault("min_rounds", 2)
    cfg.setdefault("max_rounds", 6)
    cfg.setdefault("max_tokens", 700)
    cfg.setdefault("temperature", 0.8)
    cfg.setdefault("timeout_sec", 180)
    cfg.setdefault("context_messages", 40)
    cfg["participants"] = [p for p in cfg.get("participants", []) if p.get("enabled", True)]
    return cfg


def resolve_key(p: dict) -> str:
    """Ключ берётся из переменной окружения (api_key_env) или из поля api_key."""
    env = p.get("api_key_env")
    if env and os.environ.get(env):
        return os.environ[env]
    return p.get("api_key", "") or ""


# ─────────────────────────── Вызов моделей ───────────────────────────
def _post_json(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        if v:
            req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"HTTP {e.code}: {body}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"нет связи: {e.reason}")


def call_model(p: dict, system_prompt: str, messages: list, cfg: dict) -> str:
    kind = p.get("type", "openai")
    key = resolve_key(p)
    timeout = int(p.get("timeout_sec", cfg["timeout_sec"]))
    max_tokens = int(p.get("max_tokens", cfg["max_tokens"]))
    temperature = float(p.get("temperature", cfg["temperature"]))

    if kind == "anthropic":
        url = p.get("base_url", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        payload = {"model": p["model"], "system": system_prompt, "messages": messages,
                   "max_tokens": max_tokens, "temperature": temperature}
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        out = _post_json(url, payload, headers, timeout)
        return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text").strip()

    # OpenAI-совместимые: DeepSeek, Gemini, ChatGPT, YandexGPT, LM Studio, Ollama...
    url = p["base_url"].rstrip("/") + "/chat/completions"
    payload = {"model": p["model"], "messages": [{"role": "system", "content": system_prompt}] + messages,
               "max_tokens": max_tokens, "temperature": temperature}
    headers = {"Authorization": f"Bearer {key}" if key else ""}
    for hk, hv in (p.get("extra_headers") or {}).items():
        headers[hk] = hv
    out = _post_json(url, payload, headers, timeout)
    msg = (out.get("choices") or [{}])[0].get("message", {})
    return (msg.get("content") or "").strip()


# ─────────────────────────── Правила совета ───────────────────────────
def build_system_prompt(cfg: dict, p: dict, others: list, devil: bool) -> str:
    rules = cfg.get("common_rules", "")
    names = ", ".join(others) if others else "—"
    parts = [
        f"Ты — {p['name']}, участник Совета ИИ. Другие участники: {names}. "
        f"Председатель — человек, автор задачи.",
        rules,
    ]
    if p.get("role"):
        parts.append(f"ТВОЯ РОЛЬ В СОВЕТЕ: {p['role']}")
    if devil:
        parts.append(
            "В ЭТОМ РАУНДЕ ТЫ — АДВОКАТ ДЬЯВОЛА: найди самое слабое место в ведущем предложении "
            "и атакуй его аргументированно. Согласиться в этом раунде тебе нельзя."
        )
    return "\n\n".join(x for x in parts if x)


def to_messages(transcript: list, me: str, limit: int) -> list:
    """Лента совета глазами участника: свои реплики — assistant, всё прочее — user."""
    msgs = []
    for m in transcript[-limit:]:
        if m["author"] == me:
            role, text = "assistant", m["text"]
        else:
            role, text = "user", f"[{m['author']}]: {m['text']}"
        if msgs and msgs[-1]["role"] == role:          # склеиваем подряд идущие
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "[Совет]: Начинаем обсуждение."})
    if msgs[-1]["role"] != "user":
        msgs.append({"role": "user", "content": "[Совет]: Твоя очередь."})
    return msgs


def parse_status(text: str) -> str:
    found = STATUS_RE.findall(text or "")
    return found[-1].upper() if found else "ВОЗРАЖАЮ"


# ─────────────────────────── Движок совета ───────────────────────────
class Council:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.transcript = []            # [{id, author, text, status, round, ts, kind}]
        self.state = "idle"             # idle | running | stopping | paused | awaiting_approval | approved
        self.round = 0
        self.topic = ""
        self.pending_human = []
        self.thread = None
        self.log_path = None
        os.makedirs(LOGS_DIR, exist_ok=True)

    # — служебное —
    def _add(self, author, text, kind="msg", status=None):
        with self.lock:
            m = {"id": len(self.transcript), "author": author, "text": text, "kind": kind,
                 "status": status, "round": self.round, "ts": datetime.now().strftime("%H:%M:%S")}
            self.transcript.append(m)
        self._append_log(m)
        return m

    def _append_log(self, m):
        if not self.log_path:
            return
        head = f"### {m['author']}" + (f" · раунд {m['round']}" if m["round"] else "") + f" · {m['ts']}"
        if m.get("status"):
            head += f" · {m['status']}"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(f"{head}\n\n{m['text']}\n\n")

    def snapshot(self, since: int = 0) -> dict:
        with self.lock:
            return {"state": self.state, "round": self.round, "topic": self.topic,
                    "participants": [{"name": p["name"], "role": p.get("role", ""),
                                      "model": p.get("model", "")} for p in self.cfg["participants"]],
                    "messages": self.transcript[since:]}

    # — команды председателя —
    def new_topic(self, text: str):
        if self.state in ("running", "stopping"):
            return "Совет ещё обсуждает. Сначала «Стоп»."
        self.transcript, self.round, self.topic = [], 0, text.strip()
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        self.log_path = os.path.join(LOGS_DIR, f"совет_{stamp}.md")
        with open(self.log_path, "w", encoding="utf-8") as f:
            f.write(f"# Совет ИИ — {datetime.now():%Y-%m-%d %H:%M}\n\n")
        self._add(HUMAN, self.topic, kind="topic")
        self._start()
        return None

    def human_says(self, text: str):
        text = text.strip()
        if not text:
            return
        if self.state in ("running", "stopping"):
            # вмешательство на ходу: вставим перед следующим выступающим
            with self.lock:
                self.pending_human.append(text)
            return
        self._add(HUMAN, text, kind="human")
        if self.state in ("paused", "awaiting_approval", "idle", "approved") and self.topic:
            self._start()

    def stop(self):
        if self.state == "running":
            self.state = "stopping"

    def resume(self):
        if self.state in ("paused", "awaiting_approval") and self.topic:
            self._start()

    def approve(self):
        if self.state != "awaiting_approval":
            return "Нечего одобрять: итога ещё нет."
        summary = next((m for m in reversed(self.transcript) if m["kind"] == "summary"), None)
        with open(DECISIONS_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n## {datetime.now():%Y-%m-%d %H:%M} — {self.topic[:80]}\n\n")
            f.write((summary["text"] if summary else "(итог не найден)") + "\n")
            if self.log_path:
                f.write(f"\n_Протокол: {os.path.basename(self.log_path)}_\n")
        self.state = "approved"
        self._add(SYSTEM, "✅ Председатель одобрил итог. Решение записано в decisions.md.", kind="system")
        return None

    # — главный цикл —
    def _start(self):
        if self.thread and self.thread.is_alive():
            return
        self.state = "running"
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _flush_human(self):
        with self.lock:
            pending, self.pending_human = self.pending_human, []
        for t in pending:
            self._add(HUMAN, t, kind="human")
        return bool(pending)

    def _run(self):
        cfg = self.cfg
        people = cfg["participants"]
        if len(people) < 2:
            self._add(SYSTEM, "Нужно минимум 2 включённых участника в council_config.json.", kind="system")
            self.state = "paused"
            return
        rounds_this_run = 0
        try:
            while self.state == "running":
                self.round += 1
                rounds_this_run += 1
                devil = people[(self.round - 1) % len(people)]["name"] if cfg.get("devils_advocate", True) else None
                self._add(SYSTEM, f"— Раунд {self.round}" + (f" · адвокат дьявола: {devil}" if devil else "") + " —",
                          kind="round")
                statuses = {}
                for p in people:
                    if self.state != "running":
                        break
                    self._flush_human()
                    others = [q["name"] for q in people if q["name"] != p["name"]]
                    sys_prompt = build_system_prompt(cfg, p, others, devil == p["name"])
                    msgs = to_messages(self.transcript, p["name"], cfg["context_messages"])
                    try:
                        reply = call_model(p, sys_prompt, msgs, cfg) or "(пустой ответ)"
                    except Exception as e:
                        self._add(SYSTEM, f"⚠️ {p['name']} не ответил: {e}", kind="error")
                        continue
                    st = parse_status(reply)
                    if devil == p["name"] and st == "СОГЛАСЕН":
                        st = "ВОЗРАЖАЮ"
                    statuses[p["name"]] = st
                    self._add(p["name"], reply, status=st)

                if self.state != "running":
                    break
                answered = len(statuses)
                agree = sum(1 for s in statuses.values() if s == "СОГЛАСЕН")
                stuck = sum(1 for s in statuses.values() if s == "ТУПИК")
                # адвокат дьявола не мешает консенсусу: считаем без него
                voters = answered - (1 if devil in statuses else 0)
                share = agree / voters if voters else 0.0

                if rounds_this_run >= cfg["min_rounds"] and voters >= 1 and share >= cfg["consensus_threshold"]:
                    self._summarize(people, agree, voters)
                    self.state = "awaiting_approval"
                    break
                if answered and stuck / answered >= 0.5:
                    self._add(SYSTEM, f"⛔ Совет зашёл в тупик ({stuck} из {answered}). Нужна подсказка председателя.",
                              kind="system")
                    self.state = "paused"
                    break
                if rounds_this_run >= cfg["max_rounds"]:
                    self._add(SYSTEM, f"⏸ {rounds_this_run} раундов без согласия ({agree}/{voters}). "
                                      "Посмотрите спор и подскажите направление — или «Продолжить».", kind="system")
                    self.state = "paused"
                    break
        finally:
            if self.state in ("running", "stopping"):
                self._flush_human()
                if self.state == "stopping":
                    self._add(SYSTEM, "⏹ Совет остановлен председателем. Напишите поправку или «Продолжить».",
                              kind="system")
                self.state = "paused"

    def _summarize(self, people, agree, voters):
        coord_name = self.cfg.get("coordinator") or people[0]["name"]
        coord = next((p for p in people if p["name"] == coord_name), people[0])
        others = [q["name"] for q in people if q["name"] != coord["name"]]
        prompt = build_system_prompt(self.cfg, coord, others, False) + (
            "\n\nСЕЙЧАС ТЫ КООРДИНАТОР. Совет достиг согласия. Напиши ИТОГ для председателя: "
            "1) решение; 2) почему именно так; 3) что осталось спорным и чьё это мнение; "
            "4) первые конкретные шаги. Без новых идей, только то, о чём договорились. "
            "Статус в конце не нужен.")
        msgs = to_messages(self.transcript, coord["name"], self.cfg["context_messages"])
        try:
            text = call_model(coord, prompt, msgs, self.cfg)
        except Exception as e:
            text = f"(координатор {coord['name']} не смог написать итог: {e})"
        self._add(f"ИТОГ · {coord['name']}", f"Согласие {agree} из {voters}.\n\n{text}", kind="summary")
        self._add(SYSTEM, "🟢 Ждём решения председателя: «Одобрить» или напишите, что не так.", kind="system")


# ─────────────────────────── Веб-сервер ───────────────────────────
COUNCIL = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/state"):
            since = 0
            m = re.search(r"since=(\d+)", self.path)
            if m:
                since = int(m.group(1))
            return self._send(200, COUNCIL.snapshot(since))
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "council.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            body = {}
        action, text = body.get("action"), body.get("text", "")
        err = None
        if action == "topic":
            err = COUNCIL.new_topic(text)
        elif action == "say":
            COUNCIL.human_says(text)
        elif action == "stop":
            COUNCIL.stop()
        elif action == "resume":
            COUNCIL.resume()
        elif action == "approve":
            err = COUNCIL.approve()
        else:
            err = "неизвестная команда"
        self._send(200, {"ok": err is None, "error": err})


def main():
    global COUNCIL
    cfg = load_config()
    COUNCIL = Council(cfg)
    port = int(cfg["port"])
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    names = ", ".join(p["name"] for p in cfg["participants"]) or "никого (проверьте конфиг)"
    print(f"Совет ИИ запущен: {url}\nУчастники: {names}\nОстановить: Ctrl+C")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nСовет закрыт.")


if __name__ == "__main__":
    main()
