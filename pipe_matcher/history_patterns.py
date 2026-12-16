"""Exhaustive historical transition ledger and descriptive, directional association rules."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import re

from .attributes_extended import parse_extended
from .canonical import canonical_text
from .parsing import normalize, split_replacements, SIZE

FIELDS = ('family', 'diameter', 'wall', 'manufacturing', 'strength', 'group', 'connection',
          'steel_grades', 'excluded_steel_grades', 'standards', 'coatings', 'insulation', 'impact_requirements')
RULE_FIELDS = tuple(k for k in FIELDS if k not in ('family', 'diameter', 'wall', 'excluded_steel_grades'))
LABELS = {'family': 'Вид трубы', 'diameter': 'Диаметр', 'wall': 'Стенка',
          'manufacturing': 'Изготовление', 'strength': 'Прочность', 'group': 'Группа',
          'connection': 'Соединение', 'steel_grades': 'Сталь', 'excluded_steel_grades': 'Исключённая сталь',
          'standards': 'Стандарты', 'coatings': 'Покрытие', 'insulation': 'Изоляция',
          'impact_requirements': 'Ударная вязкость'}
CONTEXTS = ((), ('manufacturing',), ('standards',), ('manufacturing', 'strength'))


def stable_id(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def display(value):
    return '; '.join(map(str, value)) if isinstance(value, (list, tuple)) else str(value or 'не указано')


@lru_cache(maxsize=20000)
def attributes(text):
    normalized = canonical_text(text)
    # A missing delimiter after a standard's year must not turn KCU into part
    # of its identifier. This is formatting repair, not standard equivalence.
    normalized = re.sub(r'(?<=\d)(?=kc[uv]\b)', ' ', normalized)
    base = parse_extended(normalized)
    # A dimension such as 73х5 is not a steel grade. Keep the frozen old parser
    # reproducible; this correction belongs to the new recommendation parser.
    without_sizes = SIZE.sub(' ', normalize(text))
    steel = parse_extended(without_sizes)
    grades = set(steel.steel_grades)
    # Plain carbon grades are recognized only after an explicit steel label or
    # the formal В-20 / Б-20 designation, never from arbitrary numeric prose.
    grades.update(re.findall(r'(?:сталь\s*(?:марки\s*)?|(?<!\w)[абв]-)(10|15|20|25|30|35|40|45)(?!\d)', without_sizes))
    standards = tuple(sorted(set(s.rstrip('.,;') for s in base.standards)))
    return replace(base, steel_grades=tuple(sorted(grades)), excluded_steel_grades=steel.excluded_steel_grades,
                   standards=standards)


def freeze(value):
    return tuple(value) if isinstance(value, (list, tuple)) else value


def source_ref(row):
    return {k: row[k] for k in ('year', 'sheet', 'row')}


def groups_from_rows(rows):
    groups = {}
    for row in rows:
        key = normalize(row['request']); uid = hashlib.sha256(key.encode()).hexdigest()
        g = groups.setdefault(uid, {'id': uid, 'text': row['request'], 'targets': set(),
                                   'provenance': [], 'target_provenance': {}, 'years': set()})
        ref = source_ref(row)
        g['provenance'].append(ref); g['years'].add(row['year'])
        for target in split_replacements(row['replacement']):
            g['targets'].add(target)
            refs = g['target_provenance'].setdefault(canonical_text(target), [])
            if ref not in refs: refs.append(ref)
    result = []
    for uid in sorted(groups):
        g = groups[uid]; g['targets'] = sorted(g['targets']); g['years'] = sorted(g['years'])
        result.append(g)
    return result


def size_scope(q, c):
    if not q.valid or not c.valid: return 'unparsed_or_ambiguous'
    if q.family != c.family: return 'different_family'
    return 'same_size' if q.size == c.size else 'size_change'


def change(a, b):
    if not a and not b: return 'unknown_both'
    if not a: return 'not_specified_in_request'
    if not b: return 'not_specified_in_offer'
    return 'same' if a == b else 'different'


def pair_ledger(groups):
    pairs = []
    for group in groups:
        q = attributes(group['text']); targets = {}
        for target in group['targets']:
            targets.setdefault(canonical_text(target), target)
        for key, text in sorted(targets.items()):
            c = attributes(text)
            delta = {field: {'before': getattr(q, field), 'after': getattr(c, field),
                             'state': change(getattr(q, field), getattr(c, field))} for field in FIELDS}
            pairs.append({'id': stable_id([group['id'], key]), 'request_id': group['id'],
                          'request': group['text'], 'offered': text, 'family': q.family,
                          'scope': size_scope(q, c), 'request_attributes': asdict(q), 'offered_attributes': asdict(c),
                          'changes': delta,
                          'sources': group.get('target_provenance', {}).get(key, group.get('provenance', []) if len(targets) == 1 else []),
                          'request_sources': group.get('provenance', []),
                          'request_parse_reason': q.reason, 'offered_parse_reason': c.reason})
    return pairs


class PatternBook:
    """Counts distinct requests, not repeated source rows or alternative counts."""
    def __init__(self, groups, scope='train', minimum_support=3):
        self.groups = list(groups); self.scope = scope; self.minimum_support = minimum_support
        self.pairs = pair_ledger(self.groups)
        self.pair_index = {p['id']: p for p in self.pairs}
        self.request_pairs = defaultdict(list)
        for pair in self.pairs: self.request_pairs[pair['request_id']].append(pair)
        self.rules = []; self.index = defaultdict(list)
        self._mine()

    def _mine(self):
        # Each antecedent includes family + field's original value + a fixed context.
        # Unknown target outcomes are visible and excluded from the known denominator.
        conditions = defaultdict(set); known = defaultdict(set)
        outcomes = defaultdict(lambda: defaultdict(set)); evidence = defaultdict(lambda: defaultdict(set))
        ranges = defaultdict(lambda: defaultdict(set))
        for p in self.pairs:
            q, c = attributes(p['request']), attributes(p['offered'])
            if not q.valid or not c.valid or q.family != c.family: continue
            for field in RULE_FIELDS:
                before, after = freeze(getattr(q, field)), freeze(getattr(c, field))
                if not before: continue
                seen = set()
                for context_fields in CONTEXTS:
                    context_fields = tuple(k for k in context_fields if k != field)
                    if any(not getattr(q, k) for k in context_fields): continue
                    context = tuple((k, freeze(getattr(q, k))) for k in context_fields)
                    condition = (p['scope'], q.family, field, before, context)
                    if condition in seen: continue
                    seen.add(condition)
                    conditions[condition].add(p['request_id'])
                    if not after: continue
                    known[condition].add(p['request_id'])
                    outcomes[condition][after].add(p['request_id'])
                    evidence[condition][after].add(p['id'])
                    ranges[condition][after].add((q.diameter, q.wall))
        for condition in sorted(conditions, key=repr):
            scope, family, field, before, context = condition
            for after in sorted(outcomes[condition], key=repr):
                support = outcomes[condition][after]; denom = known[condition]
                ids = sorted(evidence[condition][after]); sizes = sorted(ranges[condition][after], key=lambda s: tuple(map(Decimal, s)))
                rule = {'id': stable_id([condition, after]), 'field': field, 'label': LABELS[field],
                        'family': family, 'size_scope': scope, 'before': before, 'after': after,
                        'context': dict(context), 'support_requests': len(support),
                        'condition_requests': len(conditions[condition]), 'known_outcome_requests': len(denom),
                        'unknown_outcome_requests': len(conditions[condition] - denom),
                        'observed_frequency': len(support) / len(denom),
                        'support_request_ids': sorted(support), 'other_outcome_request_ids': sorted(denom - support),
                        'pair_ids': ids, 'observed_sizes': sizes,
                        'observed_diameter_min': min(map(lambda s: Decimal(s[0]), sizes)).to_eng_string(),
                        'observed_diameter_max': max(map(lambda s: Decimal(s[0]), sizes)).to_eng_string(),
                        'status': 'repeated_observation' if len(support) >= self.minimum_support else 'sparse_observation',
                        'engineering_approved': False, 'data_scope': self.scope}
                self.rules.append(rule)
                self.index[(scope, family, field, before)].append(rule)
        self.rule_index = {r['id']: r for r in self.rules}

    def examples(self, rule, limit=3):
        return [{k: self.pair_index[uid][k] for k in ('request', 'offered', 'sources', 'request_id')}
                for uid in rule['pair_ids'][:limit]]

    def other_examples(self, rule, limit=2):
        pairs = [p for uid in rule['other_outcome_request_ids'] for p in self.request_pairs[uid]
                 if p['scope'] == rule['size_scope'] and p['changes'][rule['field']]['after']
                 and freeze(p['changes'][rule['field']]['after']) != freeze(rule['after'])]
        return [{k: p[k] for k in ('request', 'offered', 'sources', 'request_id')} for p in pairs[:limit]]

    def matching_rules(self, query, candidate):
        result = []
        for field in RULE_FIELDS:
            a, b = freeze(getattr(query, field)), freeze(getattr(candidate, field))
            if not a or not b: continue
            options = [r for r in self.index.get(('same_size', query.family, field, a), [])
                       if freeze(r['after']) == b and r['support_requests'] >= self.minimum_support
                       and all(freeze(getattr(query, k)) == freeze(v) for k, v in r['context'].items())
                       and Decimal(r['observed_diameter_min']) <= Decimal(query.diameter) <= Decimal(r['observed_diameter_max'])
                       and min(Decimal(s[1]) for s in r['observed_sizes']) <= Decimal(query.wall) <= max(Decimal(s[1]) for s in r['observed_sizes'])]
            if options:
                result.append(max(options, key=lambda r: (len(r['context']), r['known_outcome_requests'], r['id'])))
        return result

    def overview(self):
        return {'data_scope': self.scope, 'request_groups': len(self.groups), 'unique_pairs': len(self.pairs),
                'pair_scopes': dict(Counter(p['scope'] for p in self.pairs)),
                'families': dict(Counter(attributes(g['text']).family or 'unknown' for g in self.groups)),
                'rules': len(self.rules), 'changed_rules': sum(r['before'] != r['after'] for r in self.rules),
                'repeated_rules': sum(r['support_requests'] >= self.minimum_support for r in self.rules),
                'minimum_support_requests': self.minimum_support,
                'field_states': {k: dict(Counter(p['changes'][k]['state'] for p in self.pairs)) for k in FIELDS},
                'definition': 'Frequency is the share of distinct historical requests with at least one such offer among requests with a known offer value; alternatives may overlap. Not technical accuracy.'}

    def attribute_advice(self, query, limit=8):
        if not query.valid: return []
        chosen = {}
        for field in RULE_FIELDS:
            value = freeze(getattr(query, field))
            if not value: continue
            for r in self.index.get(('same_size', query.family, field, value), []):
                if r['before'] == r['after'] or r['support_requests'] < self.minimum_support: continue
                if not all(freeze(getattr(query, k)) == freeze(v) for k, v in r['context'].items()): continue
                if not Decimal(r['observed_diameter_min']) <= Decimal(query.diameter) <= Decimal(r['observed_diameter_max']): continue
                if not min(Decimal(s[1]) for s in r['observed_sizes']) <= Decimal(query.wall) <= max(Decimal(s[1]) for s in r['observed_sizes']): continue
                key = (field, freeze(r['after']))
                old = chosen.get(key)
                if old is None or (len(r['context']), r['known_outcome_requests']) > (len(old['context']), old['known_outcome_requests']):
                    chosen[key] = r
        result = sorted(chosen.values(), key=lambda r: (-r['observed_frequency'], -r['support_requests'], r['id']))[:limit]
        return [{k: r[k] for k in ('id', 'field', 'label', 'before', 'after', 'context', 'support_requests',
                 'known_outcome_requests', 'unknown_outcome_requests', 'observed_frequency', 'data_scope')}
                for r in result]

    def search(self, family='', field='', changed_only=True, minimum=3, offset=0, limit=30, size_scope=''):
        rows = [r for r in self.rules if (not family or r['family'] == family)
                and (not field or r['field'] == field) and (not changed_only or r['before'] != r['after'])
                and (not size_scope or r['size_scope'] == size_scope)
                and r['support_requests'] >= minimum]
        rows.sort(key=lambda r: (-r['support_requests'], -r['observed_frequency'], len(r['context']), r['id']))
        selected = [{**{k: v for k, v in r.items() if k not in ('pair_ids', 'support_request_ids', 'other_outcome_request_ids')},
                     'examples': self.examples(r), 'other_examples': self.other_examples(r)} for r in rows[offset:offset + limit]]
        return {'overview': self.overview(), 'total': len(rows), 'offset': offset, 'rules': selected}
