"""Conservative episodic grouping used by the legacy sleep pipeline.

Shared vocabulary is evidence of topical similarity, not evidence of causation.
This stage reports repeated-episode groups but does not write graph edges or
promote associations into knowledge.
"""

from collections import defaultdict
from typing import Dict, List, Set


class ConsolidationEngine:
    def __init__(self, causal_graph):
        # Kept for API compatibility. Graph mutation is deliberately excluded
        # until a group has semantic/action-result evidence.
        self.causal_graph = causal_graph

    def run(self, episodes: List[Dict]) -> int:
        """Return multi-episode candidate groups; never invent facts."""
        if not episodes:
            return 0
        clusters = self._cluster_episodes(episodes)
        return sum(1 for cluster in clusters.values() if len(cluster) >= 2)

    def _cluster_episodes(self, episodes: List[Dict]) -> Dict[int, List[Dict]]:
        """Greedy clustering: episodes sharing at least one concept join a cluster."""
        clusters: Dict[int, List[Dict]] = {}
        concept_to_cluster: Dict[str, int] = {}
        next_id = 0

        for ep in episodes:
            concepts = set(ep.get("concepts") or [])
            matched_ids = {
                concept_to_cluster[c]
                for c in concepts
                if c in concept_to_cluster
            }

            if not matched_ids:
                cid = next_id
                next_id += 1
                clusters[cid] = [ep]
                for c in concepts:
                    concept_to_cluster[c] = cid
            else:
                primary = min(matched_ids)
                clusters.setdefault(primary, []).append(ep)
                for c in concepts:
                    concept_to_cluster[c] = primary
                for other_id in matched_ids:
                    if other_id != primary and other_id in clusters:
                        for merged_ep in clusters.pop(other_id):
                            clusters[primary].append(merged_ep)
                        for c, cid in list(concept_to_cluster.items()):
                            if cid == other_id:
                                concept_to_cluster[c] = primary

        return {k: v for k, v in clusters.items() if v}

    def _shared_concepts(self, episodes: List[Dict]) -> Set[str]:
        if not episodes:
            return set()
        counts: Dict[str, int] = defaultdict(int)
        for ep in episodes:
            for c in ep.get("concepts") or []:
                counts[c] += 1
        threshold = max(1, len(episodes) // 2)
        return {c for c, n in counts.items() if n >= threshold}