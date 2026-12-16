"""One frozen CatBoost over the union of historical and template candidates."""
from .canonical import canonical_text
from .history_features import CATEGORICAL, NAMES
from .history_patterns import attributes
from .template_routes import TemplateRoutes, expanded_entries
from .variable_sizes import VariableSizeModelMatcher


def score_entries(matcher, text, entries):
    from catboost import Pool
    ranked = [matcher.reference.rank(text, e) for e in entries]
    if not ranked:
        return []
    vectors = [matcher.builder.vector(text, c, c) for c in ranked]
    scores = matcher.model.predict_proba(Pool(vectors,
        cat_features=list(range(len(CATEGORICAL))), feature_names=NAMES))[:, 1]
    result = [{**c, 'historical_rule_score': c['score'],
               'rule_score_breakdown': c['score_breakdown'],
               'score': float(s), 'score_kind': 'history_model_score',
               'model_retrained': False,
               'score_breakdown': [{'code': 'catboost', 'points': float(s),
                    'explanation': 'Прежние веса v3 на расширенном пуле; не вероятность пригодности.'}]}
              for c, s in zip(ranked, scores)]
    return sorted(result, key=lambda c: (-c['score'], canonical_text(c['text'])))


class TemplateExperimentMatcher:
    backend = 'template_experiment'

    def __init__(self, directory, groups=None, scope='train'):
        self.model_matcher = VariableSizeModelMatcher(directory, groups=groups, scope=scope)
        self.router = TemplateRoutes(self.model_matcher.train)
        self.scope = scope

    def match(self, text, top_k=5):
        entries = expanded_entries(self.model_matcher.reference, self.router, text)
        ranked = score_entries(self.model_matcher, text, entries)
        return {'request': text, 'attributes': attributes(text).to_dict(),
            'backend': self.backend, 'history_scope': self.scope,
            'model_retrained': False, 'experimental_templates': True,
            'status': 'low_confidence' if ranked else 'not_found',
            'candidate_count': len(ranked), 'candidates': ranked[:top_k]}
