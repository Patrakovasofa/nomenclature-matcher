"""Existing broad ranking plus explicitly reserved novel strength hypotheses."""
from .attribute_mutations import StrengthMutationGenerator, append_to_vacant_tail
from .attribute_profile import attribute_hypotheses, attribute_profile
from .broad_experiment import BroadExperimentMatcher, broad_scores
from .canonical import canonical_text


class MutationExperimentMatcher:
    backend = 'strength_hypothesis_tail'

    def __init__(self, directory, groups=None, scope='train'):
        self.parent = BroadExperimentMatcher(directory, groups=groups, scope=scope)
        self.router = StrengthMutationGenerator(self.parent.model_matcher.train)
        self.scope = scope

    def match(self, text, top_k=20):
        baseline = self.parent.match(text, 10000)['candidates']
        raw = self.router.generate(text)
        proposals = broad_scores(self.parent.model_matcher, text, raw)
        proposals.sort(key=lambda c: (-c['score'], -c['carrier_support_requests'],
                                     -c['identity_support_requests'], canonical_text(c['text'])))
        for c in proposals:
            c['attribute_profile_v2'] = attribute_profile(c['text']).to_dict()
            c['ranking_policy'] = 'vacant_positions_5_to_20_only'
            c['feature_parser_unchanged'] = True
        candidates, withheld = append_to_vacant_tail(baseline, proposals)
        return {'request': text, 'backend': self.backend, 'history_scope': self.scope,
            'attribute_profile_v2': attribute_profile(text).to_dict(),
            'ambiguous_attribute_hypotheses': attribute_hypotheses(text),
            'ranking_policy': 'old ranks unchanged; new proposals only in vacant positions 5-20',
            'model_retrained': False, 'model_feature_parser_changed': False,
            'status': 'low_confidence' if candidates or proposals else 'not_found',
            'baseline_candidate_count': len(baseline), 'hypothesis_count': len(proposals),
            'displayed_hypothesis_count': len(candidates) - len(baseline),
            'candidate_count': len(candidates), 'candidates': candidates[:top_k],
            'withheld_hypotheses_reason': ('need_four_old_candidates' if len(baseline) < 4 else 'reserved_tail_full') if withheld else None,
            'withheld_hypotheses': withheld}
