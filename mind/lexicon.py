"""Слова, которыми говорят о действиях, оценках и понимании.

Это не шаблоны фраз: это значения слов, они лежат в памяти как факты
«слово SIGNALS класс» (уровень «словарь») и могут доучиваться. Механизмы
разума спрашивают не «есть ли во фразе слово X», а «есть ли во фразе слово,
которое означает оценку / действие / понимание».
"""
from typing import Iterable, List, Set

from echo_core.causal_graph import normalize

FLAG = "mind_lexicon_v1"
RELATION = "SIGNALS"

WORDS = {
    # действия самой Эхо — о них можно спросить «зачем / почему / как ты …»
    "ACT": ["сказать", "говорить", "ответить", "отвечать", "сделать", "делать", "понять", "узнать",
            "решить", "подумать", "думать", "спросить", "выбрать", "вывести", "запомнить", "посчитать"],
    # оценка ответа собеседником
    "RIGHT": ["правильно", "правильный", "верно", "верный", "правый", "точно", "молодец", "умница", "да"],
    "WRONG": ["неправильно", "неправильный", "неверно", "неверный", "ошибиться", "ошибаться", "ошибка",
              "нет", "неправда"],
    # уверенность
    "CERTAIN": ["уверенный", "уверить", "уверен", "точно"],
    # понимание объяснения и ход объяснения
    "UNDERSTAND": ["понять", "понятно", "понятный", "ясно", "ясный", "дойти"],
    "CONTINUE": ["дальше", "продолжать", "продолжить", "давай", "ещё", "еще", "да", "далее", "рассказать",
                 "рассказывать", "объяснить", "объяснять", "ага", "хорошо", "ок"],
    "STOP": ["хватить", "достаточно", "стоп", "остановиться", "нет"],
}


class Lexicon:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.morph = core._get_morph_safe()
        self._seed()
        self._cache = {}

    def _seed(self):
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key=?", (FLAG,)):
            return
        self.core._current_user_text = "врождённое знание: слова о действиях и оценках"
        for cls, words in WORDS.items():
            for w in words:
                self.core._learn_fact(w, RELATION, cls.lower(), method="innate", confidence=0.9)
        self.core._last_statement = None
        self.db.execute("UPDATE learning_journal SET created=1, updated=1 WHERE method='innate' AND relation=?",
                        (RELATION,))
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, '1')", (FLAG,))

    def lemmas(self, word: str) -> Set[str]:
        w = normalize(word.strip(".,!?;:«»\"'()"))
        out = {w}
        if self.morph and w:
            out |= {p.normal_form for p in self.morph.parse(w)[:4]}
        return out

    def classes(self, word: str) -> Set[str]:
        w = normalize(word)
        if w in self._cache:
            return self._cache[w]
        found = set()
        for lemma in self.lemmas(w):
            for r in self.db.fetchall("SELECT object FROM learning_journal WHERE subject=? AND relation=? "
                                      "AND status='active'", (lemma, RELATION)):
                found.add(r[0].upper())
        self._cache[w] = found
        return found

    def has(self, word: str, cls: str) -> bool:
        return cls in self.classes(word)

    def any_in(self, words: Iterable[str], cls: str) -> List[str]:
        return [w for w in words if self.has(w, cls)]

    def only(self, words: List[str], *classes: str) -> bool:
        """Фраза состоит только из слов этих классов (и частицы «не», «ты», «я»)."""
        filler = {"не", "ты", "я", "а", "ну", "вот", "всё", "все", "так", "это", "меня", "мне", "уж"}
        content = [w for w in words if normalize(w) not in filler]
        return bool(content) and all(self.classes(w) & set(classes) for w in content)
