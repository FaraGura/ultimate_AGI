# echo_core/teacher_normalizer.py
"""
Переводчик речи ИИ-учителя в простые факты, которые понимает Эхо.

Учителя (особенно небольшие модели) пишут списками, местоимениями и сложными
предложениями. Эхо понимает «X — это Y», «X может Y», «X не Y», «X имеет Y».
Здесь — разложение:
  «Оно имеет: 1. Тело.»                 → «живое существо имеет тело»
  «Оно может есть, двигаться и спать.»   → три факта «… может есть / двигаться / спать»
  «X — это организм, который может расти» → «X — это организм» + «X может расти»
  «…разными видами, такими как животные, растения» → «животное — это X», «растение — это X»
"""
import re
from typing import List

PRONOUNS = r"(?:он|она|оно|они|это|эти|этот|эта)"
EXAMPLE_LEADS = r"(?:такими как|такие как|таких как|например|к ним относятся|среди них)"


EXCEPTION_MARK = re.compile(r"\b(кроме|за исключением|исключение|не все|некоторые|иногда|обычно|часто)\b", re.IGNORECASE)


def _clean(line: str) -> str:
    # оговорки («(кроме птиц)», «за исключением…») делают утверждение не общим — такую фразу не берём
    if EXCEPTION_MARK.search(line):
        return ""
    if re.search(r"\bне\b.*(?<!такими )(?<!такие )\bкак\s+[А-Яа-яЁё]+", line, re.IGNORECASE):
        return ""  # «не может летать, как птицы» — сравнение, а не общее правило
    if not re.search(r"\b(?:такими|такие|таких|так)\s+как\b", line, re.IGNORECASE):
        line = re.sub(r",?\s+как\s+[А-Яа-яЁё]+([.,;]|\s*$)", r"\1", line.strip())
    line = re.sub(r"[*_#`>]+", "", line)
    line = re.sub(r"^\s*(?:\d+[.)]|[-•–])\s*", "", line)
    line = re.sub(r"\([^)]*\)", "", line)           # уточнения в скобках
    return re.sub(r"\s+", " ", line).strip(" .;")


def _split_enum(text: str) -> List[str]:
    parts = re.split(r",\s*|\s+и\s+|\s+или\s+", text)
    return [p.strip(" .;") for p in parts if p.strip(" .;")]


def normalize_teacher_text(text: str, topic: str, morph=None) -> List[str]:
    topic = topic.strip()
    facts: List[str] = []
    header = None  # «Оно имеет» — ждём список

    def add(sentence: str):
        s = sentence.strip(" .;:")
        if not s:
            return
        s = re.sub(rf"^{PRONOUNS}\s+", topic + " ", s, flags=re.IGNORECASE)
        s = re.sub(r"^(живые существа|животные|растения|птицы|рыбы|насекомые|люди)\b",
                   lambda m: m.group(1), s, flags=re.IGNORECASE)
        # «X — это Y, который может Z»
        m = re.match(r"^(.+?)\s*[—–-]\s*это\s+(.+?),?\s+(?:который|которая|которое|которые)\s+(.+)$", s, re.IGNORECASE)
        if m:
            add(f"{m.group(1)} — это {m.group(2)}")
            add(f"{m.group(1)} {m.group(3)}")
            return
        # «…видами, такими как A, B и C» → A — это X
        m = re.match(rf"^(.+?),?\s+{EXAMPLE_LEADS}\s+(.+)$", s, re.IGNORECASE)
        if m:
            for item in _split_enum(m.group(2)):
                if len(item.split()) <= 2:
                    facts.append(f"{item} — это {topic}")
            return
        # «X может A, B и C» / «X может A и B»
        m = re.match(r"^(.+?)\s+(может|могут|умеет|умеют|не может|не могут)\s+(.+)$", s, re.IGNORECASE)
        if m and re.search(r"\sили\s", m.group(3)):
            return  # «могут быть теплокровными или холоднокровными» — выбор, а не два факта
        if m and re.search(r",|\sи\s", m.group(3)):
            verb = None
            for item in _split_enum(m.group(3)):
                head = item.split()[0].lower()
                if head.endswith(("ть", "ться", "ти", "чь")):
                    verb = head
                elif verb:  # «жить в воде, на суше» → «жить на суше»
                    item = f"{verb} {item}"
                else:
                    continue
                facts.append(f"{m.group(1)} {m.group(2)} {item}")
            return
        # «X имеет A, B и C»
        m = re.match(r"^(.+?)\s+(имеет|имеют|нуждается в|нуждаются в)\s+(.+)$", s, re.IGNORECASE)
        if m and "," in m.group(3):  # «роста и развития» — одно целое, делим только по запятым
            for item in [p.strip(" .;") for p in m.group(3).split(",") if p.strip(" .;")]:
                facts.append(f"{m.group(1)} {m.group(2)} {item}")
            return
        facts.append(s)

    for raw in text.splitlines():
        if not raw.strip():
            continue
        is_item = bool(re.match(r"^\s*(?:\d+[.)]|[-•–])\s+", raw))
        line = _clean(raw)
        if not line:
            continue
        if raw.rstrip().endswith(":"):
            header = re.sub(rf"^{PRONOUNS}\s+", topic + " ", line.rstrip(":"), flags=re.IGNORECASE)
            continue
        if is_item and header:
            item = line[0].lower() + line[1:]
            add(f"{header} {item}")
            continue
        if not is_item:
            header = None
        for sentence in re.split(r"(?<=[.!])\s+", line):
            add(sentence)
    # без дублей, без вопросов, без слишком длинных
    out, seen = [], set()
    for f in facts:
        f = re.sub(r"\s+", " ", f).strip(" .")
        if f and "?" not in f and len(f.split()) <= 9 and f.lower() not in seen:
            seen.add(f.lower())
            out.append(f)
    return out
