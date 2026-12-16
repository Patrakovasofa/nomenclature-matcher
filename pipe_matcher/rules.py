"""Train-only catalogue, literal attributes, BM25 and explainable fixed rules. No fit."""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re

from .attributes_extended import parse_extended
from .candidates_v4 import AttributeGenerator
from .canonical import canonical_context, canonical_text
from .data import load

ROOT = Path(__file__).resolve().parents[1]


def tokens(text):
    return re.findall(r'[а-яa-z0-9]+', canonical_text(text))


class BM25:
    def __init__(self, documents, k1=1.2, b=.75):
        documents = [tokens(t) for t in documents]
        self.k1, self.b = k1, b
        self.average = sum(map(len, documents)) / len(documents) if documents else 1.0
        self.average = self.average or 1.0
        df = Counter(t for doc in documents for t in set(doc))
        n = len(documents)
        self.idf = {t: math.log(1 + (n - count + .5) / (count + .5)) for t, count in df.items()}

    def score(self, query, document):
        words = tokens(document); counts = Counter(words)
        norm = self.k1 * (1 - self.b + self.b * len(words) / self.average)
        return sum(self.idf.get(t, 0) * counts[t] * (self.k1 + 1) / (counts[t] + norm)
                   for t in set(tokens(query)) if counts[t])


def method_rule(query, candidate, config):
    rule = config['welded_to_seamless']
    return bool(rule['enabled'] and query.valid and candidate.valid and query.family == 'НГП'
                and candidate.family == query.family and candidate.size == query.size
                and query.manufacturing == 'электросварная' and candidate.manufacturing == 'бесшовная'
                and Decimal(query.diameter) < Decimal(str(rule['diameter_less_than_mm'])))


