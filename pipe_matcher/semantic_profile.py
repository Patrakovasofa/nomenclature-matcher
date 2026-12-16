"""Versioned main-product/requirement view; previous model parsers are frozen."""
from dataclasses import dataclass, replace
from decimal import Decimal
import re

from .attribute_profile import attribute_profile, normalize_standard_spacing
from .canonical import canonical_text
from .parsing import SIZE
from .product_profile import STANDARD, _unknown_core

VERSION = 'main-and-requirements-v1'
BOUNDARY = re.compile(
    r'\b(?:доп\w{5,}|примечани\w*|с\s+механическ\w*|механические\s+свойства|'
    r'ударн\w*\s+вязк\w*|[kк][cс][uvув]\b|длина\s+труб\w*|длиной|'
    r'с\s+(?:заводск\w*\s+)?(?:наружн\w*|внутрен\w*|теплогидроизоляционн\w*)|'
    r'ппу\b|skin\b|скин\b|контроль\s+и\s+отбраковк\w*)', re.I)
BROKEN_GOST = re.compile(r'(?P<prefix>гост\s+(?:р\s+)?)(?P<number>\d+(?:\s+\d+)+)(?P<year>-\d{2,4})(?!\d)', re.I)
BARE_GROUP = re.compile(r'^труба\s+(?:электросварная|бесшовная)\s+([1-4])\s+(?=\d+(?:\.\d+)?х)')
SLOT_PATTERNS = {
    'yield_min': re.compile(r'предел\s+текучести[^;:.]{0,35}?(?:не\s+менее\s*)?(?P<value>\d{3}(?:\.\d+)?)\s*(?P<unit>мпа|[нh]/мм2)?', re.I),
    'tensile_min': re.compile(r'временн\w*\s+сопротивлен\w*[^;:.]{0,35}?(?P<value>\d{3}(?:\.\d+)?)\s*(?P<unit>мпа|[нh]/мм2)?', re.I),
    'elongation_min': re.compile(r'относительн\w*\s+удлинен\w*[^;:.]{0,35}?(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>%)?', re.I),
    'length': re.compile(r'длин[аы]\s+(?:труб\w*\s+)?(?:нк\s*)?(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>мм|м)(?!\w)', re.I),
}


def standard_vocabulary(groups):
    return frozenset(m[0] for g in groups for text in [g['text'], *g['targets']]
        for m in STANDARD.finditer(canonical_text(normalize_standard_spacing(text))))


def normalize_product(text, vocabulary=frozenset()):
    s = canonical_text(normalize_standard_spacing(text))
    repairs = []
    def fix(match):
        joined = match['prefix'] + re.sub(r'\s+', '', match['number']) + match['year']
        if joined in vocabulary:
            repairs.append({'raw': match[0], 'normalized': joined,
                            'reason': 'joined identifier independently observed in source vocabulary'})
            return joined
        return match[0]
    s = BROKEN_GOST.sub(fix, s)
    # НКМ already identifies NKT; retain the connection, normalize redundant
    # product words only. No connection/strength equivalences are introduced.
    s = re.sub(r'^труба\s+(?:нкт\s+)?нкм\b', 'труба нкт нкм', s)
    return s, repairs


def requirement_slots(text):
    """Literal scalar slots with spans/units; never assert guaranteed properties."""
    out = []
    for name, pattern in SLOT_PATTERNS.items():
        for m in pattern.finditer(text):
            out.append({'field': name, 'value': m['value'], 'unit': m['unit'] or '',
                'value_span': list(m.span('value')), 'literal': m[0], 'span': list(m.span()),
                'guarantee_status': 'unconfirmed'})
    impacts=list(re.finditer(r'(?<!\w)([kк][cс][uvув])(?!\w)',text,re.I))
    for index,m in enumerate(impacts):
        # Keep temperature and each test's local context; do not pool values
        # measured at different temperatures as interchangeable scalar slots.
        end=text.find(';',m.end())
        end=min(end if end>=0 else len(text),m.end()+180,
                impacts[index+1].start() if index+1<len(impacts) else len(text))
        clause=text[m.start():end]
        value=re.search(r'(?:не\s+менее|=)\s*(\d+(?:\.\d+)?)\s*(дж/см2)?',clause,re.I)
        if value is None:
            value=re.match(r'[kк][cс][uvув]\s+(\d+(?:\.\d+)?)\s*(дж/см2)?',clause,re.I)
        if value is None: continue
        temp=re.search(r'(?:температур\w*|(?<!\w)t)\s*[= ]*\(?\s*(минус\s*|[-−+])?\s*(\d{1,3})(?=\s*(?:град|[°сc]|[ ),;]|$))',clause,re.I)
        temperature=('-' if temp and temp[1] and ('минус' in temp[1] or temp[1] in ('-','−')) else '')+temp[2] if temp else None
        out.append({'field': m[1].lower(), 'value': value[1], 'unit': value[2] or '',
            'value_span': [m.start()+value.start(1),m.start()+value.end(1)],
            'literal':clause,'span':[m.start(),end],
            'temperature_c':temperature,'temperature_raw':temp[0] if temp else None,
            'local_test_context':clause[:value.start(1)]+'{VALUE}'+clause[value.end(1):],
            'guarantee_status': 'unconfirmed'})
    for field, pattern in [('bevel', r'\b(?:с\s+фаской|без\s+фаски)\b'),
        ('magnetic_control', r'(?:контроль\s+и\s+отбраковк\w*|остаточн\w*\s+намагниченн\w*)')]:
        for m in re.finditer(pattern, text, re.I):
            out.append({'field': field, 'value': m[0], 'literal': m[0],
                'span': list(m.span()), 'guarantee_status': 'unconfirmed'})
    return sorted(out, key=lambda x: (x['span'][0], x['field']))


