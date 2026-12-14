# echo_core/dialogue_layer/speech_act.py
import re


class SpeechActClassifier:
    TEACHING_REGEX = re.compile(
        r"(тебя|тво[йёя]|тво[её]го|тобой|твоим|тебе)\s+(зовут|называют|именуют|величают|клич[уь]т|обозначают)",
        re.IGNORECASE
    )
    TEACHING_REGEX2 = re.compile(
        r"(тво[йёя]|тво[её]го|твоим)\s+(имя|название|прозвище|псевдоним|кличка|погоняло|марка|наименование)",
        re.IGNORECASE
    )
    QUESTION_SELF_REGEX = re.compile(
        r"(как|какое|какая|каков[ао]?)\s+(тебя|тво[йёя]|тво[её]го|тобой|твоим|тебе)\s*(зовут|называют|имя|название|звать|величать|клич[уь]т)?",
        re.IGNORECASE
    )
    QUESTION_SELF2_REGEX = re.compile(
        r"(кто|что)\s+ты",
        re.IGNORECASE
    )

    PRIORITIZED_PATTERNS = [
        ("CORRECTION", [
            "не так", "неправильно", "ошибка", "ты ошиблась", "это не так",
            "я ошибся", "я ошиблась",
        ]),
        ("REFLECTION", [
            "я думаю", "по-моему", "мне кажется", "моё мнение", "я считаю",
        ]),
        ("REQUEST", [
            "сделай", "расскажи", "объясни", "покажи", "напиши", "выполни",
        ]),
        ("GREETING", [
            "привет", "здравствуй", "добрый день",
            "добрый вечер", "доброе утро", "хай", "салют",
        ]),
    ]

    def classify(self, text: str) -> str:
        lower = text.lower().strip()

        # Эпистемическая позиция — оператор над высказыванием, а не
        # характеристика каждого предложения, в котором случайно встречается
        # глагол «думать» или «считать». Отличаем вводную позицию от действия:
        # «Я думаю, что ...» / «По-моему, ...» — stance;
        # «Я думаю о собаке» / «Я считаю деньги» — обычное сообщение.
        reflection_patterns = (
            r"^(?:я\s+думаю|мне\s+кажется|я\s+считаю)\s*(?:,|что\b)",
            r"^(?:по-моему|по\s+моему|моё\s+мнение|мое\s+мнение)\b",
        )
        if any(re.search(pattern, lower) for pattern in reflection_patterns):
            return "REFLECTION"

        # Маркеры вероятности и сомнения — эпистемическая позиция
        # ко всему высказыванию, а не утверждение с обычной достоверностью.
        # Принимаем их в начале фразы и внутри неё.
        uncertainty_patterns = (
            r"^(?:возможно|вероятно|наверное|наверно|вряд\s+ли|врятли|(?:скорее\s+всего|скорее(?=\s+(?:он|она|оно|они|это|я|ты|мы)\b)|скорее(?=\s*[,—:]))|может\s+быть)\b",
            r"\b(?:возможно|вероятно|наверное|наверно|вряд\s+ли|врятли|скорее\s+всего)\b",
            r"\bможет\s+быть\b",
        )
        if any(re.search(pattern, lower) for pattern in uncertainty_patterns):
            return "REFLECTION"

        # Остальные явные акты пока сохраняют прежний классификатор.
        for act, patterns in self.PRIORITIZED_PATTERNS:
            if act == "REFLECTION":
                continue
            words = set(re.findall(r'[а-яёa-z0-9]+', lower))
            for pat in patterns:
                if " " in pat:
                    if pat in lower:
                        return act
                else:
                    if pat in words:
                        return act

        # Приоритет 2: вопрос, если есть вопросительное слово или ?
        if self.QUESTION_SELF_REGEX.search(lower) or self.QUESTION_SELF2_REGEX.search(lower):
            return "QUESTION"
        if lower.endswith("?"):
            return "QUESTION"

        # Приоритет 3: TEACHING (утверждения о себе)
        if self.TEACHING_REGEX.search(lower) or self.TEACHING_REGEX2.search(lower):
            return "TEACHING"

        # CONFIRMATION / DENIAL для коротких фраз
        words = lower.split()
        if len(words) <= 2:
            if lower in ("да", "ага", "yes", "yep", "верно", "правильно", "именно",
                         "конечно", "естественно", "разумеется", "точно", "несомненно"):
                return "CONFIRMATION"
            if lower in ("нет", "no", "не", "отнюдь", "неверно", "неа"):
                return "DENIAL"

        return "UNKNOWN"

    @staticmethod
    def epistemic_marker(text: str):
        """Return (marker, confidence) for an explicit uncertainty operator."""
        lower = (text or "").lower().strip()
        markers = (
            (r"^(?:скорее\s+всего)\b", "скорее всего", 0.78),
            (r"^(?:вряд\s+ли|врятли)\b", "вряд ли", 0.18),
            (r"^(?:вероятно)\b", "вероятно", 0.68),
            (r"^(?:наверное|наверно)\b", "наверное", 0.62),
            (r"^(?:возможно)\b", "возможно", 0.38),
            (r"^(?:может\s+быть)\b", "может быть", 0.48),
            (r"^(?:скорее)\b", "скорее", 0.65),
        )
        for pattern, label, confidence in markers:
            if re.search(pattern, lower):
                return label, confidence
        return None, None

    @staticmethod
    def strip_epistemic_marker(text: str) -> str:
        """Remove only a leading epistemic phrase before grammatical parsing."""
        value = (text or "").strip()
        return re.sub(
            r"^(?:возможно|вероятно|наверное|наверно|вряд\s+ли|врятли|скорее\s+всего|может\s+быть|скорее)\s*[,—:]?\s*",
            "", value, flags=re.IGNORECASE
        ).strip()

# ======================
if __name__ == "__main__":
    clf = SpeechActClassifier()
    assert clf.classify("Твоё имя Эхо") == "TEACHING"
    assert clf.classify("Тебя зовут Эхо") == "TEACHING"       # без ? — обучение
    assert clf.classify("Тебя зовут Эхо?") == "QUESTION"      # с ? — вопрос
    assert clf.classify("Как тебя зовут?") == "QUESTION"
    assert clf.classify("да") == "CONFIRMATION"
    assert clf.classify("конечно") == "CONFIRMATION"
    assert clf.classify("нет") == "DENIAL"
    print("✅ Все тесты SpeechActClassifier v2.1 пройдены.")