"""Historical transition features computed from an explicitly supplied evidence corpus."""
from collections import defaultdict
from decimal import Decimal
import math

from .canonical import canonical_context, canonical_text
from .features import jaccard
from .history_patterns import RULE_FIELDS, attributes, freeze
from .parsing import normalize
from .rules import tokens

CAT_FIELDS = ('manufacturing', 'strength', 'group', 'connection', 'steel_grades', 'coatings', 'insulation')
CATEGORICAL = ['family'] + [f'{side}_{field}' for field in CAT_FIELDS for side in ('query', 'candidate')]
COMPARE_FIELDS = ('manufacturing', 'strength', 'group', 'connection', 'steel_grades', 'standards',
                  'coatings', 'insulation', 'impact_requirements')
BASE_NUMERIC = ['diameter', 'wall', 'bm25', 'token_jaccard', 'char_jaccard', 'fixed_rule_score',
                'product_support', 'template_support', 'nearest_source_request_similarity', 'excluded_steel_conflict']
COMPARE_NUMERIC = [f'{field}_{suffix}' for field in COMPARE_FIELDS for suffix in ('query_known', 'candidate_known', 'overlap')]
STAT_SUFFIXES = ('broad_support', 'broad_known', 'broad_frequency', 'specific_support', 'specific_known',
                 'specific_frequency', 'specific_context', 'unknown_outcomes', 'inside_observed_sizes')
STAT_NUMERIC = [f'{field}_{suffix}' for field in RULE_FIELDS for suffix in STAT_SUFFIXES]
NAMES = CATEGORICAL + BASE_NUMERIC + COMPARE_NUMERIC + STAT_NUMERIC


def cat(value):
    return '|'.join(value) if isinstance(value, tuple) and value else str(value) if value else '__UNKNOWN__'


def overlap(a, b):
    if not a or not b: return 0.0
    return jaccard(a, b) if isinstance(a, tuple) else float(a == b)


def transition_stats(book, q, c, field):
    before, after = freeze(getattr(q, field)), freeze(getattr(c, field))
    if not before or not after: return [0.0] * len(STAT_SUFFIXES)
    # Select context by known denominator, not by which consequence is favorable.
    contexts = defaultdict(list)
    for r in book.index.get(('same_size', q.family, field, before), []):
        if all(freeze(getattr(q, key)) == freeze(value) for key, value in r['context'].items()):
            contexts[tuple(sorted((key, freeze(value)) for key, value in r['context'].items()))].append(r)
    if not contexts: return [0.0] * len(STAT_SUFFIXES)
    broad = contexts.get((), [])
    supported = [rs for rs in contexts.values() if rs[0]['known_outcome_requests'] >= 3]
    specific = max(supported, key=lambda rs: (len(rs[0]['context']), rs[0]['known_outcome_requests'], repr(rs[0]['context']))) if supported else broad

    def outcome(rows):
        reference = rows[0] if rows else None
        match = next((r for r in rows if freeze(r['after']) == after), None)
        return reference, match

    br, bm = outcome(broad); sr, sm = outcome(specific)
    inside = 0
    if sm:
        sizes = sm['observed_sizes']
        inside = all(min(Decimal(s[i]) for s in sizes) <= Decimal(q.size[i]) <= max(Decimal(s[i]) for s in sizes) for i in (0, 1))
    return [bm['support_requests'] if bm else 0, br['known_outcome_requests'] if br else 0,
            bm['observed_frequency'] if bm else 0, sm['support_requests'] if sm else 0,
            sr['known_outcome_requests'] if sr else 0, sm['observed_frequency'] if sm else 0,
            len(sr['context']) if sr else 0, sr['unknown_outcome_requests'] if sr else 0, inside]


class HistoryFeatureBuilder:
    def __init__(self, matcher):
        self.matcher = matcher
        self.source_ids = {g['id'] for g in matcher.train}
        self.templates = defaultdict(set); self.requests = defaultdict(dict)
        for p in matcher.book.pairs:
            if not attributes(p['offered']).valid: continue
            key = canonical_text(p['offered'])
            self.templates[canonical_context(p['offered'])].add(p['request_id'])
            self.requests[key][p['request_id']] = p['request']

    def vector(self, query, entry, ranked=None):
        q, c = attributes(query), attributes(entry['text'])
        if not q.valid or not c.valid or q.family != c.family or q.size != c.size:
            raise ValueError('Признаки требуют одинакового вида и основного размера.')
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
            raise ValueError('Неверная схема исторических признаков.')
        return categorical + numeric
