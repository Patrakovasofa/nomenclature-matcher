"""Train-only whole-template transitions with conservative literal back-off.

Counts are multi-label historical frequencies, never engineering probabilities.
Only the first main size is substituted; every other target character survives.
"""
from collections import defaultdict
from decimal import Decimal
import re

from .canonical import canonical_context, canonical_text
from .candidates_v4 import AUXILIARY, STANDARD
from .history_patterns import attributes
from .parsing import SIZE

EXTRA = re.compile(r'(?<!\w)(?:дополнительно|примечани[ея]|дополнительные\s+требования|'
                   r'технические\s+требования)\s*[:.\-]?', re.I)
LEVELS = (('exact', 1), ('attributes', 2), ('steel_standard', 3))
PROTOCOL = {
    'version': 'whole-template-backoff-v1', 'levels_minimum_requests': dict(LEVELS),
    'laplace_alpha': 1, 'candidate_limit': None,
    'source_pairs': 'valid same-family same-main-size pairs only',
    'size_envelope_filter': False, 'whole_target_preserved': True,
    'extra_and_unknown_source_residual_must_match': True,
    'secondary_sizes_or_auxiliary_products_scaled': False,
    'automatic_acceptance_enabled': False,
}


def split_extra(text):
    """Split for indexing without deleting the original requirement block."""
    match = EXTRA.search(text)
    return (text[:match.start()].rstrip(), text[match.start():]) if match else (text, '')


def signatures(text):
    a = attributes(text)
    if not a.valid:
        return {}
    core, extra = split_extra(canonical_text(text))
    # Parse the core separately: e.g. a test temperature in extra is not steel.
    c = attributes(core)
    residual = SIZE.sub(' ', core, count=1)
    residual = STANDARD.sub(' ', residual)
    residual = re.sub(r'\b(?:труба|трубы|насосно-компрессорные|электросварная|бесшовная|обсадная)\b', ' ', residual)
    for value in c.steel_grades:
        residual = re.sub(r'(?<!\w)' + re.escape(value) + r'(?!\w)', ' ', residual)
    if c.strength and c.strength.isdigit():
        residual = re.sub(r'(?<!\w)к\s*' + re.escape(c.strength) + r'(?!\d)', ' ', residual)
    if c.group:
        residual = re.sub(r'\bгруппа\s*' + re.escape(c.group) + r'\b', ' ', residual)
    if c.connection:
        residual = re.sub(r'(?<!\w)' + re.escape(c.connection) + r'(?!\w)', ' ', residual)
    # Retain punctuation attached to numbers and every unrecognized condition.
    # A separated minus in "- 70" is a requirement, never a formatting dash.
    residual = re.sub(r'(?<!\S)[,;:]+(?!\S)', ' ', residual)
    residual = re.sub(r'\s+', ' ', residual).strip()
    protected = (residual, extra)
    base = (c.family, c.steel_grades, c.standards, protected)
    return {
        'exact': canonical_context(text),
        'attributes': (*base, c.manufacturing, c.strength, c.group, c.connection),
        'steel_standard': base if c.steel_grades or c.standards else None,
    }


def scalable(text):
    return (attributes(text).valid and len(list(SIZE.finditer(text))) == 1
            and not AUXILIARY.search(text))


