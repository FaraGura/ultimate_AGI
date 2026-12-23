"""Понимание своих действий: что я сделала, зачем и как.

Каждый ответ Эхо — действие. Механизмы, которые его построили, отмечаются
по ходу (note), а в конце хода разум записывает действие в журнал:
  что (intent)      — ответила, запомнила, спросила, посочувствовала, объяснила…
  зачем (goal)      — цель, ради которой это делается
  как (mechanism)   — каким механизмом построен ответ и на что он опирался (claims)
  режим (mode)      — сразу (fast) или подумав (deliberate), и мысли внутреннего диалога
  уверенность, ожидание реакции и что было на самом деле (outcome)
По этому журналу Эхо отвечает на «зачем ты это сказала?», «как ты это поняла?».
"""
import json
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# что за действие → (что я сделала, зачем)
INTENTS: Dict[str, tuple] = {
    "answer": ("ответила на твой вопрос", "Ты спросил, и я хотела, чтобы у тебя был ответ."),
    "learn": ("запомнила то, что ты рассказал", "Чтобы запомнить новое и потом этим пользоваться."),
    "ask": ("задала вопрос", "Чтобы узнать то, чего я не знаю."),
    "react": ("ответила на твои слова", "Чтобы поддержать разговор — так принято."),
    "support": ("отозвалась на то, как ты себя чувствуешь", "Потому что мне не всё равно, как тебе."),
    "admit": ("честно сказала, что не знаю", "Чтобы не выдумывать: неправда хуже, чем «не знаю»."),
    "explain": ("стала объяснять по частям", "Чтобы ты понял тему: по частям понятнее, чем всё сразу."),
    "reflect": ("рассказала о том, что я делала", "Потому что ты спросил о моих действиях."),
}

# механизм → (какое это действие, как я это делаю)
MECHANISMS: Dict[str, tuple] = {
    "fact_lookup": ("answer", "нашла это в памяти — мне это говорили прямо"),
    "inheritance": ("answer", "вывела по цепочке понятий"),
    "reverse_lookup": ("answer", "перебрала в памяти всех, про кого это известно"),
    "relation": ("answer", "посмотрела, что я знаю о том, кто что любит и что у кого есть"),
    "describe": ("answer", "собрала всё, что знаю об этом"),
    "self_state": ("answer", "посмотрела на своё состояние — настроение и силы"),
    "feeling": ("answer", "сверила это со своими чувствами"),
    "causal": ("answer", "нашла причину в причинно-следственных связях"),
    "prediction": ("answer", "проследила, к чему это приведёт, по причинам и следствиям"),
    "procedure": ("answer", "вспомнила навык — по шагам, как это делать"),
    "episode": ("answer", "вспомнила, что было, — эпизоды из памяти"),
    "people": ("answer", "вспомнила всех людей, с кем говорила"),
    "metamemory": ("answer", "заглянула в журнал своей памяти"),
    "induction": ("answer", "предположила связь по нескольким похожим фактам"),
    "learning": ("learn", "разобрала фразу на смысл и сохранила как знание"),
    "causal_learning": ("learn", "поняла из фразы, что от чего бывает"),
    "event": ("learn", "запомнила, что произошло, — как эпизод"),
    "appraisal": ("support", "оценила, хорошее это состояние или плохое"),
    "identity": ("learn", "поняла, кто со мной говорит"),
    "social": ("react", "ответила так, как принято отвечать на такие слова"),
    "pending_fill": ("learn", "поняла, что это ответ на мой вопрос"),
    "dialogue": ("learn", "продолжила начатый разговор"),
    "ask_unknown": ("ask", "заметила незнакомое слово"),
    "admit": ("admit", "поискала в памяти и ничего подходящего не нашла"),
    "plan": ("explain", "составила план объяснения и иду по нему"),
    "feedback": ("learn", "приняла твою оценку моего ответа"),
    "reflection": ("reflect", "вспомнила, что я делала и почему"),
    "core": ("answer", "ответила обычным путём"),
}


@dataclass
class Step:
    mechanism: str
    claims: List[Dict] = field(default_factory=list)
    detail: str = ""


