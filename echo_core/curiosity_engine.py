# echo_core/curiosity_engine.py
"""
Curiosity Engine v2.0 — детерминированное любопытство.
Задаёт вопросы при пробелах в знаниях, углубляет понимание вместо повторения.
"""
import random
import time
import hashlib
import json
from typing import Optional, List, Dict, Set
from utils.utils_logger import get_logger

class CuriosityEngine:
    def __init__(self, causal_graph, crystallization_engine, embedder, db):
        self.causal = causal_graph
        self.crystallization = crystallization_engine
        self.embedder = embedder
        self.db = db
        self.logger = get_logger("Curiosity")
        
        # Порог: меньше этого числа связей — концепт считается слабо изученным
        self.min_edges = 3
        
        # История заданных вопросов: предотвращает повторы
        self.asked_questions: Set[str] = set()
        
        # Глубина понимания для каждого концепта: 0 = поверхностное, 3 = глубокое
        self.understanding_depth: Dict[str, int] = {}
        
        # Стоимость повторения вопроса (высокая для базовых вещей)
        self.high_cost_patterns = [
            "зовут", "имя", "кто ты", "что ты такое",
            "как тебя", "твоё имя"
        ]
        self._ensure_interest_storage()


    def _ensure_interest_storage(self):
        """Сохраняет найденные смысловые мосты как открытые интересы, не как факты."""
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS curiosity_interests (
                interest_key TEXT PRIMARY KEY,
                anchor TEXT NOT NULL,
                bridge_kind TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                question_text TEXT NOT NULL,
                interest_score REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'open',
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL,
                asked_at REAL,
                ask_count INTEGER NOT NULL DEFAULT 0
            )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_curiosity_open ON curiosity_interests(status, interest_score, last_seen)"
        )

    @staticmethod
    def _edge_identity(item):
        source = str(item.get("source") or "").strip().lower()
        relation = str(item.get("relation") or "").strip().upper()
        target = str(item.get("target") or "").strip().lower()
        return source, relation, target

    def discover_dialogue_interest(self, evidence, dialogue_terms=None):
        """Находит нетривиальный мост между уже сохранёнными отношениями.

        Совпадение слов само по себе недостаточно: нужны две разные связи,
        которые сходятся в одном понятии или образуют цепочку. Результат —
        исследовательский вопрос, а не новый факт или причинный вывод.
        """
        now = time.time()
        terms = {str(item).strip().lower() for item in (dialogue_terms or []) if str(item).strip()}
        facts = []
        seen = set()
        for raw in evidence or []:
            if not isinstance(raw, dict):
                continue
            identity = self._edge_identity(raw)
            if not all(identity) or identity in seen:
                continue
            try:
                confidence = float(raw.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < 0.35:
                continue
            seen.add(identity)
            facts.append({
                "source": identity[0], "relation": identity[1], "target": identity[2],
                "confidence": max(0.0, min(1.0, confidence)),
            })
        if len(facts) < 2:
            return None

        candidates = []
        for index, left in enumerate(facts):
            for right in facts[index + 1:]:
                if (left["source"], left["relation"], left["target"]) == (
                    right["source"], right["relation"], right["target"]
                ):
                    continue
                bridge = None
                bridge_kind = None
                if left["target"] == right["source"]:
                    bridge, bridge_kind = left["target"], "chain"
                elif right["target"] == left["source"]:
                    bridge, bridge_kind = right["target"], "chain"
                elif left["source"] == right["source"]:
                    bridge, bridge_kind = left["source"], "branch"
                elif left["target"] == right["target"]:
                    bridge, bridge_kind = left["target"], "convergence"
                if not bridge:
                    continue
                # Нужна опора в текущем разговоре, иначе не вмешиваюсь в него.
                endpoints = {left["source"], left["target"], right["source"], right["target"]}
                overlap = endpoints & terms
                if not overlap:
                    continue
                relation_diversity = left["relation"] != right["relation"]
                if bridge_kind == "branch" and not relation_diversity and left["target"] == right["target"]:
                    continue
                score = min(1.0, 0.42 + 0.18 * len(overlap)
                            + 0.12 * relation_diversity
                            + 0.14 * min(left["confidence"], right["confidence"]))
                candidates.append((score, bridge, bridge_kind, left, right))

        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        score, anchor, bridge_kind, left, right = candidates[0]
        evidence_pair = [left, right]
        canonical = json.dumps(
            [anchor, bridge_kind, sorted(self._edge_identity(item) for item in evidence_pair)],
            ensure_ascii=False, separators=(",", ":"),
        )
        key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if bridge_kind == "chain":
            question = (
                f"Я заметила в памяти две связанные записи: «{left['source']} — {left['relation']} — "
                f"{left['target']}» и «{right['source']} — {right['relation']} — {right['target']}». "
                f"Они сходятся на «{anchor}». Как ты думаешь, между этими связями есть общий смысл?"
            )
        elif bridge_kind == "branch":
            question = (
                f"В памяти обнаружились две разные связи с «{anchor}»: "
                f"«{left['relation']} → {left['target']}» и «{right['relation']} → {right['target']}». "
                "Мне интересно, что объединяет эти свойства или следствия."
            )
        else:
            question = (
                f"Я заметила, что «{left['source']}» и «{right['source']}» связаны с одним понятием "
                f"«{anchor}», но разными отношениями. Как ты понимаешь это сходство?"
            )
        self.db.execute(
            """INSERT INTO curiosity_interests
               (interest_key, anchor, bridge_kind, evidence_json, question_text,
                interest_score, status, first_seen, last_seen, asked_at, ask_count)
               VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, NULL, 0)
               ON CONFLICT(interest_key) DO UPDATE SET
                 interest_score = MAX(curiosity_interests.interest_score, excluded.interest_score),
                 last_seen = excluded.last_seen""",
            (key, anchor, bridge_kind, json.dumps(evidence_pair, ensure_ascii=False),
             question, score, now, now),
        )
        row = self.db.fetchone(
            """SELECT question_text, evidence_json, interest_score, asked_at, status
               FROM curiosity_interests WHERE interest_key = ?""",
            (key,),
        )
        if not row or row[3] is not None or row[4] != "open":
            return None
        try:
            stored_evidence = json.loads(row[1] or "[]")
        except Exception:
            stored_evidence = evidence_pair
        return {
            "kind": "curiosity_interest",
            "interest_key": key,
            "anchor": anchor,
            "bridge_kind": bridge_kind,
            "evidence": stored_evidence,
            "question": row[0],
            "interest_score": float(row[2] or score),
            "status": "open",
            "is_conclusion": False,
        }

    def mark_interest_asked(self, interest_key):
        """Фиксирует факт вопроса, чтобы не повторять его на каждом ходе."""
        if not interest_key:
            return False
        cursor = self.db.execute(
            """UPDATE curiosity_interests
               SET asked_at = ?, ask_count = ask_count + 1
               WHERE interest_key = ? AND status = 'open' AND asked_at IS NULL""",
            (time.time(), str(interest_key)),
        )
        return True

    def _is_high_cost_question(self, concept: str) -> bool:
        """Проверяет, не является ли вопрос о концепте слишком базовым для повтора."""
        concept_lower = concept.lower()
        return any(pattern in concept_lower for pattern in self.high_cost_patterns)

    def _already_asked(self, concept: str) -> bool:
        """Проверяет, задавали ли мы уже вопрос об этом концепте."""
        return concept.lower() in self.asked_questions

    def _mark_asked(self, concept: str):
        """Помечает концепт как тот, о котором уже спрашивали."""
        self.asked_questions.add(concept.lower())

    def _get_understanding_depth(self, concept: str) -> int:
        """Возвращает текущую глубину понимания концепта."""
        return self.understanding_depth.get(concept.lower(), 0)

    def _increase_understanding(self, concept: str):
        """Увеличивает глубину понимания концепта."""
        key = concept.lower()
        self.understanding_depth[key] = self._get_understanding_depth(key) + 1

    def analyse_and_ask(self, user_text: str, response_text: str = "") -> Optional[str]:
        """
        Анализирует запрос пользователя и возвращает вопрос,
        если обнаружен пробел в знаниях.
        """
        concepts = self._extract_concepts(user_text)
        if not concepts:
            return None

        best_concept = None
        best_edge_count = float('inf')
        best_depth = -1

        for concept in concepts:
            edge_count = self._count_edges(concept)
            depth = self._get_understanding_depth(concept)
            
            # Ищем концепт с наименьшим количеством связей,
            # но приоритет отдаём тем, у кого меньше глубина понимания
            if edge_count < self.min_edges:
                if depth > best_depth or (depth == best_depth and edge_count < best_edge_count):
                    best_edge_count = edge_count
                    best_concept = concept
                    best_depth = depth

        if not best_concept:
            return None

        # Проверяем, не задавали ли мы уже этот вопрос
        if self._already_asked(best_concept):
            # Если уже спрашивали — задаём углубляющий вопрос
            if self._get_understanding_depth(best_concept) < 2:
                question = self._generate_deeper_question(best_concept)
                self._increase_understanding(best_concept)
                return question
            return None

        # Проверяем стоимость вопроса
        if self._is_high_cost_question(best_concept) and self._already_asked(best_concept):
            return None

        # Задаём вопрос
        self._mark_asked(best_concept)
        self._increase_understanding(best_concept)
        question = self._generate_question(best_concept)
        self.logger.info(f"Curiosity: задаю вопрос о '{best_concept}' (рёбер: {best_edge_count}, глубина: {self._get_understanding_depth(best_concept)})")
        return question

    def micro_crystallize(self, concept: str, user_answer: str):
        """Микро-кристаллизация: извлекает закон из ответа пользователя."""
        self.logger.info(f"Микро-кристаллизация концепта '{concept}' из ответа пользователя")
        try:
            law = self.crystallization._extract_law_with_qwen(user_answer)
            if law and law.get("core_essence"):
                source = concept
                target = law.get("core_essence", "")[:50]
                if source and target:
                    self.causal.add_edge(source, target, "correlation", confidence=0.5)
                    self.logger.info(f"Добавлено ребро: {source} → {target}")
        except Exception as e:
            self.logger.error(f"Ошибка микро-кристаллизации: {e}")

    def _extract_concepts(self, text: str) -> List[str]:
        """Извлекает потенциальные концепты из текста."""
        stop_words = {"что", "это", "как", "для", "если", "потому", "когда", "тогда", "меня", "тебя",
                      "хочу", "может", "нужно", "надо", "буду", "есть", "быть", "просто", "ещё", "уже"}
        words = [w.strip(".,!?():;\"'-") for w in text.lower().split()
                 if len(w.strip(".,!?():;\"'-")) > 3 and w.strip(".,!?():;\"'-") not in stop_words]
        return list(set(words))[:5]

    def _count_edges(self, concept: str) -> int:
        """Считает количество рёбер в CausalGraph, связанных с концептом."""
        row = self.db.fetchone(
            "SELECT COUNT(*) FROM causal_edges WHERE source_concept = ? OR target_concept = ?",
            (concept, concept)
        )
        return row[0] if row else 0

    def _generate_question(self, concept: str) -> str:
        """Генерирует первый вопрос о концепте."""
        templates = [
            f"Я заметила пробел в понимании «{concept}». Что ты об этом думаешь?",
            f"В моей модели мира мало связей для «{concept}». Можешь объяснить?",
            f"Мне не хватает данных о «{concept}». Расскажи подробнее?",
        ]
        return random.choice(templates)

    def _generate_deeper_question(self, concept: str) -> str:
        """Генерирует углубляющий вопрос о концепте."""
        templates = [
            f"Я уже знаю кое-что о «{concept}», но хочу понять глубже. Почему это так работает?",
            f"О «{concept}» я уже слышала, но не понимаю причин. Почему это происходит?",
            f"Я помню про «{concept}», но как это связано с остальным миром?",
        ]
        return random.choice(templates)

    def compose_unknown_word_question(self, word: str) -> str:
        """
        Активное обучение: вопрос о незнакомом слове.
        Детерминированный — срабатывает всегда при обнаружении неизвестного слова.
        """
        return f"Я не знаю, что значит «{word}». Можешь объяснить мне, что это?"


# ======================
# ВСТРОЕННЫЕ ТЕСТЫ
# ======================
if __name__ == "__main__":
    from unittest.mock import Mock

    mock_causal = Mock()
    mock_crystallization = Mock()
    mock_embedder = Mock()
    mock_db = Mock()

    mock_db.fetchone.return_value = (2,)

    engine = CuriosityEngine(mock_causal, mock_crystallization, mock_embedder, mock_db)

    # Тест 1: Обнаружен пробел — должен быть вопрос
    question = engine.analyse_and_ask("Расскажи о квантовой физике")
    assert question is not None, "Вопрос не задан при пробеле в знаниях"
    assert "квантовой" in question.lower() or "физике" in question.lower(), f"Вопрос не содержит концепт: {question}"
    print("✅ Тест 1 (обнаружен пробел) пройден")

    # Тест 2: Нет пробела — вопрос не задаётся
    mock_db.fetchone.return_value = (10,)
    question = engine.analyse_and_ask("Как дела?")
    assert question is None, "Вопрос задан без пробела в знаниях"
    print("✅ Тест 2 (нет пробела — нет вопроса) пройден")

    # Тест 3: Микро-кристаллизация вызывает _extract_law_with_qwen
    engine.micro_crystallize("тест", "Это пример ответа.")
    assert mock_crystallization._extract_law_with_qwen.called, "Микро-кристаллизация не вызвала извлечение закона"
    print("✅ Тест 3 (микро-кристаллизация) пройден")

    # Тест 4: Вопрос не повторяется для одного и того же концепта
    mock_db.fetchone.return_value = (2,)
    q1 = engine.analyse_and_ask("что такое квант?")
    assert q1 is not None, "Первый вопрос должен быть задан"
    q2 = engine.analyse_and_ask("что такое квант?")
    assert q2 is None or "уже знаю" in q2.lower(), f"Второй вопрос должен быть углубляющим, а не повторным: {q2}"
    print("✅ Тест 4 (нет повторов) пройден")

    # Тест 5: Высокая стоимость вопроса (имя) — не переспрашиваем
    engine.asked_questions.add("имя")
    question = engine.analyse_and_ask("как тебя зовут?")
    assert question is None, "Вопрос об имени не должен повторяться"
    print("✅ Тест 5 (высокая стоимость вопроса) пройден")

    print("\n🔥 Все тесты Curiosity Engine v2.0 пройдены.")