class TemplateRoutes:
    def __init__(self, groups):
        self.groups = list(groups)
        ids = [g['id'] for g in self.groups]
        if len(ids) != len(set(ids)):
            raise ValueError('Повтор ID группы: частоты должны считать уникальные заявки.')
        self.source_ids = set(ids)
        self.observed = {canonical_text(t) for g in self.groups for t in g['targets']}
        self.context_requests = defaultdict(set)
        self.routes = defaultdict(lambda: defaultdict(dict))
        self.products = defaultdict(lambda: {'aliases': set(), 'sizes': set(), 'ids': set()})
        for group in self.groups:
            text = group['text']; q = attributes(text)
            if not scalable(text):
                continue
            contexts = signatures(text)
            for level, _ in LEVELS:
                if contexts.get(level) is not None:
                    self.context_requests[(level, contexts[level])].add(group['id'])
            for target in sorted(set(group['targets'])):
                c = attributes(target)
                if not scalable(target) or c.family != q.family or c.size != q.size:
                    continue
                shape = canonical_context(target)
                product = self.products[shape]
                product['aliases'].add(target); product['sizes'].add(c.size)
                product['ids'].add(group['id'])
                evidence = {'request_id': group['id'], 'request': text, 'offered': target,
                    'request_source_refs': group.get('provenance', []),
                    'pair_source_refs': group.get('target_provenance', {}).get(canonical_text(target), []),
                    'size': q.size}
                for level, _ in LEVELS:
                    if contexts.get(level) is not None:
                        # Multiple aliases/alternatives in one group count once.
                        self.routes[(level, contexts[level])][shape].setdefault(group['id'], evidence)

    def generate(self, text):
        q = attributes(text)
        if not scalable(text):
            return []
        contexts = signatures(text)
        for level, minimum in LEVELS:
            context = contexts.get(level)
            if context is None:
                continue
            key = (level, context)
            available = {s: e for s, e in self.routes.get(key, {}).items() if len(e) >= minimum}
            if not available:
                continue
            denominator = len(self.context_requests[key])
            result = []
            for shape, evidence in sorted(available.items()):
                product = self.products[shape]
                raw = min(product['aliases'])
                match = SIZE.search(raw)
                candidate = raw[:match.start()] + f'{q.diameter}х{q.wall}' + raw[match.end():]
                if canonical_context(candidate) != shape:
                    raise ValueError('При подстановке изменился полный шаблон замены.')
                c = attributes(candidate)
                if not c.valid or c.family != q.family or c.size != q.size:
                    raise ValueError('Шаблон изменил вид или основной размер.')
                support = len(evidence)
                outside = any(not min(Decimal(s[i]) for s in product['sizes']) <= Decimal(q.size[i])
                    <= max(Decimal(s[i]) for s in product['sizes']) for i in (0, 1))
                _, query_extra = split_extra(text)
                _, candidate_extra = split_extra(candidate)
                extra_status = ('not_specified' if not query_extra else
                    'literal_match' if canonical_text(query_extra) == canonical_text(candidate_extra) else
                    'not_in_offer' if not candidate_extra else 'different_text')
                result.append({
                    'text': candidate,
                    'source': 'history' if canonical_text(candidate) in self.observed else 'generated',
                    'generation_rule': 'whole_template_backoff',
                    'requires_expert_review': True, 'inventory_confirmed': False,
                    'engineering_approved': False, 'provenance': sorted(product['ids']),
                    'route_provenance': sorted(evidence), 'backoff_level': level,
                    'target_template': shape,
                    'support_requests': support, 'context_requests': denominator,
                    'observed_frequency': support / denominator,
                    'template_score': (support + 1) / (denominator + 2),
                    'score_kind': 'smoothed_multilabel_historical_frequency',
                    'source_extra': query_extra, 'candidate_extra': candidate_extra,
                    'extra_comparison': extra_status,
                    'query_conditions_text': text,
                    'outside_observed_size_envelope': outside,
                    'route_evidence': [evidence[k] for k in sorted(evidence)[:3]],
                    'review_notes': [
                        'Полный исторический шаблон; заменён только основной размер.',
                        'Частота относится к истории и не является вероятностью технической пригодности.',
                        'Дополнительные и нераспознанные условия заявки сохранены; их выполнение требует проверки.',
                        *(['Размер выходит за диапазон наблюдений этого шаблона.'] if outside else []),
                    ],
                })
            return sorted(result, key=lambda c: (-c['template_score'], canonical_text(c['text'])))
        return []


def expanded_entries(reference, router, text):
    """Keep every baseline entry, attach route evidence, then add new templates."""
    entries = {canonical_text(e['text']): e for e in reference.candidates(text, 'historical_routes')}
    for candidate in router.generate(text):
        key = canonical_text(candidate['text'])
        if key in entries:
            entries[key] = {**entries[key], 'template_route_evidence': candidate}
        else:
            entries[key] = candidate
    return [entries[k] for k in sorted(entries)]
