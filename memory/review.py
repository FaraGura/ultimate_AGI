# echo_core/memory_review.py
"""
MemoryReview — «уборка» и «осмысление» памяти Эхо (кнопки Консолидация, Обобщения, Сон).

1. clean_junk(): убирает мусорные связи, которые оставляла старая консолидация
   («слово —enables→ [dul] я запомнила: …») и старое формирование концептов
   («существо(…)», «категория(…)», петли «X имеет X»).
2. review(): проверка памяти — что ждёт подтверждения человека, какие запреты от
   ИИ-учителя стоит перепроверить (маленькие модели часто ошибаются именно в них).
3. generalize(): индукция. Если у нескольких членов одной категории есть общее
   свойство/умение, а исключений нет — Эхо спрашивает человека, правило ли это.
   Ответ «да» превращает наблюдение в общее правило (метод induction),
   ответ «нет» запоминается, чтобы не спрашивать снова.
4. sleep(): снимок выученного + уборка + проверка + одно обобщение.
"""
import json
from typing import Dict, List, Optional

from echo_core.causal_graph import normalize

GEN_RELATIONS = ("CAN_DO", "HAS_PROPERTY")
REJECTED_KEY = "generalize_rejected"

JUNK_SQL = [
    # старая «консолидация»: целевой узел — кусок ответа Эхо с меткой
    "DELETE FROM causal_edges WHERE relation_type='enables' AND target_concept LIKE '[%'",
    # старое «формирование концептов»
    "DELETE FROM causal_edges WHERE target_concept LIKE 'существо(%' OR source_concept LIKE 'существо(%'",
    "DELETE FROM causal_edges WHERE target_concept LIKE 'категория(%' OR source_concept LIKE 'категория(%'",
    "DELETE FROM causal_edges WHERE source_concept=target_concept AND relation_type IN ('HAS_PROPERTY','IS_A')",
    # «могут [dul] …» в любых отношениях
    "DELETE FROM causal_edges WHERE target_concept LIKE '[dul]%' OR target_concept LIKE '[вывод]%' "
    "OR target_concept LIKE '[память]%' OR target_concept LIKE '[stable]%'",
]


