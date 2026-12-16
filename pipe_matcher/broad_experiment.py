"""Explicit experiment: one existing model over retained and broader candidates."""
from .broad_routes import BroadRoutes, broad_entries
from .canonical import canonical_text
from .product_profile import profile
from .template_experiment import TemplateExperimentMatcher, score_entries


def broad_scores(matcher, text, entries):
    prepared = profile(text).feature_text
    adapted = []
    originals = {}
    for entry in entries:
        feature_entry = {**entry, 'text': profile(entry['text']).feature_text}
        key = canonical_text(feature_entry['text'])
        if key in originals and canonical_text(originals[key]['text']) != canonical_text(entry['text']):
            # Formatting repairs may merge aliases, never fabricate extra candidates.
            continue
        originals[key] = entry
        adapted.append(feature_entry)
    ranked = score_entries(matcher, prepared, adapted)
    result = []
    for c in ranked:
        original = originals[canonical_text(c['text'])]
        result.append({**c, 'text': original['text'], 'query_conditions_text': text,
            'product_profile': profile(original['text']).to_dict(),
            'legacy_feature_formatting_repaired': prepared != text or c['text'] != original['text'],
            'requirements_comparison': original['requirements_comparison'],
            'requires_expert_review': True, 'engineering_approved': False,
            'inventory_confirmed': False})
    return sorted(result, key=lambda c: (-c['score'], canonical_text(c['text'])))


class BroadExperimentMatcher:
    backend = 'broad_routes_experiment'

    def __init__(self, directory, groups=None, scope='train'):
        self.parent = TemplateExperimentMatcher(directory, groups=groups, scope=scope)
        self.model_matcher = self.parent.model_matcher
        self.router = BroadRoutes(self.model_matcher.train)
        self.scope = scope

    def entries(self, text):
        return broad_entries(self.model_matcher.reference, self.parent.router, self.router, text)

    def match(self, text, top_k=5):
        candidates = broad_scores(self.model_matcher, text, self.entries(text))
        return {'request': text, 'backend': self.backend, 'history_scope': self.scope,
            'product_profile': profile(text).to_dict(), 'model_retrained': False,
            'experimental_broad_contexts': True, 'candidate_count': len(candidates),
            'status': 'low_confidence' if candidates else 'not_found',
            'candidates': candidates[:top_k]}
