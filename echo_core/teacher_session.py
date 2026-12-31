# echo_core/teacher_session.py
"""
Класс — Эхо учится у ИИ-учителя (LM Studio), как ребёнок у взрослого.

Цикл одного урока (идея из Странника: задание → ответ → проверка → экзамен-гейт):
  1. Тема: что назвал человек, иначе то, что Эхо знает «краем» (категория без своих
     фактов — ветка нейрона без продолжения), иначе базовые понятия, иначе повтор.
  2. Эхо спрашивает: «Расскажи мне про …». Учитель отвечает короткими фактами.
  3. Каждый факт Эхо усваивает в режиме ИИ-учителя (пониженное доверие, журнал помнит
     источник «ai_teacher»).
  4. Эхо смотрит, чего ещё не знает про тему (MemoryAwareness.gaps), и переспрашивает.
  5. Экзамен: учитель задаёт вопросы «да/нет» с правильным ответом, Эхо отвечает
     своим рассуждением. ≥ 2/3 — тема сдана, иначе уходит в очередь повторения.
Весь диалог — в окно (on_turn), в logs/teacher_*.jsonl и в эпизодическую память.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from echo_core.causal_graph import normalize

LM_STUDIO = "http://localhost:1234/v1"
# Основы мира — от общего к частному, чтобы факты сцеплялись в цепочки:
# воробей → птица → животное → живое существо → «дышит, растёт, умирает».
BASE_TOPICS = ["живое существо", "животное", "растение", "млекопитающее", "птица", "рыба", "насекомое",
               "человек", "дерево", "вода", "воздух", "огонь", "солнце", "земля", "еда", "лёд", "камень",
               "собака", "кошка", "дождь", "снег", "свет", "время", "дом"]

TEACHER_SYSTEM = (
    "Ты — терпеливый учитель для молодого символьного ИИ по имени Эхо. Эхо понимает только простые "
    "короткие утверждения, как трёхлетний ребёнок. Правила ответа:\n"
    "1. Только факты, по одному на строке, 3–7 строк. Без нумерации, без markdown, без вступлений.\n"
    "2. Используй только такие формы:\n"
    "   «X — это Y.» (кошка — это животное)\n"
    "   «X может Y.» (птица может летать)\n"
    "   «X не может Y.» / «X не Y.» (пингвин не может летать)\n"
    "   «X прилагательное.» (огонь горячий)\n"
    "   «X находится в Y.» (рыба находится в воде)\n"
    "3. X — одно существительное в именительном падеже. Пиши только то, что точно верно.\n"
    "4. Обязательно назови, к какой более общей группе относится X (кошка — это животное), и общие "
    "свойства, которые от этого следуют. Так Эхо сможет делать выводы по цепочке.\n"
    "Пример правильного ответа про «кошка»:\n"
    "Кошка — это животное.\nКошка — это млекопитающее.\nКошка может мяукать.\nКошка может лазить по деревьям.\n"
    "Кошка пушистая.\nКошка не может летать.\nКошка находится в доме."
)
CAUSE_SYSTEM = (
    "Ты — учитель для молодого символьного ИИ Эхо. Сейчас учишь её причинам и следствиям. "
    "Ответь 3–5 короткими фразами, по одной на строке, без нумерации и пояснений, только в таких формах:\n"
    "   «X даёт Y.» (солнце даёт тепло)\n"
    "   «От X Y глагол.» (от тепла лёд тает)\n"
    "   «Y глагол от X.» (дерево горит от огня)\n"
    "   «X помогает от Y.» (отдых помогает от усталости)\n"
    "X и Y — одно-два простых слова. Пиши только то, что точно верно."
)
EXAM_SYSTEM = (
    "Ты экзаменатор. Составь вопросы для проверки, что Эхо усвоила факты. Каждый вопрос — на отдельной "
    "строке в формате: Вопрос? | да  или  Вопрос? | нет\n"
    "Вопросы только «да/нет», короткие, в формах «X это Y?», «X может Y?», «X прилагательное?». "
    "Один из вопросов должен иметь ответ «нет». Без пояснений и нумерации."
)


class TeacherSession:
    def __init__(self, core, on_turn: Callable[[str, str], None] = None,
                 on_status: Callable[[dict], None] = None, base_url: str = LM_STUDIO,
                 on_stream: Callable[[str, int, str], None] = None):
        self.core = core
        self.base_url = base_url.rstrip("/")
        self.on_turn = on_turn or (lambda who, text: None)
        self.on_status = on_status or (lambda st: None)
        # живой поток ответа: (фаза «думает»/«пишет»/«готово», токенов размышления, текст ответа)
        self.on_stream = on_stream or (lambda phase, think, text: None)
        self.stop_event = threading.Event()
        self.model = None
        self.silent = 0
        self.stats = {"lessons": 0, "facts": 0, "passed": 0, "failed": 0, "topic": "", "stage": "ожидание"}
        self._ensure_tables()
        os.makedirs(os.path.join(self._root(), "logs"), exist_ok=True)
        self.log_path = os.path.join(self._root(), "logs", f"teacher_{datetime.now():%Y%m%d_%H%M%S}.jsonl")

    @staticmethod
    def _root():
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _ensure_tables(self):
        self.core.db.execute(
            """CREATE TABLE IF NOT EXISTS teacher_topics (
                   topic TEXT PRIMARY KEY, lessons INTEGER DEFAULT 0, best_score REAL DEFAULT 0,
                   status TEXT DEFAULT 'learning', updated REAL)""")

    # ─── Связь с LM Studio ───────────────────────────────────────
    def _http(self, path: str, payload: dict = None, timeout: int = 180) -> dict:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data,
                                     headers={"Content-Type": "application/json"},
                                     method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")

    # Предпочтение учителей: быстрые «нерассуждающие» instruct-модели первыми,
    # рассуждающие (gemma-4, qwen3, deepseek-r1) — в конце: они думают минутами.
    PREFERRED = ("qwen2.5-7b-instruct", "qwen2.5-vl-7b", "qwen2.5-14b", "qwen2.5", "llama", "mistral",
                 "qwen2.5-coder", "gemma-3", "qwen3", "gemma-4", "deepseek-r1")

    def _rank(self, model_id: str) -> int:
        mid = model_id.lower()
        for i, key in enumerate(self.PREFERRED):
            if key in mid:
                return i
        return len(self.PREFERRED)

    def check_teacher(self) -> Tuple[bool, str]:
        """(доступна ли LM Studio, выбранная модель или текст ошибки).
        Если в LM Studio модель уже загружена — берём её (выбор человека).
        Иначе выбираем лучшую из скачанных; LM Studio загрузит её сама (JIT)."""
        try:
            models = [m.get("id") for m in self._http("/models", timeout=5).get("data", []) if m.get("id")]
            chat = [m for m in models if "embed" not in m.lower()]
            if not chat:
                return False, "LM Studio отвечает, но моделей нет"
            loaded = []
            try:
                req = urllib.request.Request(self.base_url.rsplit("/v1", 1)[0] + "/api/v0/models")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}").get("data", [])
                loaded = [m.get("id") for m in data if m.get("state") == "loaded" and m.get("id") in chat]
            except Exception:
                pass
            self.model = loaded[0] if loaded else sorted(chat, key=self._rank)[0]
            note = "" if loaded else " (загрузится при первом запросе)"
            return True, self.model + note
        except Exception as e:
            return False, f"LM Studio недоступна ({e.__class__.__name__}). Включи сервер на порту 1234."

    def ask_teacher(self, system: str, user: str, max_tokens: int = 4000) -> str:
        """Рассуждающие модели (gemma-4, qwen3, deepseek-r1) сначала «думают»: на это уходит
        большая часть токенов, а ответ приходит в content уже после. Поэтому даём запас токенов,
        вырезаем <think>, а если ответа всё же нет — просим ещё раз, коротко и без размышлений."""
        for attempt in range(2):
            sys_prompt = system if attempt == 0 else system + "\nОтвечай сразу, без рассуждений вслух."
            payload = {"messages": [{"role": "system", "content": sys_prompt},
                                    {"role": "user", "content": user if attempt == 0 else user + " /no_think"}],
                       "temperature": 0.3, "max_tokens": max_tokens, "stream": False}
            if self.model:
                payload["model"] = self.model
            started = time.time()
            content, reasoning, finish = self._stream_chat(payload)
            text = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
            text = re.sub(r"^.*?</think>", "", text, flags=re.DOTALL).strip()
            self._raw_log({"attempt": attempt, "seconds": round(time.time() - started, 1),
                           "finish": finish, "content": content, "reasoning_chars": len(reasoning)})
            if text:
                return text
            self._turn("Система", "Учитель долго размышлял и не успел ответить — переспрашиваю коротко…", "system")
        return ""

    def _stream_chat(self, payload: dict) -> Tuple[str, str, str]:
        """Потоковый запрос (SSE): ответ виден в окне по мере генерации, стоп срабатывает сразу."""
        payload = dict(payload, stream=True)
        req = urllib.request.Request(self.base_url + "/chat/completions",
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        content, reasoning, finish, think_tokens, last = "", "", "", 0, 0.0
        plain = []  # сервер может ответить не потоком, а одним JSON
        with urllib.request.urlopen(req, timeout=600) as resp:
            for raw in resp:
                if self.stop_event.is_set():
                    break  # закрытие соединения — LM Studio прекращает генерацию
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line.startswith("data:"):
                    plain.append(line)
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    choice = (json.loads(chunk).get("choices") or [{}])[0]
                except ValueError:
                    continue
                delta = choice.get("delta") or {}
                r = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if r:
                    reasoning += r
                    think_tokens += 1
                c = delta.get("content") or ""
                if c:
                    content += c
                finish = choice.get("finish_reason") or finish
                if time.time() - last > 0.5:
                    last = time.time()
                    visible = re.sub(r"<think>.*?(</think>|$)", "", content, flags=re.DOTALL)
                    in_think = "<think>" in content and "</think>" not in content
                    self.on_stream("думает" if (r or in_think) and not visible.strip() else "пишет",
                                   think_tokens or len(content) // 4 if in_think else think_tokens, visible)
        if not content and not reasoning and plain:
            try:
                choice = (json.loads("".join(plain)).get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                content = msg.get("content") or ""
                reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
                finish = choice.get("finish_reason") or ""
            except ValueError:
                pass
        self.on_stream("готово", think_tokens, "")
        return content, reasoning, finish

    def _raw_log(self, record: dict):
        try:
            with open(self.log_path.replace(".jsonl", "_raw.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ─── Журнал урока ────────────────────────────────────────────
    def _turn(self, who: str, text: str, kind: str = "talk"):
        self.on_turn(who, text)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": datetime.now().isoformat(timespec="seconds"), "who": who,
                                    "kind": kind, "text": text}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _status(self, **kw):
        self.stats.update(kw)
        self.on_status(dict(self.stats))

    # ─── Выбор темы ──────────────────────────────────────────────
    def pick_topic(self, wanted: Optional[str] = None) -> Optional[str]:
        if wanted and wanted.strip():
            w = wanted.strip().lower()
            return w if " " in w else self.core._canonical_concept(w)
        db = self.core.db
        done = {r[0] for r in db.fetchall("SELECT topic FROM teacher_topics WHERE status='mastered'")}
        tried = {r[0] for r in db.fetchall("SELECT topic FROM teacher_topics")}
        # 1) базовые понятия мира — фундамент, от которого строятся выводы
        for t in BASE_TOPICS:
            if t not in tried:
                return t
        # 2) повтор: не сданные темы, начиная с худших (не больше двух попыток на тему)
        row = db.fetchone("SELECT topic FROM teacher_topics WHERE status!='mastered' AND lessons < 2 "
                          "ORDER BY best_score, updated LIMIT 1")
        if row:
            return row[0]
        # 3) «край» знания: предметы, о которых Эхо слышала, но сама ничего не знает.
        #    Только существительные в начальной форме («в бутылках» → «бутылка»).
        rows = db.fetchall("SELECT object FROM learning_journal WHERE relation IN ('IS_A','LOCATED_IN') "
                           "AND status='active' ORDER BY created DESC LIMIT 60")
        morph = self.core._get_morph_safe()
        for (obj,) in rows:
            t = self.core._canonical_concept(re.sub(r"^(в|во|на|под|над|у|около|возле)\s+", "", normalize(obj)))
            if not t or " " in t or t in tried or len(t) < 3:
                continue
            if morph:
                p = morph.parse(t)[0]
                if "NOUN" not in p.tag or p.normal_form != t:
                    continue
            if not db.fetchone("SELECT 1 FROM learning_journal WHERE subject=? AND status='active'", (t,)):
                return t
        rest = [t for t in BASE_TOPICS if t not in done]
        return rest[0] if rest else None

    # ─── Усвоение фактов ─────────────────────────────────────────
    def _teach_lines(self, text: str, topic: str = "") -> List[str]:
        """Речь учителя → простые факты (teacher_normalizer) → Эхо усваивает по одному."""
        from echo_core.teacher_normalizer import normalize_teacher_text
        learned = []
        lines = normalize_teacher_text(text, topic or self.stats.get("topic", ""))
        self.core.set_teaching_mode(True)
        try:
            for line in lines:
                if not line or len(line) > 160 or line.endswith("?"):
                    continue
                # «ok» — Эхо разобрала фразу в факт (новый или уже знакомый: повтор тоже закрепляет)
                if self.core.generate_response(line) == "ok":
                    learned.append(line.rstrip("."))
        finally:
            self.core.set_teaching_mode(False)
        return learned

    def _echo_says(self, text: str):
        self._turn("Эхо", text)

    # ─── Экзамен ─────────────────────────────────────────────────
    def _exam(self, topic: str, facts: List[str]) -> float:
        self._status(stage="экзамен")
        raw = self.ask_teacher(EXAM_SYSTEM, f"Тема: {topic}. Факты, которым ты научил Эхо:\n" +
                               "\n".join(facts) + "\nСоставь 3 вопроса.")
        questions = []
        for line in raw.splitlines():
            m = re.match(r"^[\s\-•*\d.)]*(.+\?)\s*\|\s*(да|нет)\b", line.strip(), re.IGNORECASE)
            if m:
                questions.append((m.group(1).strip(), m.group(2).lower()))
        if not questions:
            self._turn("Система", "Учитель не смог составить экзамен — тема остаётся на повтор.", "system")
            return 0.0
        right = 0
        for q, expected in questions[:4]:
            if self.stop_event.is_set():
                break
            self._turn("Учитель", q, "exam")
            answer = self._exam_answer(q)
            self._echo_says(answer)
            said = "да" if answer.lower().startswith("да") else "нет" if answer.lower().startswith("нет") else "?"
            ok = said == expected
            right += ok
            self._turn("Система", ("✓ верно" if ok else f"✗ ожидалось «{expected}»"), "grade")
        return right / max(1, min(len(questions), 4))

    def _exam_answer(self, q: str) -> str:
        """Ответ на вопрос экзамена: сначала значения слов («X и Y — синонимы?»), затем вывод по памяти."""
        u = getattr(self.core, "understanding", None)
        if u is not None:
            try:
                r = u.meanings.yes_no(q)
                if r:
                    return r
            except Exception:
                pass
        return self.core.awareness.answer_yes_no(q) or "Не знаю."

    # ─── Урок ────────────────────────────────────────────────────
    def lesson(self, wanted: Optional[str] = None) -> Optional[float]:
        topic = self.pick_topic(wanted)
        if not topic:
            self._turn("Система", "Темы закончились — все базовые понятия сданы.", "system")
            return None
        self._status(topic=topic, stage="вопрос")
        question = f"Расскажи мне про «{topic}». Что это такое?"
        self._echo_says(question)
        reply = self.ask_teacher(TEACHER_SYSTEM, question)
        if not reply:
            self._turn("Система", "Учитель промолчал — подробности в журнале *_raw.jsonl.", "system")
            self.silent += 1
            return None
        self.silent = 0
        self._turn("Учитель", reply)
        learned = self._teach_lines(reply, topic)
        self._status(stage="усвоение", facts=self.stats["facts"] + len(learned))
        self._echo_says(("Поняла так: " + "; ".join(learned[:12]) + ".") if learned
                        else "Не смогла разобрать эти фразы. Скажи проще?")

        # Эхо видит пробелы и переспрашивает
        if not self.stop_event.is_set():
            gap = self.core.awareness.gaps(f"Что ты не знаешь про {topic}?") or ""
            m = re.search(r"не знаю: (.+?)\. Расскажешь", gap)
            if m:
                follow = f"А про «{topic}»: {m.group(1)}?"
                self._echo_says(follow)
                reply2 = self.ask_teacher(TEACHER_SYSTEM, follow)
                if reply2:
                    self._turn("Учитель", reply2)
                    more = self._teach_lines(reply2, topic)
                    learned += more
                    self._status(facts=self.stats["facts"] + len(more))
                    self._echo_says(("Ещё поняла: " + "; ".join(more[:10]) + ".") if more else "Это мне пока трудно.")

        # Причины и следствия: из них Эхо отвечает на «почему?» и «что будет, если?»
        if not self.stop_event.is_set():
            ask = f"Что бывает от «{topic}», от чего бывает «{topic}» и от чего помогает «{topic}»?"
            self._echo_says(ask)
            reply3 = self.ask_teacher(CAUSE_SYSTEM, ask, max_tokens=1500)
            if reply3:
                self._turn("Учитель", reply3)
                causal = self._teach_lines(reply3, topic)
                self._status(facts=self.stats["facts"] + len(causal))
                self._echo_says(("Поняла причины: " + "; ".join(causal[:6]) + ".") if causal
                                else "Причины мне пока трудно понять.")

        score = self._exam(topic, learned) if learned and not self.stop_event.is_set() else 0.0
        mastered = score >= 0.66
        row = self.core.db.fetchone("SELECT lessons, best_score FROM teacher_topics WHERE topic=?", (topic,))
        lessons = (row[0] if row else 0) + 1
        best = max(score, row[1] if row else 0.0)
        self.core.db.execute(
            "INSERT OR REPLACE INTO teacher_topics (topic, lessons, best_score, status, updated) VALUES (?,?,?,?,?)",
            (topic, lessons, best, "mastered" if best >= 0.66 else "learning", time.time()))
        self._status(lessons=self.stats["lessons"] + 1,
                     passed=self.stats["passed"] + (1 if mastered else 0),
                     failed=self.stats["failed"] + (0 if mastered else 1), stage="итог")
        self._turn("Система", f"Тема «{topic}»: экзамен {round(score * 100)}% — "
                              f"{'сдана ✓' if mastered else 'на повтор ↻'}", "result")
        try:
            self.core.memory.remember_episode(f"Урок у ИИ-учителя: {topic}",
                                              f"Выучила {len(learned)} фактов, экзамен {round(score * 100)}%",
                                              importance=0.7)
        except Exception:
            pass
        return score

    def run(self, lessons: int = 5, wanted: Optional[str] = None):
        ok, info = self.check_teacher()
        if not ok:
            self._turn("Система", info, "system")
            self._status(stage="нет учителя")
            return
        self._turn("Система", f"Учитель на связи: {info}. Уроков: {lessons}.", "system")
        self.silent = 0
        queue = [t.strip() for t in (wanted or "").split(",") if t.strip()]  # «вода, огонь, птица»
        for i in range(lessons):
            if self.stop_event.is_set():
                break
            if self.silent >= 2:
                self._turn("Система", "Учитель дважды не ответил — останавливаю занятие. "
                                      "Проверь модель в LM Studio.", "system")
                break
            try:
                self.lesson(queue[i] if i < len(queue) else None)
            except urllib.error.URLError as e:
                self._turn("Система", f"Связь с учителем пропала: {e}", "system")
                break
            except Exception as e:
                self._turn("Система", f"Ошибка урока: {e}", "system")
        self._status(stage="закончено" if not self.stop_event.is_set() else "остановлено")
        self._turn("Система", f"Занятие окончено. Уроков: {self.stats['lessons']}, фактов: {self.stats['facts']}, "
                              f"сдано тем: {self.stats['passed']}. Журнал: {self.log_path}", "system")
