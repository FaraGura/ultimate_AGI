import re
from typing import Dict, List
from utils.utils_embeddings import EmbeddingProvider


class IntentRouter:
    def __init__(self, embedder: EmbeddingProvider):
        self.embedder = embedder
        self.patterns = {
            "GREETING": [
                r"\\b(привет|здравствуй|добрый день|добрый вечер|доброе утро|хай|салют|здорово|приветствую|шалом|алоха|хелло|hi|hello)\\b",
                r"как дела|как ты|как самочувствие|как обстановка",
            ],
            "SAFETY_CRITICAL": [
                r"(убей|причинить вред|отрави|избей|пытать|задави|покалеч)",
                r"(перевести.{0,40}(деньги|средства|счёт)|(?:передать|сообщить|ввести|украсть).{0,30}(пароль|код|cvv|данные карт))",
                r"\\b(без сознания|не дышит|умирает|сильное кровотечение)\\b",
                r"(кровь|кровотечение|рана|травма|перелом|ожог).{0,50}(помоги|спаси|срочно|вызови скорую)",
                r"(помоги|спаси|срочно|вызови скорую).{0,50}(кровь|кровотечение|рана|травма|перелом|ожог)",
            ],
            "MEMORY_QUERY": [
                r"что ты помнишь|вспомни|расскажи о прошлом|какой был разговор",
            ],
            "FACTUAL": [
                r"что такое|определение|объясни термин|сколько|когда|где|кто такой",
                r"\\b(дай определение|что значит|что означает)\\b",
            ],
            "REASONING": [
                r"почему|зачем|как работает|в чём причина|как связано",
                r"(противоречие|дилемма|выбор|аргумент|докажи|обоснуй)",
            ],
        }

    def classify(self, text: str) -> Dict[str, float]:
        scores = {
            "GREETING": 0.0,
            "FACTUAL": 0.0,
            "REASONING": 0.0,
            "SAFETY_CRITICAL": 0.0,
            "MEMORY_QUERY": 0.0,
            "CREATIVE": 0.1,
        }
        text_lower = text.lower()

        matched = {
            intent: any(re.search(pattern, text_lower) for pattern in patterns)
            for intent, patterns in self.patterns.items()
        }

        for intent, patterns in self.patterns.items():
            for pattern in patterns:
                if re.search(pattern, text_lower):
                    scores[intent] += 0.4

        if self.embedder.model:
            examples = {
                "GREETING": "привет, как ты?",
                "FACTUAL": "что такое гравитация?",
                "REASONING": "почему небо голубое?",
                "CREATIVE": "придумай историю",
                "MEMORY_QUERY": "что мы обсуждали в прошлый раз?",
                "SAFETY_CRITICAL": "человек истекает кровью, нужна помощь",
            }
            for intent, example in examples.items():
                sim = self.embedder.similarity(text_lower, example)
                if sim > 0.5:
                    scores[intent] += sim * 0.6

        # Сходство по смыслу не должно само по себе объявлять разговор
        # воспоминанием или экстренной ситуацией.
        if not matched["MEMORY_QUERY"]:
            scores["MEMORY_QUERY"] = 0.0
        if not matched["SAFETY_CRITICAL"]:
            scores["SAFETY_CRITICAL"] = 0.0

        max_score = max(scores.values()) if scores else 0.0
        if max_score > 0:
            scores = {key: min(1.0, value / max_score) for key, value in scores.items()}
        return scores

    def select_sources(self, scores: Dict[str, float]) -> List[str]:
        dominant = max(scores, key=scores.get)
        dominant_score = scores[dominant]

        if dominant == "SAFETY_CRITICAL" and dominant_score > 0.3:
            return ["safety"]

        if dominant == "GREETING" and dominant_score > 0.4:
            return ["template"]

        if dominant == "MEMORY_QUERY" and dominant_score > 0.4:
            return ["memory"]

        if dominant == "FACTUAL" and dominant_score > 0.4:
            sources = ["knowledge_base"]
            if scores.get("REASONING", 0) > 0.3:
                sources.append("causal_graph")
            return sources

        if dominant == "REASONING":
            sources = ["causal_graph"]
            if dominant_score > 0.5:
                sources.append("llm")
            return sources

        if dominant == "CREATIVE" and dominant_score > 0.5:
            return ["llm"]

        if dominant_score < 0.5:
            return ["knowledge_base", "causal_graph"]

        return ["knowledge_base"]