class RulesMatcher:
    parse_fn = staticmethod(parse_extended)
    backend = 'rules'

    def __init__(self, train, config=None):
        self.config = load(ROOT / 'config/rules_v1.json') if config is None else config
        if self.config.get('automatic_acceptance_enabled'):
            raise ValueError('Автоматическое принятие правил не проверено.')
        self.train = list(train)
        self.generator = AttributeGenerator(self.train)
        self.catalogue = {}
        self.index = defaultdict(list)
        self.routes = defaultdict(lambda: defaultdict(set))
        # Product observations are independent of whether the historical source
        # request had the same dimensions. New queries still require exact size.
        for group in self.train:
            q = parse_extended(group['text'])
            for text in group['targets']:
                c = parse_extended(text)
                if not c.valid:
                    continue
                key = canonical_text(text)
                entry = self.catalogue.setdefault(key, {'text': text, 'source': 'history', 'provenance': []})
                if group['id'] not in entry['provenance']:
                    entry['provenance'].append(group['id'])
                if q.valid and q.family == c.family and q.size == c.size:
                    self.routes[canonical_context(group['text'])][canonical_context(text)].add(group['id'])
        for key in sorted(self.catalogue):
            entry = self.catalogue[key]; a = parse_extended(entry['text'])
            entry['provenance'].sort()
            self.index[(a.family, a.size)].append(entry)
        self.bm25 = BM25(sorted(self.catalogue), **self.config['bm25'])
        self.fingerprint = hashlib.sha256(json.dumps({'config': self.config, 'train': self.train},
                                                    ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @classmethod
    def from_directory(cls, directory, config=None):
        return cls(load(Path(directory) / 'train.json'), config)

    def candidates(self, text):
        q = self.parse_fn(text)
        if not q.valid:
            return []
        out = {canonical_text(c['text']): dict(c) for c in self.generator.get(text)}
        for c in self.index.get((q.family, q.size), []):
            out.setdefault(canonical_text(c['text']), dict(c))
        # Never truncate alphabetically before scoring. The v4 synthetic budget
        # remains unchanged; all real catalogue observations at this size compete.
        return [out[k] for k in sorted(out)]

    def rank(self, text, entry):
        q, c = self.parse_fn(text), self.parse_fn(entry['text'])
        w = self.config['weights']; evidence = []; conflicts = []

        def add(code, value, explanation):
            evidence.append({'code': code, 'points': value, 'explanation': explanation})

        lexical = self.bm25.score(text, entry['text'])
        add('bm25', w['bm25'] * lexical / (1 + lexical), 'Текстовое сходство BM25; баллы не являются вероятностью.')
        route_ids = sorted(self.routes.get(canonical_context(text), {}).get(canonical_context(entry['text']), set()))
        if route_ids:
            add('observed_route', w['observed_route'], 'Полный переход описаний без основного размера встречался в train.')
        if q.manufacturing and q.manufacturing == c.manufacturing:
            add('same_method', w['same_method'], 'Способ изготовления совпадает.')
        elif method_rule(q, c, self.config):
            add('welded_to_seamless', w['welded_to_seamless'],
                f"Правило предложения: электросварная → бесшовная, диаметр менее {self.config['welded_to_seamless']['diameter_less_than_mm']} мм; размер сохранён.")
        elif q.manufacturing and c.manufacturing:
            add('other_method_change', w['other_method_change'], 'Способ изготовления отличается; применимого предметного правила нет.')
        for key, label in [('strength', 'Прочность'), ('group', 'Группа'), ('connection', 'Соединение')]:
            a, b = getattr(q, key), getattr(c, key)
            if a:
                value = w['same_attribute'] if a == b else w['conflicting_attribute'] if b else w['unknown_attribute']
                note = f'{label}: ' + ('совпадает.' if a == b else 'отличается.' if b else 'у кандидата не указано.')
                add(key, value, note)
                if b and a != b:
                    conflicts.append(note)
        if q.standards:
            overlap = len(set(q.standards) & set(c.standards)) / len(q.standards)
            add('standards', w['standard_overlap'] * overlap, 'Доля совпавших обозначений стандартов; разные ГОСТ не объявляются эквивалентными.')
        if q.steel_grades:
            overlap = bool(set(q.steel_grades) & set(c.steel_grades))
            value = w['steel_overlap'] if overlap else w['steel_conflict'] if c.steel_grades else w['unknown_attribute']
            add('steel', value, 'Марка стали: ' + ('есть совпадение.' if overlap else 'отличается.' if c.steel_grades else 'у кандидата не распознана.'))
            if c.steel_grades and not overlap:
                conflicts.append('Марка стали не совпадает с распознанными марками заявки.')
        forbidden = set(q.excluded_steel_grades) & set(c.steel_grades)
        if forbidden:
            add('excluded_steel', w['excluded_steel'], 'В кандидате присутствует исключённая заявкой марка стали.')
            conflicts.append('Заявка исключает марку стали кандидата.')
        for key, label in [('coatings', 'Покрытие'), ('insulation', 'Изоляция'), ('impact_requirements', 'Ударная вязкость')]:
            a, b = getattr(q, key), getattr(c, key)
            if a:
                matched = set(a) <= set(b)
                add(key, w['condition_match'] if matched else w['condition_conflict'] if b else w['unknown_attribute'],
                    f'{label}: ' + ('распознанная запись совпадает.' if matched else 'соответствие не подтверждено.'))
        changes = {key: {'request': getattr(q, key), 'candidate': getattr(c, key)}
                   for key in ['strength', 'group', 'manufacturing', 'connection', 'standards', 'requirements',
                               'steel_grades', 'coatings', 'insulation', 'impact_requirements']
                   if getattr(q, key) != getattr(c, key)}
        notes = list(entry.get('review_notes', []))
        notes.extend(item['explanation'] for item in evidence if item['code'] != 'bm25')
        notes.append('Предложение требует проверки всех условий и наличия. Баллы правил не являются вероятностью правильной замены.')
        return {**entry, 'score': sum(e['points'] for e in evidence), 'score_kind': 'rule_points',
                'attributes': c.to_dict(), 'changes': changes, 'score_breakdown': evidence,
                'ranking_route_provenance': route_ids, 'conflicts': conflicts, 'review_notes': notes,
                'requires_expert_review': True}

    def match(self, text, top_k=5):
        q = self.parse_fn(text)
        candidates = [self.rank(text, c) for c in self.candidates(text)]
        candidates.sort(key=lambda c: (-c['score'], canonical_text(c['text'])))
        return {'request': text, 'attributes': q.to_dict(), 'backend': self.backend, 'score_kind': 'rule_points',
                'status': 'low_confidence' if candidates else 'not_found',
                'reason': 'manual_review_required' if candidates else q.reason or 'no_candidates',
                'candidates': candidates[:top_k]}
