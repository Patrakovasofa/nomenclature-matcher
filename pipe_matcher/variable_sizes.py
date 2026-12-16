"""Experimental removal of the size equality filter, using only observed product texts."""
from collections import defaultdict
from decimal import Decimal
import math

from .canonical import canonical_context, canonical_text
from .data import load
from .features import jaccard
from .history_features import CAT_FIELDS, COMPARE_FIELDS, HistoryFeatureBuilder, NAMES, cat, overlap, transition_stats
from .history_model import HistoryModelMatcher
from .history_patterns import RULE_FIELDS, attributes, stable_id
from .parsing import normalize
from .recommendations import RecommendationMatcher
from .rules import tokens

SIZE_POLICIES = ('strict', 'historical_routes', 'all_family')


class VariableSizeReference(RecommendationMatcher):
    def __init__(self, groups, scope='train'):
        super().__init__(groups, scope=scope)
        self.family_index = defaultdict(list); self.size_routes = defaultdict(list)
        for entry in self.catalogue.values(): self.family_index[attributes(entry['text']).family].append(entry)
        for pair in self.book.pairs:
            if pair['scope'] != 'size_change': continue
            q, c = attributes(pair['request']), attributes(pair['offered'])
            self.size_routes[(q.family, q.size, c.size)].append(pair)

    def candidates(self, text, policy='historical_routes'):
        if policy not in SIZE_POLICIES: raise ValueError('Неизвестный размерный режим.')
        q = attributes(text)
        if not q.valid: return []
        result = []
        for entry in self.family_index.get(q.family, []):
            c = attributes(entry['text'])
            same = q.size == c.size
            route = self.size_routes.get((q.family, q.size, c.size), [])
            if policy == 'strict' and not same: continue
            if policy == 'historical_routes' and not same and not route: continue
            result.append(dict(entry))
        return sorted(result, key=lambda c: canonical_text(c['text']))

    def rank(self, text, entry):
        result = super().rank(text, entry)
        q, c = attributes(text), attributes(entry['text'])
        changed = q.size != c.size
        route = self.size_routes.get((q.family, q.size, c.size), [])
        delta = {key: {'request': getattr(q, key), 'candidate': getattr(c, key),
                       'delta_mm': str(Decimal(getattr(c, key)) - Decimal(getattr(q, key)))}
                 for key in ('diameter', 'wall') if getattr(q, key) != getattr(c, key)}
        result['size_changed'] = changed; result['size_changes'] = delta
        result['size_transition_support_requests'] = len({p['request_id'] for p in route})
        result['size_transition_evidence'] = [{k: p[k] for k in ('request', 'offered', 'sources', 'request_id')}
                                               for p in sorted(route, key=lambda p: p['id'])[:3]]
        for key, value in delta.items(): result['changes'][key] = {k: value[k] for k in ('request', 'candidate')}
        if changed:
            note = f'Другой размер: {q.diameter} × {q.wall} → {c.diameter} × {c.wall} мм.'
            support = result['size_transition_support_requests']
            note += f' Такой переход встречался в {support} уникальных заявках текущей базы.' if support else ' Пример такого размерного перехода в текущей базе не найден.'
            result['review_notes'] = [note, 'Экспериментальный размерный вариант: соответствие условиям эксплуатации не подтверждено.', *result['review_notes']]
        return result


class VariableSizeFeatures(HistoryFeatureBuilder):
    def vector(self, query, entry, ranked=None):
        q, c = attributes(query), attributes(entry['text'])
        if q.size == c.size: return super().vector(query, entry, ranked)
        if not q.valid or not c.valid or q.family != c.family:
            raise ValueError('Эксперимент допускает другой размер, но требует распознанный вид и положительные размеры.')
        # Same 133-feature definition as the frozen model, with only the equality
        # guard relaxed. The query size is never rewritten to pretend equality.
        ranked = self.matcher.rank(query, entry) if ranked is None else ranked
        categorical = [q.family] + [cat(getattr(a, field)) for field in CAT_FIELDS for a in (q, c)]
        qs, cs = normalize(query), normalize(entry['text'])
        chars = lambda s: [s[i:i + 3] for i in range(max(0, len(s) - 2))]
        evidence = self.requests.get(canonical_text(entry['text']), {})
        nearest = max((jaccard(tokens(query), tokens(text)) for text in evidence.values()), default=0)
        lexical = self.matcher.bm25.score(query, entry['text'])
        rule_score = ranked['score'] - sum(e['points'] for e in ranked['score_breakdown'] if e['code'] == 'exact_historical_request')
        numeric = [float(q.diameter), float(q.wall), lexical / (1 + lexical),
                   jaccard(tokens(qs), tokens(cs)), jaccard(chars(qs), chars(cs)), rule_score,
                   len(evidence), len(self.templates.get(canonical_context(entry['text']), set())), nearest,
                   int(bool(set(q.excluded_steel_grades) & set(c.steel_grades)))]
        for field in COMPARE_FIELDS:
            a, b = getattr(q, field), getattr(c, field)
            numeric += [int(bool(a)), int(bool(b)), overlap(a, b)]
        for field in RULE_FIELDS: numeric += transition_stats(self.matcher.book, q, c, field)
        if len(categorical + numeric) != len(NAMES) or not all(math.isfinite(x) for x in numeric):
            raise ValueError('Неверная схема экспериментальных признаков.')
        return categorical + numeric


