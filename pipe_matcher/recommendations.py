"""Historical recommendations with mined evidence; no synthetic product descriptions."""
from collections import defaultdict
from pathlib import Path

from .canonical import canonical_text
from .data import load
from .history_patterns import PatternBook, attributes, display, stable_id
from .parsing import normalize
from .rules import RulesMatcher, method_rule

ROOT = Path(__file__).resolve().parents[1]


class RecommendationMatcher(RulesMatcher):
    backend = 'recommendations'
    candidate_policy = 'observed_products_exact_family_size'
    parse_fn = staticmethod(attributes)

    def __init__(self, groups, scope='train', recommendation_config=None, candidate_policy='observed_products_exact_family_size'):
        self.recommendation_config = recommendation_config or load(ROOT / 'config/recommendations_v1.json')
        if self.recommendation_config['automatic_acceptance_enabled']:
            raise ValueError('Автоматическое принятие рекомендаций не проверено.')
        # Reuse the fixed, previously evaluated scoring baseline without changing it.
        super().__init__(groups)
        if candidate_policy not in ('observed_products_exact_family_size', 'v4'):
            raise ValueError('Неизвестная политика кандидатов рекомендаций.')
        self.candidate_policy = candidate_policy
        self.book = PatternBook(self.train, scope, self.recommendation_config['minimum_support_requests'])
        self.history_scope = scope; self.scope = scope
        self.exact = defaultdict(dict); self.product_evidence = defaultdict(list)
        self.catalogue = {}; self.index = defaultdict(list)
        for p in self.book.pairs:
            a = attributes(p['offered'])
            key = canonical_text(p['offered'])
            self.exact[normalize(p['request'])][key] = p
            if not a.valid: continue
            self.product_evidence[key].append(p['id'])
            entry = self.catalogue.setdefault(key, {'text': p['offered'], 'source': 'history',
                                                    'provenance': [], 'requires_expert_review': True})
            if p['request_id'] not in entry['provenance']: entry['provenance'].append(p['request_id'])
        for key, entry in sorted(self.catalogue.items()):
            a = attributes(entry['text'])
            self.index[(a.family, a.size)].append(entry)
        self.fingerprint = stable_id({'base': self.fingerprint, 'config': self.recommendation_config,
                                      'scope': scope, 'groups': self.train, 'candidate_policy': candidate_policy})

    @classmethod
    def from_directory(cls, directory, config=None):
        groups = load(Path(directory) / 'train.json')
        history = ROOT / 'reports/history_patterns_final_v2/groups.json'
        if history.exists():
            index = {g['id']: g for g in load(history)}
            if all(g['id'] in index and set(g['targets']) == set(index[g['id']]['targets']) for g in groups):
                groups = [index[g['id']] for g in groups]
        return cls(groups, scope='train', recommendation_config=config)

    @classmethod
    def from_history(cls, groups_path):
        return cls(load(groups_path), scope='all_history')

    def candidates(self, text):
        if self.candidate_policy == 'v4': return self.generator.get(text)
        q = attributes(text)
        if not q.valid: return []
        return [dict(c) for c in self.index.get((q.family, q.size), [])]

    def rank(self, text, entry):
        q, c = attributes(text), attributes(entry['text'])
        w = self.config['weights']; breakdown = []; notes = []; conflicts = []

        def add(code, points, explanation):
            breakdown.append({'code': code, 'points': points, 'explanation': explanation})
            if code != 'bm25': notes.append(explanation)

        lexical = self.bm25.score(text, entry['text'])
        add('bm25', w['bm25'] * lexical / (1 + lexical), 'Текстовое сходство BM25.')
        if q.manufacturing and q.manufacturing == c.manufacturing:
            add('same_method', w['same_method'], 'Способ изготовления совпадает.')
        elif method_rule(q, c, self.config):
            add('welded_to_seamless', w['welded_to_seamless'], 'Предметное правило предложения: электросварная → бесшовная при диаметре менее 530 мм.')
        elif q.manufacturing and c.manufacturing:
            add('other_method_change', w['other_method_change'], 'Способ изготовления отличается.')
        for field, label in [('strength', 'Прочность'), ('group', 'Группа'), ('connection', 'Соединение'), ('steel_grades', 'Сталь')]:
            a, b = getattr(q, field), getattr(c, field)
            if not a: continue
            same = bool(set(a) & set(b)) if isinstance(a, tuple) else a == b
            points = w['same_attribute'] if same else w['conflicting_attribute'] if b else w['unknown_attribute']
            note = label + ': ' + ('совпадает.' if same else 'отличается.' if b else 'не указано в предложении.')
            add(field, points, note)
            if b and not same: conflicts.append(note)
        if set(q.excluded_steel_grades) & set(c.steel_grades):
            add('excluded_steel', w['excluded_steel'], 'Предложение содержит исключённую заявкой марку стали.')
            conflicts.append('Предложение содержит исключённую марку стали.')
        if q.standards:
            add('standards', w['standard_overlap'] * len(set(q.standards) & set(c.standards)) / len(q.standards),
                'Совпадение обозначений стандартов; эквивалентность разных стандартов не утверждается.')
        for field, label in [('coatings', 'Покрытие'), ('insulation', 'Изоляция'), ('impact_requirements', 'Ударная вязкость')]:
            a, b = getattr(q, field), getattr(c, field)
            if not a: continue
            same = set(a) <= set(b)
            add(field, w['condition_match'] if same else w['condition_conflict'] if b else w['unknown_attribute'],
                label + ': ' + ('распознанная запись совпадает.' if same else 'соответствие не подтверждено.'))
        result = {**entry, 'score': sum(e['points'] for e in breakdown), 'score_breakdown': breakdown,
                  'attributes': c.to_dict(), 'conflicts': conflicts, 'requires_expert_review': True,
                  'changes': {field: {'request': getattr(q, field), 'candidate': getattr(c, field)}
                              for field in ('strength', 'group', 'manufacturing', 'connection', 'standards', 'requirements',
                                            'steel_grades', 'excluded_steel_grades', 'coatings', 'insulation', 'impact_requirements')
                              if getattr(q, field) != getattr(c, field)},
                  'review_notes': [*entry.get('review_notes', []), *notes,
                     'Рекомендация по историческим наблюдениям. Наличие и техническая допустимость не подтверждены.']}
        matches = self.book.matching_rules(q, c)
        repeated = []
        if matches:
            # Correlated field rules are averaged, not blindly added together.
            points = self.recommendation_config['association_weight'] * sum(r['observed_frequency'] for r in matches) / len(matches)
            result['score'] += points
            result['score_breakdown'].append({'code': 'historical_associations', 'points': points,
                'explanation': 'Средняя наблюдавшаяся частота повторяющихся переходов; не вероятность технической допустимости.'})
        for r in matches:
            note = (f"По истории: {r['label']} {display(r['before'])} → {display(r['after'])}: "
                    f"{r['support_requests']}/{r['known_outcome_requests']} уникальных заявок "
                    f"с известным результатом ({r['observed_frequency']:.1%}).")
            result['review_notes'].append(note)
            repeated.append({k: r[k] for k in ('id', 'field', 'before', 'after', 'context', 'support_requests',
                'known_outcome_requests', 'unknown_outcome_requests', 'observed_frequency', 'observed_sizes', 'data_scope')})
        key = canonical_text(entry['text'])
        exact = self.exact.get(normalize(text), {}).get(key)
        if exact:
            points = self.recommendation_config['exact_historical_request_bonus']
            result['score'] += points
            result['score_breakdown'].append({'code': 'exact_historical_request', 'points': points,
                'explanation': 'Именно для такой заявки эта позиция уже предлагалась в загруженной истории.'})
            result['review_notes'].append('Для такой же заявки предложение найдено в исходной истории.')
        samples = self.product_evidence.get(key, [])
        samples = sorted(samples, key=lambda uid: (self.book.pair_index[uid]['request_id'] != (exact or {}).get('request_id'), uid))
        result['historical_evidence'] = [{k: self.book.pair_index[uid][k] for k in ('request', 'offered', 'sources', 'request_id')}
                                         for uid in samples[:3]]
        result['matched_patterns'] = repeated
        result['history_scope'] = self.scope
        result['history_match_kind'] = 'same_request' if exact else 'other_requests'
        result['score_kind'] = 'recommendation_points'
        return result

    def match(self, text, top_k=5):
        result = super().match(text, top_k)
        result['score_kind'] = 'recommendation_points'
        result['history_scope'] = self.scope
        result['attributes'] = attributes(text).to_dict()
        result['attribute_recommendations'] = self.book.attribute_advice(attributes(text))
        # Keep size-changing historical observations separate from strict candidates.
        exceptions = [p for p in self.exact.get(normalize(text), {}).values() if p['scope'] != 'same_size']
        result['historical_exceptions'] = [{k: p[k] for k in ('request', 'offered', 'scope', 'sources')}
                                            for p in exceptions[:5]]
        return result
