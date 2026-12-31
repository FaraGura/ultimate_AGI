"""Что происходит сейчас — и что из этого следует.

Правило «если идёт дождь, то земля мокрая» лежит в памяти как причина
(дождь CAUSES «земля мокрый»). Но знать правило мало: надо заметить, что
условие выполнилось («Идёт дождь»), и сделать вывод самой — «значит, земля
мокрая», — а потом ответить на «Земля мокрая?» по этому выводу.

Текущая обстановка живёт в рабочей памяти (на время разговора): это не знание
о мире навсегда, а то, что верно сейчас.
"""
import time
from typing import Dict, List, Optional, Tuple

TTL = 3 * 3600          # «идёт дождь» верно часа три, не навсегда


class Situation:
    def __init__(self, mind):
        self.mind = mind
        self.now: Dict[str, Tuple[str, float]] = {}        # событие → (как сказали, когда)
        self.derived: Dict[str, Tuple[str, float]] = {}    # следствие → (из какого события, когда)

    @property
    def u(self):
        return self.mind.u

    def _fresh(self, ts: float) -> bool:
        return time.time() - ts < TTL

    # ─── «Идёт дождь» — условие выполнилось ─────────────────────
    def observe(self, f, text: str) -> Optional[str]:
        if f is None or f.act != "statement" or f.subj is None or f.subj.kind != "thing" or f.neg:
            return None
        if f.pred_pos != "VERB" or f.tense not in ("pres", "") or f.obj is not None or f.adj or f.sub:
            return None              # «вода замерзает от холода» — это правило, а не «сейчас»
        u = self.u
        cause = f.subj.lemma
        effects = self._effects(cause, f.pred)
        if not effects:
            return None
        now = time.time()
        self.now[cause] = (text.strip().rstrip(".!"), now)
        said = []
        for eff in effects:
            self.derived[eff] = (cause, now)
            said.append(u.render(eff))
        self.mind.note("situation", [{"s": cause, "rel": "CAUSES", "o": effects[0], "verdict": True,
                                      "path": [cause]}])
        return f"Поняла: {text.strip().rstrip('.!').lower()}. Значит, {u._join(said)}."

    def _effects(self, cause: str, verb: str) -> List[str]:
        u = self.u
        out = list(u._effects_of(cause))
        key = u.event_key(f"{cause} {verb}")
        if key != cause:
            out += [e for e in u._effects_of(key) if e not in out]
        if not out:          # «идёт ливень»: ливень — это дождь, значит, всё, что бывает от дождя
            for parent, _ in self.mind.core.awareness.ancestors(cause)[:3]:
                out += [e for e in u._effects_of(parent) if e not in out]
        # «земля мокнет» и «земля мокрая» — об одном: беру последнее выученное
        by_head = {}
        for e in out:
            by_head[e.split()[0]] = e
        return list(by_head.values())

    # ─── «Земля мокрая?» — по выводу из обстановки ──────────────
    def check(self, f, text: str) -> Optional[str]:
        if f is None or f.act != "question" or f.wh != "ли" or not self.derived:
            return None
        u = self.u
        key = u.event_key(text.rstrip("?"))
        for eff, (cause, ts) in self.derived.items():
            if not self._fresh(ts):
                continue
            if key == eff or (set(key.split()) == set(eff.split())):
                said = self.now.get(cause, (cause, 0))[0].lower()
                self.mind.note("situation", [{"s": cause, "rel": "CAUSES", "o": eff, "verdict": True,
                                              "path": [cause]}])
                yes = not f.neg
                return (f"{'Да' if yes else 'Нет'}: {u.render(eff)}. Ты сказал, что {said}, "
                        f"а {u._say_cause(cause, eff)}.")
        return None
