"""One saved CatBoost over historical features, sharing the recommendation candidate pool."""
from pathlib import Path
import hashlib

from .canonical import canonical_text
from .data import load
from .history_features import CATEGORICAL, HistoryFeatureBuilder, NAMES
from .history_patterns import attributes, stable_id
from .recommendations import RecommendationMatcher


class HistoryModelMatcher:
    backend = 'learned_recommendations'
    parse_fn = staticmethod(attributes)

    def __init__(self, directory, groups=None, scope='train', candidate_policy='observed_products_exact_family_size'):
        from catboost import CatBoostClassifier
        self.directory = Path(directory)
        training = load(self.directory / 'training.json')
        if training.get('architecture') != 'historical_features_v1' or training['config']['automatic_acceptance_enabled']:
            raise ValueError('Неверная модель исторических признаков или включено автоматическое принятие.')
        self.reference = RecommendationMatcher(load(self.directory / 'train.json') if groups is None else groups,
                                                scope=scope, candidate_policy=candidate_policy)
        self.builder = HistoryFeatureBuilder(self.reference)
        self.train = self.reference.train; self.book = self.reference.book
        self.generator = self.reference.generator; self.scope = scope; self.history_scope = scope
        self.candidate_policy = candidate_policy
        self.model = CatBoostClassifier()
        runtime = load(self.directory / 'runtime_manifest.json')
        if hashlib.sha256((self.directory / 'model.cbm').read_bytes()).hexdigest() != runtime['model_sha256']:
            raise ValueError('Контрольная сумма обученной модели не совпадает.')
        self.model.load_model(str(self.directory / 'model.cbm'))
        if self.model.feature_names_ != NAMES:
            raise ValueError('Схема новых исторических признаков несовместима с моделью.')
        self.fingerprint = stable_id({'model': load(self.directory / 'runtime_manifest.json')['model_sha256'],
                                      'reference': self.reference.fingerprint, 'features': NAMES})

    @classmethod
    def from_directory(cls, directory, history=None, candidate_policy='observed_products_exact_family_size'):
        return cls(directory, groups=load(history) if history else None,
                   scope='all_history' if history else 'train', candidate_policy=candidate_policy)

    def match(self, text, top_k=5):
        from catboost import Pool
        result = self.reference.match(text, 10000)
        candidates = result['candidates']
        result['backend'] = self.backend; result['score_kind'] = 'history_model_score'
        if not candidates: return result
        vectors = [self.builder.vector(text, c, c) for c in candidates]
        scores = self.model.predict_proba(Pool(vectors, cat_features=list(range(len(CATEGORICAL))), feature_names=NAMES))[:, 1]
        updated = []
        for c, score in zip(candidates, scores):
            updated.append({**c, 'historical_rule_score': c['score'], 'rule_score_breakdown': c['score_breakdown'],
                'score': float(score), 'score_kind': 'history_model_score',
                'score_breakdown': [{'code': 'catboost', 'points': float(score),
                    'explanation': 'Оценка CatBoost для ранжирования; не вероятность технической допустимости.'}],
                'review_notes': ['Порядок выбран одной моделью CatBoost. Ниже — исторические основания, а не числовые вклады модели.',
                                 *c['review_notes']]})
        updated.sort(key=lambda c: (-c['score'], canonical_text(c['text'])))
        result['candidates'] = updated[:top_k]
        return result
