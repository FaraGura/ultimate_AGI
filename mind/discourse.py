"""Структурная связь реплики с открытым вопросом Эхо.

Модуль не распознаёт ответы по словам-маркерам. Он сопоставляет два
синтаксико-семантических представления: что Эхо запросила и что собеседник
действительно выразил. Недостаточное совпадение остаётся неопределённым.
"""
from typing import Dict, Optional
import re

_TAG = re.compile(r"^\s*\[[^\]]{1,20}\]\s*")

def _strip_tag(text: str) -> str:
    return _TAG.sub("", text or "").strip()


class DiscourseRelation:
    def __init__(self, parser):
        self.parser = parser

    @staticmethod
    def _anchors(frame) -> set:
        if frame is None:
            return set()
        values = set()
        for name in ("subj", "obj", "nominal", "wh_target", "experiencer"):
            ref = getattr(frame, name, None)
            lemma = getattr(ref, "lemma", "") if ref is not None else ""
            if lemma:
                values.add(str(lemma).casefold())
        for item in getattr(frame, "adjuncts", []) or []:
            if len(item) > 3 and item[3] is not None:
                lemma = getattr(item[3], "lemma", "")
                if lemma:
                    values.add(str(lemma).casefold())
        for ref in getattr(frame, "others", []) or []:
            lemma = getattr(ref, "lemma", "")
            if lemma:
                values.add(str(lemma).casefold())
        return values

    @staticmethod
    def _has_content(frame) -> bool:
        # Короткий ответ может быть выражен не подлежащим/дополнением,
        # а состоянием переживающего лица или обстоятельственной частью.
        # Не отбрасываем такие Frame до сопоставления с вопросом.
        return bool(
            getattr(frame, "pred", "")
            or getattr(frame, "xcomp", "")
            or getattr(frame, "nominal", None)
            or getattr(frame, "nominal_properties", [])
            or getattr(frame, "subj", None)
            or getattr(frame, "obj", None)
            or getattr(frame, "experiencer", None)
            or getattr(frame, "adjuncts", [])
        )

    def analyze_sleep_answer(self, question_text: str, answer_text: str, evidence) -> Dict:
        """Сопоставляет ответ человека с исходными эпизодами, не оценивая его как истину.

        Результат описывает структурные совпадения и пробелы, а не достоверность.
        """
        answer_parts = [
            part.strip() for part in re.split(
                r"(?<=[.!?])\s+", _strip_tag(answer_text or "")
            ) if part.strip()
        ]
        answer_frames = [
            self.parser.parse(part) for part in answer_parts
        ]
        answer_frames = [
            frame for frame in answer_frames
            if frame is not None and self._has_content(frame)
        ]
        if not answer_frames:
            return {
                "status": "insufficient_structure",
                "matched_observations": [],
                "matched_concepts": [],
                "unmatched_evidence": [],
            }
        answer_anchors = set().union(
            *(self._anchors(frame) for frame in answer_frames)
        )
        answer_predicates = {
            str(getattr(frame, "pred", "") or "").casefold()
            for frame in answer_frames
            if getattr(frame, "pred", "")
        }
        matched = []
        unmatched = []
        target_groups = {}
        for item in evidence or []:
            if not isinstance(item, dict):
                continue
            observation_id = item.get("observation_id")
            source_text = str(item.get("source_text") or "")
            object_text = str(item.get("object") or "")
            source_frame = self.parser.parse(source_text) if source_text else None
            object_frame = self.parser.parse(object_text) if object_text else None
            source_anchors = self._anchors(source_frame)
            object_anchors = self._anchors(object_frame)
            overlap = answer_anchors & (source_anchors | object_anchors)
            source_predicate = (
                str(getattr(source_frame, "pred", "") or "").casefold()
                if source_frame is not None else ""
            )
            predicate_match = bool(
                source_predicate and source_predicate in answer_predicates
            )
            if overlap or predicate_match:
                matched.append({
                    "observation_id": observation_id,
                    "shared_concepts": sorted(overlap)[:8],
                    "predicate_match": predicate_match,
                })
                target = object_text.strip()
                if target:
                    target_groups.setdefault(target, []).append(observation_id)
            else:
                unmatched.append(observation_id)

        matched_ids = [item["observation_id"] for item in matched
                       if item.get("observation_id") is not None]
        matched_concepts = sorted({
            concept for item in matched for concept in item.get("shared_concepts", [])
        })
        if not matched:
            status = "insufficient_link"
        elif len(target_groups) > 1:
            status = "multiple_contexts"
        else:
            status = "partial_alignment"
        return {
            "status": status,
            "matched_observations": matched_ids,
            "matched_concepts": matched_concepts,
            "unmatched_evidence": [value for value in unmatched if value is not None],
            "target_groups": target_groups,
            "answer_predicates": sorted(answer_predicates),
            "answer_anchors": sorted(answer_anchors)[:12],
            "truth_assessed": False,
        }

    @staticmethod
    def _concept_ancestors(awareness, concept):
        """Возвращает только категории, уже связанные с понятием в памяти."""
        value = str(concept or "").strip()
        if not value or awareness is None:
            return []
        try:
            return [
                (str(parent).casefold(), list(path))
                for parent, path in awareness.ancestors(value, depth=6)
                if parent and isinstance(path, (list, tuple))
            ]
        except Exception:
            return []

    def _context_profile(self, source_text):
        """Снимает структуру условий и обстоятельств из исходного эпизода."""
        source = str(source_text or "").strip()
        if not source:
            return {}
        try:
            frame = self.parser.parse(source)
        except Exception:
            return {}
        def ref_value(ref):
            return str(getattr(ref, "lemma", "") or "").strip() if ref is not None else ""
        conditions = {}
        for role, nested in (getattr(frame, "sub", {}) or {}).items():
            if nested is None:
                continue
            conditions[str(role)] = {
                "subject": ref_value(getattr(nested, "subj", None)),
                "predicate": str(getattr(nested, "pred", "") or ""),
                "object": ref_value(getattr(nested, "obj", None)),
                "nominal": ref_value(getattr(nested, "nominal", None)),
                "negated": bool(getattr(nested, "neg", False)),
                "mood": str(getattr(nested, "mood", "") or ""),
            }
        adjuncts = []
        for item in getattr(frame, "adjuncts", []) or []:
            if len(item) < 4:
                continue
            role, prep, owner, value = item[:4]
            adjuncts.append({
                "role": str(role or ""),
                "preposition": str(prep or ""),
                "owner": ref_value(owner),
                "value": ref_value(value),
            })
        return {
            "predicate": str(getattr(frame, "pred", "") or ""),
            "subject": ref_value(getattr(frame, "subj", None)),
            "object": ref_value(getattr(frame, "obj", None)),
            "conditions": conditions,
            "adjuncts": adjuncts,
            "negated": bool(getattr(frame, "neg", False)),
            "mood": str(getattr(frame, "mood", "") or ""),
        }

    @staticmethod
    def _compare_context_profiles(left, right):
        """Отделяет общую структуру контекста от различающихся условий."""
        if not left or not right:
            return {
                "status": "context_unavailable",
                "shared_structure": [],
                "differences": [],
            }
        shared = []
        differences = []
        if left.get("predicate") and left.get("predicate") == right.get("predicate"):
            shared.append({"role": "main_predicate", "value": left["predicate"]})
        for role in sorted(set(left.get("conditions", {})) & set(right.get("conditions", {}))):
            a = left["conditions"][role]
            b = right["conditions"][role]
            equal_fields = [
                field for field in ("predicate", "negated", "mood")
                if a.get(field) == b.get(field) and a.get(field) not in ("", None)
            ]
            if equal_fields:
                shared.append({
                    "role": "embedded_" + role,
                    "fields": equal_fields,
                })
            changed = {
                field: {"left": a.get(field), "right": b.get(field)}
                for field in ("subject", "predicate", "object", "nominal", "negated", "mood")
                if a.get(field) != b.get(field)
            }
            if changed:
                differences.append({"role": role, "values": changed})
        left_adj = {
            (item.get("role"), item.get("preposition")): item.get("value")
            for item in left.get("adjuncts", [])
        }
        right_adj = {
            (item.get("role"), item.get("preposition")): item.get("value")
            for item in right.get("adjuncts", [])
        }
        for key in sorted(set(left_adj) & set(right_adj), key=str):
            if left_adj[key] == right_adj[key]:
                shared.append({
                    "role": "adjunct",
                    "semantic_role": key[0],
                    "preposition": key[1],
                    "value": left_adj[key],
                })
            else:
                differences.append({
                    "role": "adjunct",
                    "semantic_role": key[0],
                    "preposition": key[1],
                    "values": {"left": left_adj[key], "right": right_adj[key]},
                })
        return {
            "status": "structural_context_comparison",
            "shared_structure": shared,
            "differences": differences,
            "truth_assessed": False,
        }

    @staticmethod
    def _relation_profile(awareness, concept):
        """Извлекает входящие и исходящие связи понятия без догадок о смысле."""
        if awareness is None or not concept:
            return {}
        try:
            facts = awareness.facts(concept)
        except Exception:
            return {}
        profile = {}
        for fact in facts or []:
            if not isinstance(fact, dict):
                continue
            source = str(fact.get("source") or "").strip()
            relation = str(fact.get("relation") or "").strip().upper()
            target = str(fact.get("target") or "").strip()
            if not source or not relation or not target:
                continue
            try:
                concept_key = awareness._lemma_key(concept)
                source_key = awareness._lemma_key(source)
                target_key = awareness._lemma_key(target)
            except Exception:
                concept_key = (concept.casefold(),)
                source_key = (source.casefold(),)
                target_key = (target.casefold(),)
            if source_key == concept_key:
                direction, value = "outgoing", target
            elif target_key == concept_key:
                # Входящие связи тоже описывают понятие: например, общую
                # категорию или воздействие, направленное на него.
                direction, value = "incoming", source
            else:
                continue
            negative = relation.startswith("NOT_")
            base_relation = relation[4:] if negative else relation
            if not base_relation:
                continue
            profile.setdefault((direction, base_relation), []).append({
                "value": value,
                "polarity": "negative" if negative else "positive",
                "confidence": fact.get("confidence"),
                "provenance": fact.get("provenance"),
            })
        return profile

    @classmethod
    def _shared_relation_features(cls, awareness, left, right):
        """Сопоставляет входящие и исходящие отношения, не смешивая их направление."""
        left_profile = cls._relation_profile(awareness, left)
        right_profile = cls._relation_profile(awareness, right)
        shared = []
        for direction, relation in sorted(set(left_profile) & set(right_profile)):
            left_values = left_profile[(direction, relation)]
            right_values = right_profile[(direction, relation)]
            for polarity in ("positive", "negative"):
                left_items = [item for item in left_values if item["polarity"] == polarity]
                right_items = [item for item in right_values if item["polarity"] == polarity]
                if not left_items or not right_items:
                    continue
                left_targets = list(dict.fromkeys(item["value"] for item in left_items))
                right_targets = list(dict.fromkeys(item["value"] for item in right_items))
                shared.append({
                    "direction": direction,
                    "relation": relation,
                    "polarity": polarity,
                    "left_values": left_targets,
                    "right_values": right_targets,
                    "same_values": sorted(
                        {value.casefold() for value in left_targets}
                        & {value.casefold() for value in right_targets}
                    ),
                    "value_varies": {
                        "left": left_targets,
                        "right": right_targets,
                    } if {value.casefold() for value in left_targets}
                         != {value.casefold() for value in right_targets} else None,
                    "status": "shared_relation_profile",
                    "truth_assessed": False,
                })
        return shared

    @staticmethod
    def _profile_dimensions(profile):
        """Преобразует синтаксический профиль эпизода в сопоставимые измерения."""
        if not profile:
            return {}
        dimensions = {}
        for field in ("predicate", "negated", "mood"):
            value = profile.get(field)
            if value not in ("", None):
                dimensions["main." + field] = str(value)
        for role, condition in (profile.get("conditions") or {}).items():
            for field, value in condition.items():
                if value not in ("", None):
                    dimensions[f"condition.{role}.{field}"] = str(value)
        for item in profile.get("adjuncts") or []:
            key = ".".join((
                "adjunct",
                str(item.get("role") or ""),
                str(item.get("preposition") or ""),
                str(item.get("owner") or ""),
            ))
            value = item.get("value")
            if value not in ("", None):
                dimensions[key] = str(value)
        return dimensions

    def _induce_context_patterns(self, records):
        """Ищет повторяющуюся структуру при меняющихся наблюдаемых вариантах.

        Это не поиск синонимов и не доказательство закона: механизм выделяет
        устойчивые структурные признаки и отдельно показывает изменяющиеся.
        """
        groups = {}
        for record in records:
            key = (record["subject"].casefold(), record["relation"])
            groups.setdefault(key, []).append(record)

        patterns = []
        for (_, relation), items in groups.items():
            observation_ids = list(dict.fromkeys(
                item.get("observation_id") for item in items
                if item.get("observation_id") is not None
            ))
            targets = list(dict.fromkeys(item["target"] for item in items))
            if len(observation_ids) < 2 or len(targets) < 2:
                continue

            dimensions_by_episode = []
            for item in items:
                dimensions_by_episode.append((
                    item.get("observation_id"),
                    self._profile_dimensions(item.get("context_profile") or {}),
                ))
            all_keys = set().union(
                *(set(dimensions) for _, dimensions in dimensions_by_episode)
            ) if dimensions_by_episode else set()

            invariant = []
            varying = []
            for dimension in sorted(all_keys):
                values_by_observation = {}
                for observation_id, dimensions in dimensions_by_episode:
                    value = dimensions.get(dimension)
                    if value is not None:
                        values_by_observation.setdefault(observation_id, set()).add(str(value))
                # Признак сравним только тогда, когда он однозначно извлечён
                # из каждого эпизода. Пропуски и неоднозначные разборы не
                # превращаются в ложную общую закономерность.
                if set(values_by_observation) != set(observation_ids):
                    continue
                if any(len(values) != 1 for values in values_by_observation.values()):
                    continue
                per_episode = [
                    next(iter(values_by_observation[observation_id]))
                    for observation_id in observation_ids
                ]
                unique = list(dict.fromkeys(value.casefold() for value in per_episode))
                if len(per_episode) < 2:
                    continue
                entry = {
                    "dimension": dimension,
                    "values": list(dict.fromkeys(per_episode)),
                    "observation_ids": observation_ids,
                }
                if len(unique) == 1:
                    invariant.append(entry)
                else:
                    varying.append(entry)

            if not invariant:
                continue
            patterns.append({
                "kind": "inductive_context_pattern",
                "relation": relation,
                "observed_targets": targets,
                "invariant_structure": invariant,
                "varying_dimensions": [
                    {
                        "dimension": "observed_target",
                        "values": targets,
                        "observation_ids": observation_ids,
                    },
                    *varying,
                ],
                "supporting_observations": observation_ids,
                "support_count": len(observation_ids),
                "source_variants": [
                    {
                        "subject": item["subject"],
                        "relation": item["relation"],
                        "target": item["target"],
                        "observation_id": item.get("observation_id"),
                    }
                    for item in items
                ],
                "generalization_basis": "shared_observed_structure",
                "status": "candidate_generalization",
                "truth_assessed": False,
                "promoted_to_knowledge": False,
                "model_note": (
                    "Выделена повторяющаяся структура при разных наблюдаемых "
                    "вариантах. Причинность и область применимости не установлены."
                ),
            })
        return patterns

    def generalize_sleep_evidence(self, evidence, awareness=None, focus_subject="", focus_relation="") -> Dict:
        """Строит осторожные общие модели из разных эпизодов.

        Используются известные категории/отношения и повторяющаяся структура
        контекстов. Исходные свидетельства не сливаются, частота не трактуется
        как истинность, модель не становится фактом.
        """
        records = []
        seen = set()
        for item in evidence or []:
            if not isinstance(item, dict):
                continue
            subject = str(item.get("subject") or focus_subject or "").strip()
            relation = str(item.get("relation") or focus_relation or "").strip().upper()
            target = str(item.get("object") or "").strip()
            observation_id = item.get("observation_id")
            if not subject or not relation or not target:
                continue
            key = (str(observation_id), subject.casefold(), relation, target.casefold())
            if key in seen:
                continue
            seen.add(key)
            records.append({
                "subject": subject, "relation": relation, "target": target,
                "observation_id": observation_id,
                "source_text": str(item.get("source_text") or ""),
                "context_profile": self._context_profile(item.get("source_text")),
            })

        ancestor_cache = {}
        def ancestors(concept):
            key = concept.casefold()
            if key not in ancestor_cache:
                ancestor_cache[key] = self._concept_ancestors(awareness, concept)
            return ancestor_cache[key]

        def common_term(left, right):
            if left.casefold() == right.casefold():
                return {
                    "term": left,
                    "kind": "identical_concept",
                    "paths": [[left], [right]],
                }
            left_paths = {name: path for name, path in ancestors(left)}
            right_paths = {name: path for name, path in ancestors(right)}
            shared = set(left_paths) & set(right_paths)
            if not shared:
                return None
            chosen = min(
                shared,
                key=lambda name: (
                    max(len(left_paths[name]), len(right_paths[name])),
                    len(left_paths[name]) + len(right_paths[name]),
                    name,
                ),
            )
            return {
                "term": chosen,
                "kind": "known_shared_category",
                "paths": [left_paths[chosen], right_paths[chosen]],
            }

        models = {}
        for index, first in enumerate(records):
            for second in records[index + 1:]:
                if first["relation"] != second["relation"]:
                    continue
                if first["observation_id"] == second["observation_id"]:
                    continue
                subject_common = common_term(first["subject"], second["subject"])
                target_common = common_term(first["target"], second["target"])
                if subject_common is None:
                    continue
                target_features = self._shared_relation_features(
                    awareness, first["target"], second["target"]
                )
                if target_common is None and not target_features:
                    continue
                if (subject_common["kind"] == "identical_concept"
                        and target_common is not None
                        and target_common["kind"] == "identical_concept"):
                    continue
                target_category = target_common["term"] if target_common else None
                feature_signature = tuple(
                    sorted(
                        (item.get("direction", "outgoing"), item["relation"], item["polarity"])
                        for item in target_features
                    )
                )
                model_key = (
                    subject_common["term"].casefold(),
                    first["relation"],
                    (target_category or "") .casefold(),
                    feature_signature,
                )
                model = models.setdefault(model_key, {
                    "subject_category": subject_common["term"],
                    "relation": first["relation"],
                    "target_category": target_category,
                    "generalization_basis": (
                        "shared_ontology_category" if target_common is not None
                        else "shared_relation_profile"
                    ),
                    "supporting_observations": [],
                    "source_variants": [],
                    "category_paths": {
                        "subjects": subject_common["paths"],
                        "targets": target_common["paths"] if target_common else [],
                    },
                    "shared_subject_features": self._shared_relation_features(
                        awareness, first["subject"], second["subject"]
                    ),
                    "shared_target_features": target_features,
                    "context_comparisons": [],
                    "status": "candidate_generalization",
                    "truth_assessed": False,
                    "promoted_to_knowledge": False,
                })
                context_comparison = self._compare_context_profiles(
                    first.get("context_profile"), second.get("context_profile")
                )
                context_pair = {
                    "observation_ids": [
                        first.get("observation_id"), second.get("observation_id")
                    ],
                    "comparison": context_comparison,
                }
                if context_pair not in model["context_comparisons"]:
                    model["context_comparisons"].append(context_pair)
                for record in (first, second):
                    oid = record["observation_id"]
                    if oid is not None and oid not in model["supporting_observations"]:
                        model["supporting_observations"].append(oid)
                    variant = {
                        "subject": record["subject"],
                        "relation": record["relation"],
                        "target": record["target"],
                        "observation_id": oid,
                    }
                    if variant not in model["source_variants"]:
                        model["source_variants"].append(variant)

        result = list(models.values())
        result.extend(self._induce_context_patterns(records))
        for model in result:
            model["support_count"] = len(model["supporting_observations"])
            shared_context = []
            differing_context = []
            for pair in model.get("context_comparisons", []):
                comparison = pair.get("comparison") or {}
                for item in comparison.get("shared_structure", []):
                    if item not in shared_context:
                        shared_context.append(item)
                for item in comparison.get("differences", []):
                    if item not in differing_context:
                        differing_context.append(item)
            model["shared_context_structure"] = shared_context
            model["observed_context_differences"] = differing_context
            model["unmodeled_conditions"] = [
                "conditions", "scope", "time", "magnitude"
            ]
            model["model_note"] = (
                "Модель опирается на общие категории или отношения, "
                "а условия применимости требуют отдельной проверки."
            )
        result.sort(
            key=lambda item: (
                -item["support_count"],
                item["subject_category"].casefold(),
                str(item.get("target_category") or "").casefold(),
            )
        )
        return {
            "models": result,
            "method": "memory_ontology_and_relation_profiles",
            "source_observations_preserved": True,
            "conditions_inferred": False,
            "truth_assessed": False,
        }

    def compare_sleep_hypotheses(self, evidence, user_explanation="", awareness=None, focus_subject="", focus_relation="") -> Dict:
        """Сохраняет конкурирующие варианты и показывает их связь с эпизодами.

        Разные значения не объявляются логическим противоречием: они могут
        описывать разные условия. Частота отражает число эпизодов, не истинность.
        """
        groups = {}
        for item in evidence or []:
            if not isinstance(item, dict):
                continue
            target = str(item.get("object") or "").strip()
            if not target:
                continue
            entry = groups.setdefault(target, {
                "target": target,
                "supporting_observations": [],
            })
            observation_id = item.get("observation_id")
            if observation_id is not None and observation_id not in entry["supporting_observations"]:
                entry["supporting_observations"].append(observation_id)

        hypotheses = []
        for target, entry in groups.items():
            target_frame = self.parser.parse(target)
            target_anchors = self._anchors(target_frame)
            context_links = []
            for item in evidence or []:
                if not isinstance(item, dict):
                    continue
                source = str(item.get("source_text") or "")
                source_frame = self.parser.parse(source) if source else None
                shared = sorted(target_anchors & self._anchors(source_frame))
                if shared:
                    context_links.append({
                        "observation_id": item.get("observation_id"),
                        "shared_concepts": shared[:8],
                        "source_predicate": str(
                            getattr(source_frame, "pred", "") or ""
                        ) if source_frame is not None else "",
                    })
            hypotheses.append({
                "kind": "observed_target",
                "target": target,
                "support_count": len(entry["supporting_observations"]),
                "supporting_observations": entry["supporting_observations"],
                "context_links": context_links,
                "status": "candidate_unresolved",
                "truth_assessed": False,
            })

        explanation = str(user_explanation or "").strip()
        explanation_frame = self.parser.parse(explanation) if explanation else None
        explanation_anchors = self._anchors(explanation_frame)
        explanation_links = []
        if explanation_frame is not None and self._has_content(explanation_frame):
            for item in evidence or []:
                if not isinstance(item, dict):
                    continue
                source = str(item.get("source_text") or "")
                target = str(item.get("object") or "")
                source_frame = self.parser.parse(source) if source else None
                target_frame = self.parser.parse(target) if target else None
                shared = explanation_anchors & (
                    self._anchors(source_frame) | self._anchors(target_frame)
                )
                if shared:
                    explanation_links.append({
                        "observation_id": item.get("observation_id"),
                        "shared_concepts": sorted(shared)[:8],
                    })

        hypotheses.sort(
            key=lambda item: (-item["support_count"], item["target"].casefold())
        )
        generalization = self.generalize_sleep_evidence(
            evidence, awareness=awareness,
            focus_subject=focus_subject, focus_relation=focus_relation,
        )
        return {
            "hypotheses": hypotheses,
            "generalized_models": generalization.get("models", []),
            "generalization_method": generalization.get("method"),
            "source_observations_preserved": True,
            "conditions_inferred": False,
            "user_explanation": {
                "text": explanation[:1200],
                "linked_observations": explanation_links,
                "status": "contextual_input_not_verified",
            } if explanation else None,
            "comparison_basis": "semantic_anchor_overlap_and_episode_provenance",
            "different_targets_are_not_automatically_contradictions": True,
            "frequency_is_not_truth": True,
            "truth_assessed": False,
        }

    def match_polarity(self, previous_echo_reply: str, affirmative: bool) -> Optional[Dict]:
        """Связывает короткое «да/нет» только с вопросом на истинность.

        Полярность ответа фиксируется отдельно от истинности утверждения:
        особенно важно не терять отрицание внутри самого вопроса.
        """
        if not previous_echo_reply:
            return None
        previous_text = _strip_tag(previous_echo_reply)
        question_parts = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", previous_text)
            if part.strip().endswith("?")
        ]
        if not question_parts:
            return None
        question = self.parser.parse(question_parts[-1])
        if getattr(question, "act", None) != "question" or getattr(question, "wh_role", None) != "truth":
            return None
        subject = getattr(question, "subj", None)
        return {
            "relation": "answers_truth_question",
            "question_predicate": str(getattr(question, "pred", "") or ""),
            "question_subject": str(getattr(subject, "lemma", "") or ""),
            "question_negated": bool(getattr(question, "neg", False)),
            "answer_polarity": "affirmative" if affirmative else "negative",
            "shared_concepts": [],
            "truth_assessed": False,
        }

    def match(self, previous_echo_reply: str, user_reply: str) -> Optional[Dict]:
        """Возвращает структурную связь; не выводит согласие из короткой частицы."""
        if not previous_echo_reply or not user_reply:
            return None
        previous_text = _strip_tag(previous_echo_reply)
        question_parts = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", previous_text)
            if part.strip().endswith("?")
        ]
        if not question_parts:
            return None
        question = self.parser.parse(question_parts[-1])
        if question.act != "question":
            return None

        answer_parts = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", user_reply)
            if part.strip()
        ]
        answers = [self.parser.parse(part) for part in answer_parts]
        answers = [answer for answer in answers
                   if answer.act != "question" and self._has_content(answer)]
        if not answers:
            return None

        q_anchors = self._anchors(question)
        matches = []
        for answer in answers:
            a_anchors = self._anchors(answer)
            shared = sorted(q_anchors & a_anchors)
            matches.append((answer, shared))

        # Вопрос на истинность требует совпадения предиката и участника.
        # Это позволяет сопоставить содержательный ответ, но не угадать
        # значение однословного «да/нет» без семантического основания.
        if question.wh_role == "truth":
            for answer, shared in matches:
                same_predicate = bool(question.pred and answer.pred == question.pred)
                if same_predicate and shared:
                    return {
                        "relation": "answers_truth_question",
                        "question_predicate": question.pred,
                        "shared_concepts": shared,
                    }
            return None

        # Вопрос с открытым местом ответа связывается с репликой,
        # если в ней присутствует тот же предмет разговора.
        for answer, shared in matches:
            if shared:
                return {
                    "relation": "answers_open_question",
                    "expected_role": question.wh_role,
                    "shared_concepts": shared,
                }

        # Вопрос, адресованный собеседнику, может получить краткий ответ
        # о его состоянии без повторения предметных слов вопроса:
        # «Как ты себя чувствуешь?» — «Хорошо».
        question_targets_user = any(
            getattr(ref, "kind", None) == "speaker"
            for ref in (
                getattr(question, "subj", None),
                getattr(question, "experiencer", None),
            )
            if ref is not None
        )
        if question_targets_user and question.wh_role in {"manner", "property", "pred"}:
            for answer, shared in matches:
                answer_subject = getattr(answer, "subj", None)
                answer_experiencer = getattr(answer, "experiencer", None)
                personal_kinds = {"speaker", "self"}
                subject_kind = getattr(answer_subject, "kind", None)
                experiencer_kind = getattr(answer_experiencer, "kind", None)

                # Явный другой предмет в роли подлежащего нельзя превращать
                # в ответ о состоянии собеседника: «Как ты?» — «Кит дышит».
                has_other_subject = (
                    answer_subject is not None
                    and subject_kind not in personal_kinds
                )
                if has_other_subject:
                    continue

                personal_answer = (
                    subject_kind in personal_kinds
                    or experiencer_kind in personal_kinds
                )
                has_state_content = bool(
                    getattr(answer, "pred", "")
                    or getattr(answer, "nominal", None)
                    or getattr(answer, "nominal_properties", [])
                )
                # Эллиптический ответ («хорошо», «не очень») допустим,
                # если в нём нет явно названного другого участника.
                implicit_state_answer = (
                    answer_subject is None
                    and answer_experiencer is None
                    and has_state_content
                )
                if (personal_answer or implicit_state_answer) and has_state_content:
                    return {
                        "relation": "possible_answer",
                        "expected_role": question.wh_role,
                        "shared_concepts": shared,
                        "answer_kind": "personal_state",
                        "confidence": 0.68 if personal_answer else 0.46,
                    }

        # Для вопросов без предметного якоря допустима только слабая связь:
        # наличие содержательного ответа ещё не доказывает, что он относится
        # именно к этому вопросу.
        if not q_anchors and question.wh_role in {"manner", "time", "cause", "purpose"}:
            return {
                "relation": "possible_answer",
                "expected_role": question.wh_role,
                "shared_concepts": [],
                "confidence": 0.3,
            }
        return None
