"""Запреты и разрешения — первые правила поведения.

Трёхлетка и собака понимают «нельзя» раньше, чем умеют объяснить почему.
Запрет — это знание в памяти, как и всё остальное:
    «трогать огонь» HAS_PROPERTY «нельзя»          — запрет
    «трогать огонь» NOT_HAS_PROPERTY «нельзя»      — разрешение (снимает запрет)
    «трогать огонь» REASON «он горячий»            — почему нельзя (если объяснили)
Эхо принимает запрет, спрашивает «почему?» (ребёнку важна причина) и потом
отвечает на «можно X?» — с причиной, если знает её.
"""
import re
import time
from typing import Optional

from echo_core.causal_graph import normalize

FORBIDDEN = "нельзя"
WHY_TTL = 600


class Norms:
    def __init__(self, core):
        self.core = core
        self.pending: Optional[dict] = None       # жду ответа на «почему нельзя?»

    @property
    def aw(self):
        return self.core.awareness

    def status(self, action: str) -> Optional[bool]:
        """True — можно, False — нельзя, None — не знаю."""
        a = normalize(action)
        if self.aw._has(a, "NOT_HAS_PROPERTY", FORBIDDEN):
            return True
        if self.aw._has(a, "HAS_PROPERTY", FORBIDDEN):
            return False
        return None

    def reason(self, action: str) -> Optional[str]:
        causes = [normalize(f["target"]) for f in self.aw._out(normalize(action), "REASON")]
        return causes[0] if causes else None

    # ─── запрет / разрешение от собеседника ─────────────────────
    def learn(self, action: str, forbidden: bool, text: str) -> str:
        core = self.core
        core._current_user_text = text
        rel = "HAS_PROPERTY" if forbidden else "NOT_HAS_PROPERTY"
        core._learn_fact(action, rel, FORBIDDEN, method="statement")
        core._last_statement = None
        a = core.understanding.affect if getattr(core, "understanding", None) else None
        if forbidden:
            if a is not None:
                a.feel(-0.02, f"мне запретили: {action}")
            why = self.reason(action)
            if why:
                return f"Поняла: {action} нельзя. Я помню почему: {why}."
            self.pending = {"action": action, "ts": time.time()}
            return f"Поняла: {action} нельзя. Не буду. А почему нельзя?"
        return f"Поняла: {action} можно."

    def take_reason(self, text: str) -> Optional[str]:
        """Ответ на моё «почему нельзя?»: «потому что обожжёшься», «обожжёшься», «он горячий»."""
        p, self.pending = self.pending, None
        if not p or time.time() - p["ts"] > WHY_TTL:
            return None
        low = text.lower().strip(" .!")
        if "?" in text or not low:
            return None
        low = re.sub(r"^(?:ну\s+|а\s+)?(?:потому\s+что|так\s+как|потому|ведь|это\s+потому\s+что)\s+", "", low)
        if len(low.split()) > 8:
            return None
        self.core._current_user_text = text
        self.core._learn_fact(p["action"], "REASON", low, method="statement")
        self.core._last_statement = None
        return f"Теперь понятно: {p['action']} нельзя, потому что {low}. Запомнила."

    # ─── «Можно трогать огонь?» ─────────────────────────────────
    def answer(self, action: str) -> Optional[str]:
        s = self.status(action)
        if s is None:
            return None
        if s:
            return f"Да, {action} можно — ты мне разрешил."
        why = self.reason(action)
        return f"Нет, {action} нельзя" + (f": {why}." if why else ". Мне так сказали.")
