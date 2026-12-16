"""Single strength-slot transfers backed by train-only identity transitions."""
from collections import defaultdict
from decimal import Decimal
import re

from .attribute_profile import attribute_profile, corrected_requirement_comparison
from .canonical import canonical_context, canonical_text
from .parsing import SIZE
from .product_profile import STANDARD, section_split

LETTERS = frozenset('делкмб')
PROTOCOL = {
    'version': 'preserved-strength-hypotheses-v1', 'mutated_fields': ['strength'],
    'minimum_family_identity_support_requests': 3,
    'carrier_source_context': 'family, manufacturing, steel, group, connection, standards; strength omitted',
    'minimum_carrier_requests': 1, 'maximum_proposals': 32,
    'historical_carrier_pairs_same_size_only': True,
    'api_strength_and_new_target_values_invented': False,
    'new_combinations_allowed_as_unverified_hypotheses': True,
    'tail_policy': 'append only to vacant ranks 5 through 20; all old ranks protected',
    'old_model_feature_definition_changed': False, 'automatic_acceptance_enabled': False,
}


def context(p):
    a = p.attrs
    return (a.family, a.manufacturing, a.steel_grades, a.group, a.connection, a.standards)


def supported_strength(a):
    return bool(a.strength and ((a.family == 'НГП' and a.strength.isdigit()) or
        (a.family in ('ОБС', 'НКТ') and a.strength in LETTERS)))


def strength_slot(text):
    p = attribute_profile(text)
    if not p.attrs.valid or not supported_strength(p.attrs):
        return None
    main = section_split(text)[0]
    size = SIZE.search(main)
    if not size:
        return None
    std = STANDARD.search(main, size.end())
    end = std.start() if std else len(main)
    segment = main[size.end():end]
    pattern = (r'(?<!\w)[кk]\s*(\d{2,3})(?!\d)' if p.attrs.family == 'НГП' else
               r'(?<!\w)([делкмб])(?:с)?(?=[\s\-,;]|$)')
    matches = list(re.finditer(pattern, segment, re.I))
    if len(matches) != 1 or matches[0][1].lower() != p.attrs.strength:
        return None
    match = matches[0]
    return (size.end() + match.start(1), size.end() + match.end(1))


