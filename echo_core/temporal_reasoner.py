"""Compositional temporal expression parsing for Echo.

This module normalizes relative time expressions into anchored instants.
It does not invent missing observations or predict physical outcomes.
"""
from datetime import datetime, timedelta, timezone
import re


_NUMBER_WORDS = {
    "один": 1, "одна": 1, "одно": 1, "одну": 1,
    "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
    "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13,
    "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
    "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19,
    "двадцать": 20, "пол": 0.5, "половина": 0.5, "половину": 0.5,
    "четверть": 0.25, "полтора": 1.5, "полторы": 1.5,
}
_UNIT_SECONDS = {
    "секунда": 1, "минута": 60, "час": 3600,
    "день": 86400, "сутки": 86400, "неделя": 604800,
    "месяц": 2629800, "год": 31557600,
}
_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[а-яё]+", re.IGNORECASE)


class TemporalReasoner:
    """Turns compositional Russian time phrases into explicit temporal anchors."""

    def __init__(self, time_sense, morph=None):
        self.time_sense = time_sense
        self.morph = morph

    def _lemma(self, token):
        if self.morph:
            try:
                parses = self.morph.parse(token)
                if parses:
                    return parses[0].normal_form
            except Exception:
                pass
        return token.lower()

    def _number(self, token):
        token = token.lower().replace(",", ".")
        if token.replace(".", "", 1).isdigit():
            try:
                return float(token)
            except ValueError:
                return None
        return _NUMBER_WORDS.get(self._lemma(token))

    def _relative_expression_span(self, text):
        """Locate the relative duration phrase using the same morphology as parse()."""
        matches = list(_TOKEN.finditer(str(text or "")))
        tokens = [m.group(0).lower() for m in matches]
        lemmas = [self._lemma(token) for token in tokens]
        for index, lemma in enumerate(lemmas):
            if lemma not in _UNIT_SECONDS and tokens[index] not in ("полчаса", "полминуты"):
                continue
            start_index = index
            if index > 0 and self._number(tokens[index - 1]) is not None:
                start_index = index - 1
            if start_index > 0 and lemmas[start_index - 1] in ("через", "назад", "тому"):
                start_index -= 1
            return matches[start_index].start(), matches[index].end()
        return None

    def schedule_reminder_request(self, text, frame):
        """Convert an explicit 'напомнить' command into a durable reminder.

        The command verb establishes intent; the temporal parser supplies the
        due instant. Ambiguous or non-future time expressions are not scheduled.
        """
        if not frame or getattr(frame, "act", "") != "command":
            return None
        if getattr(frame, "pred", "") != "напомнить":
            return None
        temporal = self.parse(text)
        if not temporal or temporal.get("direction") != "future":
            return None
        span = self._relative_expression_span(text)
        if not span:
            return None
        start, end = span
        remainder = str(text or "")[:start] + " " + str(text or "")[end:]
        command_word = str(getattr(frame, "pred_word", "") or "").strip()
        if command_word:
            remainder = re.sub(
                r"^\\s*" + re.escape(command_word) + r"\\b",
                "", remainder, count=1, flags=re.IGNORECASE,
            )
        description = re.sub(r"^[\\s,.:;—-]+|[\\s,.:;!?—-]+$", "", remainder)
        description = re.sub(r"\\s+", " ", description).strip()
        if not description:
            return None
        return self.time_sense.schedule_reminder(
            description, remind_at=temporal.get("anchor_utc"), source="spoken_reminder"
        )

    def parse(self, text, reference=None):
        """Return a normalized interval/anchor, or None when no clear time is stated.

        Vague terms are intentionally not converted into fabricated exact instants.
        """
        if not text:
            return None
        tokens = [t.lower() for t in _TOKEN.findall(text)]
        lemmas = [self._lemma(t) for t in tokens]
        now_data = self.time_sense.now()
        now = datetime.fromisoformat(now_data["utc"])
        if reference:
            try:
                now = datetime.fromisoformat(reference.replace("Z", "+00:00"))
                if now.tzinfo is None:
                    now = now.replace(tzinfo=timezone.utc)
                now = now.astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass

        # Relative units: number + unit, with direction supplied by a temporal
        # operator. "полчаса" is treated compositionally as half + hour.
        amount = None
        unit_seconds = None
        unit_index = None
        for i, lemma in enumerate(lemmas):
            if lemma in _UNIT_SECONDS:
                unit_seconds = _UNIT_SECONDS[lemma]
                unit_index = i
                if i > 0:
                    amount = self._number(tokens[i - 1])
                elif i == 0 and lemma == "час" and len(tokens) > 1:
                    amount = 1
                break
            if lemma == "полчаса":
                amount, unit_seconds, unit_index = 0.5, 3600, i
                break
            if lemma == "полминуты":
                amount, unit_seconds, unit_index = 0.5, 60, i
                break
        # pymorphy may normalize "полчаса" as "полчас"; preserve common compounds.
        if unit_seconds is None:
            for i, token in enumerate(tokens):
                if token == "полчаса":
                    amount, unit_seconds, unit_index = 0.5, 3600, i
                    break
                if token == "полминуты":
                    amount, unit_seconds, unit_index = 0.5, 60, i
                    break
        if unit_seconds is not None:
            if amount is None:
                amount = 1.0
            seconds = float(amount) * unit_seconds
            past = any(x in lemmas for x in ("назад", "тому"))
            future = any(x in lemmas for x in ("через",))
            if past != future:
                delta = timedelta(seconds=seconds * (-1 if past else 1))
                anchor = now + delta
                return {
                    "kind": "instant", "direction": "past" if past else "future",
                    "seconds": seconds, "anchor_utc": anchor.astimezone(timezone.utc).isoformat(),
                    "reference_utc": now.astimezone(timezone.utc).isoformat(),
                    "precision": "duration", "source_text": text,
                }

        calendar_shifts = {
            "позавчера": -2, "вчера": -1, "сегодня": 0,
            "завтра": 1, "послезавтра": 2,
        }
        # Use the same reference instant as relative-duration parsing; this also
        # keeps replayed/anchored queries internally consistent.
        local_now = now.astimezone()
        for token, shift in calendar_shifts.items():
            if token in tokens:
                local_day = (local_now + timedelta(days=shift)).date()
                local_start = datetime.combine(local_day, datetime.min.time(), tzinfo=local_now.tzinfo)
                local_end = local_start + timedelta(days=1)
                return {
                    "kind": "interval",
                    "direction": "past" if shift < 0 else "future" if shift > 0 else "present",
                    "seconds": abs(shift) * 86400,
                    "anchor_utc": local_start.astimezone(timezone.utc).isoformat(),
                    "interval_end_utc": local_end.astimezone(timezone.utc).isoformat(),
                    "reference_utc": now.isoformat(), "precision": "day", "source_text": text,
                }
        if any(x in tokens for x in ("сейчас", "теперь", "ныне")):
            return {
                "kind": "instant", "direction": "present", "seconds": 0,
                "anchor_utc": now.isoformat(), "reference_utc": now.isoformat(),
                "precision": "moment", "source_text": text,
            }
        return None