@dataclass(frozen=True)
class SemanticProfile:
    original: str
    normalized: str
    main_text: str
    conditions_text: str
    attrs: object
    qualifiers: tuple
    slots: tuple
    repairs: tuple
    group_candidate: str
    group_resolution_source_ids: tuple = ()

    @property
    def key(self):
        a = self.attrs
        # Preserve unparsed qualifiers: same basic attributes do not equate
        # PSL/RC/S/category or other still-uninterpreted designations.
        return (a.family, a.manufacturing, a.steel_grades, a.excluded_steel_grades,
                a.strength, a.group, a.connection, a.standards, self.qualifiers)

    @property
    def full_key(self): return self.normalized

    def to_dict(self):
        return {'original': self.original, 'normalized': self.normalized,
            'main_text': self.main_text, 'conditions_text': self.conditions_text,
            'attributes': self.attrs.to_dict(), 'qualifiers': self.qualifiers,
            'requirement_slots': self.slots, 'normalization_repairs': self.repairs,
            'group_candidate': self.group_candidate,
            'group_resolution_source_ids': self.group_resolution_source_ids}


def semantic_profile(text, vocabulary=frozenset(), group_evidence=None):
    normalized, repairs = normalize_product(text, vocabulary)
    whole = attribute_profile(normalized)
    size = SIZE.search(normalized)
    boundary = BOUNDARY.search(normalized, size.end()) if size else None
    start = boundary.start() if boundary else len(normalized)
    main = normalized[:start].rstrip(' ,;')
    conditions = normalized[start:]
    a = attribute_profile(main).attrs
    # A core TTT can follow a coating clause in a customer request. Component
    # standards following that clause stay in conditions, not the product key.
    trailing_ttt = tuple(m[0] for m in STANDARD.finditer(conditions) if m[0].startswith('ттт'))
    a = replace(a, standards=tuple(sorted(set(a.standards + trailing_ttt))),
                diameter=whole.attrs.diameter, wall=whole.attrs.wall,
                uncertain=whole.attrs.uncertain, reason=whole.attrs.reason)
    # Explicit OТТМ-Е before the size is a position variant, not a new grade.
    if a.family in ('ОБС', 'НКТ') and not a.strength and size:
        pre = re.search(r'(?:оттм|оттг|нкм|нктв)[- ]+([делкмб])[- ]*$', normalized[:size.start()])
        if pre: a = replace(a, strength=pre[1])
    candidate = BARE_GROUP.search(normalized)
    group_candidate = candidate[1] if candidate and not a.group else ''
    ids = ()
    if group_candidate and group_evidence:
        key = (a.family, a.manufacturing, a.strength, a.standards, group_candidate)
        ids = tuple(sorted(group_evidence.get(key, ())))
        if len(ids) >= 3: a = replace(a, group=group_candidate)
        else: ids = ()
    unknown = _unknown_core(main, a)
    qualifiers = tuple(re.findall(r'[а-яa-z0-9]+|[<>≤≥=±%]', unknown))
    return SemanticProfile(text, normalized, main, conditions, a, qualifiers,
        tuple(requirement_slots(conditions)), tuple(repairs), group_candidate, ids)


def semantic_features(query, candidate, vocabulary=frozenset(), group_evidence=None):
    q = semantic_profile(query, vocabulary, group_evidence)
    c = semantic_profile(candidate, vocabulary, group_evidence)
    return {'is_identity': int(q.full_key == c.full_key),
        'same_main_template': int(q.key == c.key),
        'query_requirement_slots': len(q.slots), 'candidate_requirement_slots': len(c.slots),
        'query_group_resolved_support': len(q.group_resolution_source_ids)}
