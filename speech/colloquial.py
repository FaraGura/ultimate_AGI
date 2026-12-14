"""Контекстное распознавание разговорных форм русского языка.

Нормализация применяется только к копии текста для синтаксического разбора.
Оригинальная реплика сохраняется для контекста, памяти и происхождения знания.
"""
import re


class ColloquialSpeech:
    # Только достаточно устойчивые разговорные варианты. Не заменяем
    # похожие подстроки и не пытаемся исправлять весь нестандартный текст.
    WORD_FORMS = {
        "щас": "сейчас",
        "ща": "сейчас",
        "чё": "что",
        "чо": "что",
        "че": "что",
        "ничё": "ничего",
        "ничо": "ничего",
        "спс": "спасибо",
        "пж": "пожалуйста",
        "плиз": "пожалуйста",
        "прив": "привет",
        "норм": "нормально",
    }

    INTERJECTIONS = {
        "ого": "удивление",
        "ого-го": "удивление",
        "ничёси": "удивление",
        "ничего себе": "удивление",
        "вот это да": "удивление",
        "вау": "восторг",
        "ух ты": "восторг",
        "круто": "восторг",
        "класс": "восторг",
        "фу": "отвращение",
        "бе": "отвращение",
        "эх": "разочарование",
        "увы": "разочарование",
    }

    _WORD_RE = re.compile(r"(?<![А-Яа-яЁё])([А-Яа-яЁё]+)(?![А-Яа-яЁё])")

    def normalize(self, text: str) -> str:
        value = text or ""

        def replace(match):
            word = match.group(1)
            replacement = self.WORD_FORMS.get(word.casefold())
            if not replacement:
                return word
            if word.isupper():
                return replacement.upper()
            if word[:1].isupper():
                return replacement.capitalize()
            return replacement

        return self._WORD_RE.sub(replace, value)

    def interjection(self, phrase: str):
        """Короткая самостоятельная эмоциональная реакция, не факт о мире."""
        key = re.sub(r"[!?.,…]+$", "", (phrase or "").casefold().strip())
        key = re.sub(r"\s+", " ", key)
        return self.INTERJECTIONS.get(key)
