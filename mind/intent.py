"""Понимание собеседника: чего он хочет своей репликой (прагматика).

Трёхлетка и собака плохо говорят, но хорошо понимают, ЧЕГО от них хотят:
зовут, хвалят, ругают, запрещают, просят, спрашивают, жалуются. Слова при
этом могут быть незнакомыми — намерение читается по форме высказывания
(вопрос / просьба / утверждение), по тому, о ком оно (обо мне, о себе, о
мире), по жесту и по словам-сигналам («нельзя», «можно»).

Намерение не храним как шаблон фразы: оно выводится из разбора (speech.frames),
жеста (understanding._social) и реакции на мой прошлый ответ (Mind.perceive).
"""
from dataclasses import dataclass
from typing import List, Optional

PROHIBIT_WORDS = {"нельзя", "запрещено", "запрещается"}
PERMIT_WORDS = {"можно", "разрешено", "разрешается"}
DONT_WORDS = {"надо", "нужно", "смей", "смейте", "стоит"}       # «не надо …», «не смей …»

GESTURES = {
    "приветствие": ("greet", "поздороваться со мной"),
    "прощание": ("bye", "попрощаться"),
    "благодарность": ("thank", "поблагодарить меня"),
    "извинение": ("apologize", "извиниться"),
    "похвала": ("praise", "похвалить меня"),
    "оскорбление": ("insult", "задеть меня"),
}
# мне → тебе: пересказ просьбы от моего лица
SWAP = {"мне": "тебе", "меня": "тебя", "мной": "тобой", "мой": "твой", "моя": "твоя", "моё": "твоё",
        "мое": "твоё", "мои": "твои", "мою": "твою", "моего": "твоего", "моей": "твоей",
        "тебе": "мне", "тебя": "меня", "твой": "мой", "твоя": "моя", "твою": "мою"}


@dataclass
class Intent:
    label: str                 # greet / ask / check / ask_self / request / prohibit / teach / …
    text: str                  # словами, как продолжение «ты хотел …»
    wants: str = ""            # если просил меня что-то сделать: «чтобы я принесла мяч»
    action: str = ""           # действие запрета/разрешения: «трогать огонь»
    about: str = ""            # о ком/о чём: self / speaker / тема


class IntentReader:
    def __init__(self, core):
        self.core = core

    @property
    def r(self):
        return self.core.understanding.sem.r

    # ─── действие из разбора: «трогать огонь», «гладить кошку» ──
    def action_phrase(self, f) -> str:
        verb = f.xcomp or (f.pred if f.pred_pos in ("VERB", "INFN") else "")
        if not verb:
            return ""
        thing = next((x for x in (f.obj, f.subj) if x is not None and x.kind == "thing"), None)
        if thing is None:
            return verb
        noun = self.r.noun(thing.lemma, "accs", thing.number == "plur")
        return f"{verb} {noun}"

    def _request_text(self, f, words: List[str]) -> str:
        """«Принеси мне мяч» → «чтобы я принесла тебе мяч»."""
        verb = f.pred
        if not verb:
            return ""
        past = self.r.verb(verb, tense="past", gender="femn")
        rest, seen_verb = [], False
        for w in words:
            if not seen_verb:
                p = self.core._get_morph_safe().parse(w)[0] if self.core._get_morph_safe() else None
                if p is not None and p.normal_form == verb:
                    seen_verb = True
                continue
            rest.append(SWAP.get(w, w))
        return ("чтобы я " + ("не " if f.neg else "") + past + (" " + " ".join(rest) if rest else "")).strip()

    # ─── главное ────────────────────────────────────────────────
    def read(self, f, text: str, gestures: Optional[List[str]] = None, asked: bool = False,
             feedback: str = "") -> Intent:
        words = [w for w in (f.words if f is not None else []) if w.isalpha()]
        quoted = text.strip()
        if feedback == "corrected":
            return Intent("correct", "поправить мою ошибку")
        if feedback == "confirmed":
            return Intent("confirm", "подтвердить, что я ответила верно")
        if feedback in ("next", "not_understood", "finished", "stopped", "resumed"):
            if feedback == "not_understood":
                return Intent("confused", "сказать, что моё объяснение непонятно")
            if feedback == "stopped":
                return Intent("stop", "чтобы я перестала рассказывать", wants="чтобы я остановилась")
            return Intent("follow", "чтобы я рассказывала дальше")
        for g in gestures or []:
            if g in GESTURES and len(words) <= 5:
                label, desc = GESTURES[g]
                return Intent(label, desc)
        if f is None:
            return Intent("chat", "поговорить со мной")

        # запрет и разрешение: «нельзя трогать огонь», «не трогай провода», «можно гладить кошку»
        ws = set(words)
        if f.act != "question":
            if ws & PROHIBIT_WORDS or (f.act == "command" and f.neg) or ("не" in ws and ws & DONT_WORDS):
                act = self.action_phrase(f)
                return Intent("prohibit", f"предупредить меня, что {act} нельзя" if act else "что-то мне запретить",
                              action=act)
            if ws & PERMIT_WORDS:
                act = self.action_phrase(f)
                return Intent("permit", f"разрешить: {act} можно" if act else "что-то мне разрешить", action=act)

        subj = f.subj.kind if f.subj is not None else ""
        exp = f.experiencer.kind if f.experiencer is not None else ""
        about = f.adj.get("about")
        about_kind = about.kind if about is not None else ""

        if f.act == "command":
            wants = self._request_text(f, words)
            return Intent("request", f"попросить меня: «{quoted}»", wants=wants)

        if f.act == "question":
            if ws & {"мы", "нами", "нас"}:
                return Intent("ask_us", "проверить, помню ли я, о чём мы говорили", about="us")
            if subj == "self" or about_kind == "self" or "ты" in ws or "тебя" in ws:
                return Intent("ask_self", "узнать что-то обо мне", about="self")
            if subj == "speaker" and f.pred in ("сказать", "спросить", "говорить", "спрашивать", "хотеть", "делать"):
                return Intent("ask_mind", "проверить, понимаю ли я, чего ты хочешь", about="speaker")
            if subj == "speaker" or about_kind == "speaker" or exp == "speaker":
                return Intent("ask_speaker", "проверить, что я помню о тебе", about="speaker")
            if f.wh == "почему":
                return Intent("ask_why", f"узнать причину: «{quoted}»")
            if f.wh == "ли":
                return Intent("check", f"узнать, так ли это: «{quoted}»")
            return Intent("ask", f"узнать: «{quoted}»")

        if asked:
            return Intent("answer_me", "ответить на мой вопрос")
        if exp == "speaker" or (subj == "speaker" and f.pred_pos in ("STATE", "ADJS", "ADJF")):
            return Intent("share_feeling", "рассказать, как ты себя чувствуешь", about="speaker")
        if subj == "speaker" or (f.subj is not None and f.subj.owner == "speaker"):
            return Intent("tell_self", "рассказать мне о себе", about="speaker")
        if subj == "self":
            return Intent("tell_me", "сказать мне что-то обо мне", about="self")
        return Intent("teach", "научить меня новому")


# Намерения, при которых реплика — точно не объяснение слова, о котором я спросила
NOT_AN_EXPLANATION = {"prohibit", "permit", "request", "ask", "ask_self", "ask_speaker", "ask_why", "check",
                      "share_feeling", "tell_self", "greet", "bye", "thank", "praise", "insult", "apologize"}
