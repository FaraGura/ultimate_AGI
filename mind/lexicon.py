"""Вспомогательная память языковых категорий для механизмов диалога.

Категории хранятся отдельно от знаний о внешнем мире. Морфологический
анализатор определяет грамматические роли слов; эта память пока сохраняет
ограниченные семантические категории, необходимые старому планировщику и
оценке обратной связи. Это переходный слой, а не полноценное понимание речи.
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
        # Языковые категории хранятся отдельно от знаний о внешнем мире.
        self.db.execute("""CREATE TABLE IF NOT EXISTS mind_lexicon (
                               word TEXT NOT NULL,
                               category TEXT NOT NULL,
                               source TEXT NOT NULL DEFAULT 'innate',
                               status TEXT NOT NULL DEFAULT 'active',
                               PRIMARY KEY (word, category)
                           )""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_mind_lexicon_word "
                        "ON mind_lexicon(word, status)")

        # Однократно переносим прежние SIGNALS-записи, чтобы не потерять
        # уже существовавшие категории и пользовательские изменения.
        self.db.execute("""INSERT OR IGNORE INTO mind_lexicon (word, category, source, status)
                           SELECT subject, UPPER(object), method, status
                           FROM learning_journal
                           WHERE relation=? AND subject IS NOT NULL AND object IS NOT NULL""",
                        (RELATION,))

        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key=?", (FLAG,)):
            return

        # Начальные языковые категории — в отдельном хранилище, не в базе фактов.
        for cls, words in WORDS.items():
            for word in words:
                self.db.execute(
                    "INSERT OR IGNORE INTO mind_lexicon (word, category, source, status) "
                    "VALUES (?, ?, 'innate', 'active')",
                    (normalize(word), cls,))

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
            for r in self.db.fetchall(
                "SELECT category FROM mind_lexicon WHERE word=? AND status='active'",
                (lemma,)
            ):
                found.add(r[0].upper())
        self._cache[w] = found
        return found

    def has(self, word: str, cls: str) -> bool:
        return cls in self.classes(word)

    def any_in(self, words: Iterable[str], cls: str) -> List[str]:
        return [w for w in words if self.has(w, cls)]

    def _is_function_word(self, word: str) -> bool:
        """Определяет служебность по морфологическому разбору, а не по списку форм."""
        if not self.morph:
            return False
        try:
            parses = self.morph.parse(normalize(word))
        except Exception:
            return False
        if not parses:
            return False
        function_pos = {"PREP", "CONJ", "PRCL", "NPRO", "INTJ"}
        return all(str(p.tag.POS or "") in function_pos for p in parses[:4])

    def only(self, words: List[str], *classes: str) -> bool:
        """Проверяет, что смысловые слова фразы принадлежат заданным категориям.

        Служебные части речи определяются морфологически. Слово с собственной
        категорией всегда учитывается, даже если оно может быть частицей или
        местоимением («да», «нет» и т. п.).
        """
        accepted = set(classes)
        content = []
        for word in words:
            word_classes = self.classes(word)
            if word_classes & accepted:
                content.append(word)
            elif not self._is_function_word(word):
                content.append(word)
        return bool(content) and all(self.classes(word) & accepted for word in content)