class MemoryReview:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.aw = core.awareness
        self.pending: Optional[Dict] = None

    # ─── 1. Уборка ───────────────────────────────────────────────
    def clean_junk(self) -> int:
        before = (self.db.fetchone("SELECT COUNT(*) FROM causal_edges") or [0])[0]
        for sql in JUNK_SQL:
            try:
                self.db.execute(sql)
            except Exception as e:
                self.core.logger.error(f"[Review] уборка: {e}")
        after = (self.db.fetchone("SELECT COUNT(*) FROM causal_edges") or [0])[0]
        return max(0, before - after)

    # ─── 2. Проверка ─────────────────────────────────────────────
    def _ai_unconfirmed(self) -> List[tuple]:
        return self.db.fetchall(
            "SELECT subject, relation, object FROM learning_journal "
            "WHERE method='ai_teacher' AND status='active' ORDER BY created DESC")

    def review(self, junk: Optional[int] = None) -> str:
        # Просмотр памяти не должен незаметно удалять связи из рабочей БД.
        # Очистка остаётся отдельной явной операцией через clean_junk().
        cleanup_count = max(0, int(junk or 0))
        total = (self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active'") or [0])[0]
        ai = self._ai_unconfirmed()
        parts = [f"Перебрала память: {total} активных фактов."]
        if ai:
            parts.append(f"Из них со слов ИИ-учителя и ещё не подтверждено тобой: {len(ai)}.")
            negatives = [r for r in ai if r[1].startswith("NOT_")]
            if negatives:
                shown = "; ".join(self.core._fact_to_text({"source": s, "relation": r, "target": o})
                                  for s, r, o in negatives[:6])
                parts.append("Запреты от ИИ-учителя стоит проверить — маленькие модели в них часто ошибаются: "
                             f"{shown}. Если что-то неверно, напиши, как правильно (например: «Птица может ходить»).")
        parts.append(
            f"Убрала мусорных связей: {cleanup_count}."
            if cleanup_count else "Автоматическую очистку связей не выполняла."
        )
        return " ".join(parts)

    # ─── 3. Обобщение (индукция) ─────────────────────────────────
    def _rejected(self) -> set:
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (REJECTED_KEY,))
        try:
            return set(json.loads(row[0])) if row else set()
        except Exception:
            return set()

    def _reject(self, key: str):
        keys = self._rejected() | {key}
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                        (REJECTED_KEY, json.dumps(sorted(keys), ensure_ascii=False)))

    def _categories(self) -> List[str]:
        rows = self.db.fetchall(
            "SELECT object, COUNT(DISTINCT subject) n FROM learning_journal "
            "WHERE relation='IS_A' AND status='active' GROUP BY object HAVING n >= 2 ORDER BY n DESC")
        return [normalize(r[0]) for r in rows]

    def find_generalizations(self, limit: int = 5) -> List[Dict]:
        rejected = self._rejected()
        found = []
        for cat in self._categories():
            members = []
            for f in self.aw._in(cat, "IS_A"):
                m = normalize(f["source"])
                if m != cat and m not in members:
                    members.append(m)
            # Примеры должны быть независимыми: «человек — животное — живое существо» — это одна
            # цепочка, а не три подтверждения. Оставляем только самых общих членов категории.
            anc = {m: {a for a, _ in self.aw.ancestors(m)} for m in members}
            members = [m for m in members
                       if not any(o != m and (o in anc[m] or self.core._same_lemma(o, m)) for o in members)
                       and not any(w == cat or self.core._same_lemma(w, cat) for w in m.split())]
            if len(members) < 2:
                continue
            candidates = {}
            for m in members:
                for rel in GEN_RELATIONS:
                    for f in self.aw._out(m, rel):
                        obj = normalize(f["target"])
                        if obj and obj != cat:
                            candidates.setdefault((rel, self.aw._lemma_key(obj)), (rel, obj))
            for rel, obj in candidates.values():
                key = f"{cat}|{rel}|{obj}"
                if key in rejected:
                    continue
                if self.aw.judge(cat, rel, obj)[0] is not None:
                    continue  # категория уже это знает (или запрет)
                yes, no = [], []
                for m in members:
                    verdict = self.aw.judge(m, rel, obj)[0]
                    if verdict is True:
                        yes.append(m)
                    elif verdict is False:
                        no.append(m)
                if no or len(yes) < 2 or len(yes) / len(members) < 0.66:
                    continue
                found.append({"category": cat, "relation": rel, "object": obj, "members": yes,
                              "known": len(members), "key": key})
        found.sort(key=lambda h: (len(h["members"]) / h["known"], len(h["members"])), reverse=True)
        return found[:limit]

    def _trait(self, rel: str, obj: str) -> str:
        if rel == "CAN_DO":
            return f"могут {obj}"
        text = self.core._fact_to_text({"source": "они", "relation": rel, "target": obj})
        return text.split(" — ", 1)[1] if " — " in text else f"имеют свойство «{obj}»"

    def _ask(self, h: Dict) -> str:
        cat, rel, obj, yes, n = h["category"], h["relation"], h["object"], h["members"], h["known"]
        names = ", ".join(yes[:-1]) + " и " + yes[-1] if len(yes) > 1 else yes[0]
        rule = self.core._fact_to_text({"source": cat, "relation": rel, "target": obj})
        if len(yes) == n:
            seen = f"Все известные мне {self.aw._form(cat, 'plur', 'nomn')} ({names}) {self._trait(rel, obj)}."
        else:
            seen = (f"Из {n} известных мне {self.aw._form(cat, 'plur', 'gent')} {len(yes)} ({names}) "
                    f"{self._trait(rel, obj)}, и исключений я не знаю.")
        return (f"Я заметила закономерность. {seen} Можно ли сказать в общем, что {rule}? "
                "Ответь «да» или «нет».")

    def generalize(self) -> Optional[str]:
        hyps = self.find_generalizations(limit=1)
        if not hyps:
            self.pending = None
            return None
        self.pending = hyps[0]
        return self._ask(hyps[0])

    def handle_answer(self, text: str, positive: set, negative: set) -> Optional[str]:
        """Ответ на вопрос-обобщение. Любая другая реплика снимает вопрос."""
        h, self.pending = self.pending, None
        if not h:
            return None
        t = text.lower().strip().rstrip(".!,;:")
        if t in positive:
            names = ", ".join(h["members"])
            self.core._current_user_text = f"обобщение по примерам ({names}) — подтверждено человеком"
            fact = self.core._learn_fact(h["category"], h["relation"], h["object"], method="induction")
            if not fact:
                return "[DUL] Не получилось сохранить это правило — что-то пошло не так."
            rule = self.core._fact_to_text(fact)
            return (f"[DUL] Запомнила общее правило: {rule}. Это мой собственный вывод из примеров "
                    f"({names}), который ты подтвердил(а). Теперь я применю его и к новым {self.aw._form(h['category'], 'plur', 'datv')}.")
        if t in negative:
            self._reject(h["key"])
            return ("[DUL] Поняла: это совпадение у тех, кого я знаю, а не общее правило. "
                    "Больше не буду это предлагать.")
        return None

    # ─── 4. Сон ──────────────────────────────────────────────────
    def sleep(self) -> str:
        parts = []
        guard = getattr(self.core, "guard", None)
        if guard:
            try:
                path = guard.snapshot_learned(reason="sleep")
                if path:
                    parts.append("Сохранила снимок всего выученного.")
                guard.backup_if_due()
            except Exception as e:
                self.core.logger.error(f"[Review] снимок во сне: {e}")
        parts.append(self.review())

        # Отдельный этап внутреннего разбора опыта: статистика решений уже
        # накоплена онлайн, а во сне Эхо сопоставляет подтверждения и поправки.
        # Результаты остаются кандидатами и не меняют характер или правила ответа.
        self_model = getattr(self.core, "self_model", None)
        if self_model is not None:
            try:
                integrity = self_model.verify_life_history()
                if integrity.get("available") and integrity.get("integrity_ok"):
                    parts.append(
                        "Проверила защищённую историю жизни: "
                        f"{integrity.get('verified', 0)} исходных эпизодов целы."
                    )
                elif integrity.get("available"):
                    damaged = integrity.get("damaged_episode_keys") or []
                    self.core.logger.error(
                        "[Review] обнаружено повреждение защищённой автобиографической памяти: "
                        + ", ".join(map(str, damaged[:5]))
                    )
                    parts.append(
                        "Обнаружила повреждение части исходной истории жизни; "
                        "не исправляю и не перезаписываю её автоматически."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] проверка истории жизни: {e}")

        if self_model is not None:
            try:
                reflections = self_model.reflect_on_decision_patterns()
                for item in reflections:
                    parts.append(
                        "Осмыслила повторяющийся опыт "
                        f"({item['intent']} / {item['mechanism']} / {item['mode']}): "
                        f"{item['interpretation']} Это предварительное наблюдение, "
                        "а не постоянное свойство."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] внутреннее осмысление: {e}")

        if self_model is not None:
            try:
                behavioral_reflections = self_model.reflect_on_self_history()
                if behavioral_reflections:
                    parts.append(
                        "Сопоставила повторяющиеся способы собственных действий: "
                        f"сформировано {len(behavioral_reflections)} предварительных кандидатов. "
                        "Сохранила подтверждающие и альтернативные эпизоды; "
                        "это ещё не установленные черты личности."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] анализ собственного поведенческого опыта: {e}")

        if self_model is not None:
            try:
                temporal_reflections = self_model.reflect_on_temporal_observations()
                for item in temporal_reflections:
                    parts.append(
                        item["interpretation"] + " "
                        "Сохранила это как гипотезу для дальнейшей проверки, "
                        "а не как установленный факт."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] временное сопоставление: {e}")

        if self_model is not None:
            try:
                causal_reflections = self_model.reflect_on_causal_evidence()
                for item in causal_reflections:
                    parts.append(
                        item["interpretation"] + " "
                        "Это кандидатное объяснение, опирающееся на ранее сохранённую связь. "
                        "Альтернативные причины и условия пока не проверены."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] причинное осмысление: {e}")

        if self_model is not None:
            try:
                followups = self_model.collect_sleep_followups()
                if followups:
                    parts.append(
                        f"Оставила {len(followups)} просроченных прогнозов на проверку "
                        "после пробуждения. Само наступление срока не считается подтверждением."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] планирование проверки гипотез: {e}")

        # Во сне сопоставляем накопленные теневые наблюдения между эпизодами.
        # Расхождения остаются открытыми вопросами: сон не выбирает победившую
        # версию и не переносит кандидатов в подтверждённые знания.
        shadow = getattr(self.core, "shadow_learning", None)
        if shadow is not None:
            try:
                evidence_review = shadow.consolidate_sleep_evidence()
                if evidence_review.get("groups"):
                    parts.append(
                        "Сопоставила межэпизодные свидетельства: "
                        f"{evidence_review.get('repeated', 0)} повторяющихся групп и "
                        f"{evidence_review.get('divergent', 0)} групп с расходящимися значениями. "
                        "Сохранила их как открытые вопросы с исходными эпизодами, "
                        "не превращая совпадения или расхождения в факты."
                    )
            except Exception as e:
                self.core.logger.error(f"[Review] сопоставление свидетельств во сне: {e}")

        question = self.generalize()
        parts.append(question if question else "Новых общих правил по памяти пока не выявила.")
        return " ".join(parts)