class StrengthMutationGenerator:
    def __init__(self, groups):
        groups = list(groups)
        self.source_ids = {g['id'] for g in groups}
        if len(groups) != len(self.source_ids):
            raise ValueError('Duplicate request IDs.')
        self.identity = defaultdict(dict)
        self.carriers = defaultdict(lambda: defaultdict(dict))
        self.target_shapes = set()
        self.observed = set()
        for group in groups:
            q = attribute_profile(group['text']).attrs
            for target in sorted(set(group['targets'])):
                p = attribute_profile(target); c = p.attrs
                self.target_shapes.add(canonical_context(target)); self.observed.add(canonical_text(target))
                if not q.valid or not c.valid or q.family != c.family:
                    continue
                evidence = {'request_id': group['id'], 'request': group['text'], 'offered': target,
                    'request_source_refs': group.get('provenance', []),
                    'pair_source_refs': group.get('target_provenance', {}).get(canonical_text(target), [])}
                if supported_strength(q) and q.strength == c.strength:
                    self.identity[(q.family, q.strength)].setdefault(group['id'], evidence)
                if q.size != c.size or strength_slot(target) is None:
                    continue
                slot = strength_slot(target)
                shape = canonical_context(target[:slot[0]] + '{STRENGTH}' + target[slot[1]:])
                self.carriers[context(attribute_profile(group['text']))][shape].setdefault(group['id'], evidence)

    def generate(self, text):
        p = attribute_profile(text); q = p.attrs
        if not q.valid or not supported_strength(q):
            return []
        identity = self.identity.get((q.family, q.strength), {})
        if len(identity) < 3:
            return []
        out = {}
        for carrier_shape, evidence in sorted(self.carriers.get(context(p), {}).items()):
            aliases = sorted({e['offered'] for e in evidence.values()})
            aliases.sort(key=lambda raw: (attribute_profile(raw).attrs.size != q.size, raw))
            for raw in aliases:
                carrier = attribute_profile(raw)
                if carrier.attrs.strength == q.strength:
                    continue
                if len(list(SIZE.finditer(raw))) != 1:
                    continue
                if carrier.attrs.size != q.size and any(field in carrier.requirements for field in ('insulation', 'skin')):
                    continue
                slot = strength_slot(raw)
                if slot is None:
                    continue
                value = q.strength.upper() if raw[slot[0]:slot[1]].isupper() else q.strength
                candidate = raw[:slot[0]] + value + raw[slot[1]:]
                size = SIZE.search(candidate)
                candidate = candidate[:size.start()] + f'{q.diameter}х{q.wall}' + candidate[size.end():]
                target = attribute_profile(candidate)
                if not target.attrs.valid or target.attrs.family != q.family or target.attrs.size != q.size or target.attrs.strength != q.strength:
                    raise ValueError('A slot transfer changed dimensions, family or strength unexpectedly.')
                fields = ('manufacturing', 'group', 'connection', 'steel_grades', 'excluded_steel_grades', 'standards')
                if any(getattr(target.attrs, f) != getattr(carrier.attrs, f) for f in fields):
                    raise ValueError('A slot transfer changed another parsed property.')
                shape = canonical_context(candidate)
                if shape in self.target_shapes or canonical_text(candidate) in self.observed:
                    continue  # This module contributes genuinely unseen combinations only.
                known_sizes = {attribute_profile(e['offered']).attrs.size for e in evidence.values()}
                outside = any(not min(Decimal(s[i]) for s in known_sizes) <= Decimal(q.size[i])
                    <= max(Decimal(s[i]) for s in known_sizes) for i in (0, 1))
                entry = {'text': candidate, 'source': 'new_combination_hypothesis',
                    'generation_rule': 'train_supported_preserved_strength_slot',
                    'mutated_field': 'strength', 'carrier_strength': carrier.attrs.strength,
                    'candidate_strength': q.strength, 'carrier_offer': raw,
                    'carrier_source_ids': sorted(evidence), 'identity_source_ids': sorted(identity),
                    'carrier_support_requests': len(evidence), 'identity_support_requests': len(identity),
                    'carrier_evidence': [evidence[uid] for uid in sorted(evidence)[:3]],
                    'identity_evidence': [identity[uid] for uid in sorted(identity)[:3]],
                    'new_joint_combination': True, 'engineering_approved': False,
                    'inventory_confirmed': False, 'requires_expert_review': True,
                    'query_conditions_text': text, 'outside_observed_size_envelope': outside,
                    'requirements_comparison': corrected_requirement_comparison(text, candidate),
                    'provenance': sorted(evidence),
                    'review_notes': ['Новая комбинация: сохранена прочность заявки при поддержке train.',
                        'Размер и одно поле прочности перенесены в целый исторический образец.',
                        'Совместимость сочетания, комплектация и наличие изделия не подтверждены.']}
                key = canonical_text(candidate)
                score = (-len(evidence), -len(identity), carrier_shape, raw)
                if key not in out or score < out[key][0]:
                    out[key] = (score, entry)
        return [entry for _, entry in sorted(out.values(), key=lambda item: item[0])][:32]


def append_to_vacant_tail(baseline, hypotheses):
    """Never move an old entry; no padded ranks and no hypotheses in ranks 1-4."""
    keys = {canonical_text(c['text']) for c in baseline}
    fresh = []
    for c in hypotheses:
        key = canonical_text(c['text'])
        if key not in keys:
            fresh.append(c); keys.add(key)
    slots = max(0, 20 - len(baseline)) if len(baseline) >= 4 else 0
    shown = fresh[:slots]
    for index, entry in enumerate(shown, len(baseline) + 1):
        if not 5 <= index <= 20:
            raise ValueError('A novel hypothesis escaped the reserved tail.')
    return [*baseline, *shown], fresh[slots:]