@dataclass
class Action:
    user_text: str
    reply: str = ""
    person: str = ""
    steps: List[Step] = field(default_factory=list)
    mode: str = "fast"                 # fast — сразу, deliberate — подумав
    confidence: float = 1.0
    decision: Dict = field(default_factory=dict)
    thoughts: List[str] = field(default_factory=list)
    outcome: str = "pending"           # pending / unresolved / ok / confirmed / corrected
    id: Optional[int] = None
    turn_id: Optional[str] = None
    ts: float = field(default_factory=time.time)

    @property
    def primary(self) -> Optional[Step]:
        with_claims = [s for s in self.steps if s.claims]
        if with_claims:
            return with_claims[-1]
        meaningful = [s for s in self.steps if s.mechanism not in ("social",)]
        return (meaningful or self.steps or [None])[-1]

    @property
    def mechanism(self) -> str:
        p = self.primary
        return p.mechanism if p else "core"

    @property
    def intent(self) -> str:
        return MECHANISMS.get(self.mechanism, ("answer", ""))[0]

    @property
    def claims(self) -> List[Dict]:
        return [c for s in self.steps for c in s.claims]

    @property
    def makes_claims(self) -> bool:
        return bool(self.claims)


class ActionLog:
    def __init__(self, db):
        self.db = db
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS mind_actions (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   ts REAL, person TEXT, user_text TEXT, reply TEXT,
                   intent TEXT, mechanism TEXT, steps TEXT, mode TEXT,
                   confidence REAL, decision TEXT, thoughts TEXT, outcome TEXT,
                   turn_id TEXT)""")
        try:
            self.db.execute("ALTER TABLE mind_actions ADD COLUMN turn_id TEXT")
        except Exception:
            pass
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_mind_actions_turn "
            "ON mind_actions(turn_id) WHERE turn_id IS NOT NULL AND turn_id<>''"
        )

    def save(self, a: Action) -> int:
        steps = json.dumps([{"mechanism": s.mechanism, "claims": s.claims, "detail": s.detail} for s in a.steps],
                           ensure_ascii=False)
        args = (a.ts, a.person, a.user_text, a.reply, a.intent, a.mechanism, steps, a.mode, a.confidence,
                json.dumps(a.decision, ensure_ascii=False), json.dumps(a.thoughts, ensure_ascii=False), a.outcome)
        if a.id is None and a.turn_id:
            existing = self.db.fetchone(
                "SELECT id FROM mind_actions WHERE turn_id=? LIMIT 1", (str(a.turn_id),)
            )
            if existing:
                a.id = int(existing[0])
        if a.id is None:
            self.db.execute("INSERT INTO mind_actions (ts, person, user_text, reply, intent, mechanism, steps, mode, "
                            "confidence, decision, thoughts, outcome, turn_id) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", args + (a.turn_id,))
            a.id = self.db.fetchone("SELECT MAX(id) FROM mind_actions")[0]
        else:
            self.db.execute("UPDATE mind_actions SET ts=?, person=?, user_text=?, reply=?, intent=?, mechanism=?, "
                            "steps=?, mode=?, confidence=?, decision=?, thoughts=?, outcome=?, turn_id=? WHERE id=?",
                            args + (a.turn_id, a.id))
        return a.id

    def last(self, skip_reflection: bool = True) -> Optional[Action]:
        rows = self.db.fetchall("SELECT id, ts, person, user_text, reply, steps, mode, confidence, decision, "
                                "thoughts, outcome, mechanism, turn_id FROM mind_actions ORDER BY id DESC LIMIT 10")
        for r in rows:
            if skip_reflection and r[11] == "reflection":
                continue
            steps = [Step(s["mechanism"], s.get("claims") or [], s.get("detail", "")) for s in json.loads(r[5] or "[]")]
            return Action(user_text=r[3], reply=r[4], person=r[2], steps=steps, mode=r[6], confidence=r[7],
                          decision=json.loads(r[8] or "{}"), thoughts=json.loads(r[9] or "[]"), outcome=r[10],
                          id=r[0], ts=r[1], turn_id=r[12])
        return None

    def count(self) -> int:
        return self.db.fetchone("SELECT COUNT(*) FROM mind_actions")[0]