class SizePolicyView:
    def __init__(self, matcher, policy):
        self.matcher, self.size_policy = matcher, policy
        self.candidate_policy = 'experimental_sizes_' + policy
        self.fingerprint = stable_id({'parent': matcher.fingerprint, 'policy': policy})

    def __getattr__(self, name): return getattr(self.matcher, name)
    def match(self, text, top_k=5): return self.matcher.match(text, top_k, self.size_policy)


class VariableSizeModelMatcher(HistoryModelMatcher):
    backend = 'experimental_sizes'
    size_policies = SIZE_POLICIES

    def __init__(self, directory, groups=None, scope='train', size_policy='historical_routes'):
        if size_policy not in SIZE_POLICIES: raise ValueError('Неизвестный размерный режим.')
        super().__init__(directory, groups=groups, scope=scope)
        self.reference = VariableSizeReference(self.train, scope=scope)
        self.builder = VariableSizeFeatures(self.reference)
        self.book = self.reference.book; self.generator = self.reference.generator
        self.size_policy = size_policy; self.candidate_policy = 'experimental_sizes_' + size_policy
        self.fingerprint = stable_id({'parent': self.fingerprint, 'extension': 'variable-sizes-v1', 'policy': size_policy})

    @classmethod
    def from_directory(cls, directory, history=None, size_policy='historical_routes'):
        return cls(directory, groups=load(history) if history else None,
                   scope='all_history' if history else 'train', size_policy=size_policy)

    def for_policy(self, policy):
        if policy not in SIZE_POLICIES: raise ValueError('Неизвестный размерный режим.')
        return SizePolicyView(self, policy)

    def match(self, text, top_k=5, size_policy=None):
        from catboost import Pool
        from .history_features import CATEGORICAL
        policy = self.size_policy if size_policy is None else size_policy
        q = attributes(text)
        ranked = [self.reference.rank(text, c) for c in self.reference.candidates(text, policy)]
        if ranked:
            scores = self.model.predict_proba(Pool([self.builder.vector(text, c, c) for c in ranked],
                cat_features=list(range(len(CATEGORICAL))), feature_names=NAMES))[:, 1]
            ranked = [{**c, 'historical_rule_score': c['score'], 'rule_score_breakdown': c['score_breakdown'],
                       'score': float(score), 'score_kind': 'history_model_score',
                       'model_size_change_extrapolation': c['size_changed'],
                       'score_breakdown': [{'code': 'catboost', 'points': float(score),
                           'explanation': 'Те же веса v3; модель обучалась на одинаковых размерах. Другие размеры — эксперимент.'}]}
                      for c, score in zip(ranked, scores)]
            ranked.sort(key=lambda c: (-c['score'], canonical_text(c['text'])))
        return {'request': text, 'attributes': q.to_dict(), 'backend': self.backend,
                'history_scope': self.scope, 'size_policy': policy, 'score_kind': 'history_model_score',
                'experimental_size_changes': policy != 'strict', 'model_retrained': False,
                'status': 'low_confidence' if ranked else 'not_found',
                'reason': 'manual_review_required' if ranked else q.reason or 'no_candidates',
                'candidate_count': len(ranked), 'candidates': ranked[:top_k],
                'attribute_recommendations': self.book.attribute_advice(q),
                'historical_exceptions': [{k: p[k] for k in ('request', 'offered', 'scope', 'sources')}
                   for p in self.reference.exact.get(normalize(text), {}).values()
                   if p['scope'] not in ('same_size', 'size_change') or (policy == 'strict' and p['scope'] == 'size_change')]}
