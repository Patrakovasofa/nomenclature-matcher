"""Versioned product/requirements view; the frozen feature parser is unchanged."""
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
import re

from .canonical import canonical_text
from .history_patterns import attributes
from .parsing import SIZE

SECTION_WORDS = ('дополнительно', 'примечание', 'примечания')
COMPONENT = re.compile(
    r'(?P<coating>(?:(?:без|с)\s+)?(?:наружн\w*|внутрен\w*)\s+(?:[а-я-]+\s+){0,6}покрыт\w*|без\s+покрыт\w*)'
    r'|(?P<insulation>(?:без\s+(?:тепловой\s+изоляции\s+)?)?(?:ппу|пенополиуретан\w*)|без\s+(?:тепловой\s+)?изоляци\w*)'
    r'|(?P<skin>(?:без\s+(?:систем\w*\s+)?)?(?:скин(?:-эффект\w*)?|skin))'
    r'|(?P<coupling>(?:без\s+|с\s+)?(?:оцинкованн\w*\s+)?муфт\w*)'
    r'|(?P<impact>(?<!\w)[kк][cс][uvуvв](?:\d+)?(?!\w)|ударн\w*\s+вязк\w*)'
    r'|(?P<mechanical>предел\s+текучести|временн\w*\s+сопротивлен\w*|относительн\w*\s+удлинен\w*)'
    r'|(?P<length>\bдлина\b|\bдлиной\b)', re.I)
STANDARD = re.compile(r'(?:гост\s*(?:р\s*)?|ту\s*|ттт\s*-?\s*)\d[\w.\-/]*', re.I)
DESIGNATOR_SEPARATOR = re.compile(r'(?<!\w)(bc|вс|б-д|б-м)\s+[-−]\s*(?=\d+(?:[.,]\d+)?\s*[хx×*])', re.I)


def feature_text(text):
    # Only a known connection/designator before the main size. A bare -159 stays negative.
    return DESIGNATOR_SEPARATOR.sub(lambda m: m[1] + '-', text)


def section_split(text):
    """Fuzzy section *labels* only; never fuzzy-match or discard specification values."""
    main_size = SIZE.search(text)
    if not main_size:
        return text, '', None
    for word in re.finditer(r'[а-яё]+', text, re.I):
        value = word[0].lower().replace('ё', 'е')
        if word.start() <= main_size.end() or len(value) < 8:
            continue
        exact = value in SECTION_WORDS
        fuzzy = value.startswith(('доп', 'прим')) and max(
            SequenceMatcher(None, value, marker).ratio() for marker in SECTION_WORDS) >= .8
        if exact or fuzzy:
            return text[:word.start()].rstrip(), text[word.start():], {
                'raw': word[0], 'start': word.start(), 'matched_fuzzily': not exact}
    return text, '', None


def _requirements(text):
    s = canonical_text(text)
    matches = list(COMPONENT.finditer(s))
    result = {}
    for i, match in enumerate(matches):
        field = match.lastgroup
        end = matches[i + 1].start() if i + 1 < len(matches) else len(s)
        clause = s[match.start():end].strip(' ,;')
        # Keep component standards in the literal clause; core standards are also
        # retained independently, so a coating before TTT cannot hide the TTT.
        negation = r'(?:не допуска(?:ется|ются)|отсутствует|не требуется)\b'
        after_name = clause[len(match[0]):].lstrip(' ,:')
        if re.match(r'без\b', clause) or re.match(negation, after_name):
            presence = False
        elif re.search(negation, clause):
            # A later prohibition can refer to another material/condition.
            # Preserve it without assigning the prohibition to this component.
            presence = None
        else:
            presence = True
        thickness = None
        if field == 'insulation':
            number = re.search(r'(?:ппу\s*[- ]?\s*|толщин\w*\s*)(\d+(?:\.\d+)?)\s*мм\b', clause)
            thickness = format(Decimal(number[1]).normalize(), 'f') if number else None
        values = {
            'literal_text': clause, 'present': presence,
            'thickness_mm': thickness,
            'qualified_value': bool(re.search(r'±|\b(?:не менее|не более|от|до|или|допуск\w*)\b', clause)),
            'side': ('outer' if re.search(r'наружн', match[0]) else
                     'inner' if re.search(r'внутрен', match[0]) else None) if field == 'coating' else None,
            'numeric_literals': [number.strip() for number in re.findall(r'[-−+]?\s*\d+(?:\.\d+)?', clause)],
        }
        result.setdefault(field, []).append(values)
    return result


def _unknown_core(text, a):
    residual = canonical_text(text)
    for clauses in _requirements(text).values():
        for clause in clauses:
            residual = residual.replace(clause['literal_text'], ' ')
    residual = SIZE.sub(' ', residual, count=1)
    residual = STANDARD.sub(' ', residual)
    residual = re.sub(r'\b(?:труба|трубы|насосно-компрессорные|электросварная|бесшовная|обсадная|нкт)\b', ' ', residual)
    for value in (*a.steel_grades, a.connection):
        if value:
            residual = re.sub(r'(?<!\w)' + re.escape(value) + r'(?!\w)', ' ', residual)
    if a.strength:
        value = 'к' + a.strength if a.strength.isdigit() else a.strength
        residual = re.sub(r'(?<!\w)' + re.escape(value) + r'(?!\w)', ' ', residual)
    if a.group:
        residual = re.sub(r'(?:\bгруппа\s*|(?<!\w)и)' + re.escape(a.group) + r'\b', ' ', residual)
    # Residual letter categories / unknown numeric conditions remain visible.
    return re.sub(r'\s+', ' ', residual).strip(' ,;:')


@dataclass(frozen=True)
class ProductProfile:
    original_text: str
    feature_text: str
    main_text: str
    extra_text: str
    section_marker: dict | None
    attrs: object
    requirements: dict
    formatting_repaired: bool
    unparsed_conditions_text: str
    unknown_core_conditions: str

    def to_dict(self):
        return {**{key: value for key, value in asdict(self).items() if key != 'attrs'},
                'attributes': self.attrs.to_dict()}


@lru_cache(maxsize=30000)
def profile(text):
    prepared = feature_text(text)
    main, extra, marker = section_split(prepared)
    full = attributes(prepared)
    core = attributes(main)
    # Preserve size/ambiguity checks from the whole description; use attributes
    # from the main description for search, not chemical/testing standards in extra.
    core = replace(core, diameter=full.diameter, wall=full.wall,
                   uncertain=full.uncertain, reason=full.reason)
    # A temperature token such as -50C is not a steel grade. Restrict this repair
    # to explicit numeric temperature notation; do not strip arbitrary grades.
    temperatures = {t.replace('c', 'с') for t in re.findall(
        r'(?:минус\s*|[-−]\s*)(\d{2,3}[сc])\b', canonical_text(main))}
    core = replace(core, steel_grades=tuple(g for g in core.steel_grades if g not in temperatures))
    return ProductProfile(text, prepared, main, extra, marker, core, _requirements(prepared),
        prepared != text, text, _unknown_core(main, core))


def compare_requirements(query, candidate):
    """Descriptive evidence only, never certification or inferred equivalence."""
    q, c = profile(query), profile(candidate)
    result = {}
    for field, requested in q.requirements.items():
        offered = c.requirements.get(field, [])
        statuses = []
        for request in requested:
            relevant = [offer for offer in offered if field != 'coating' or request['side'] is None
                        or offer['side'] is None or offer['side'] == request['side']]
            if not relevant:
                statuses.append('unconfirmed')
            elif any(request['literal_text'] == offer['literal_text'] for offer in relevant):
                statuses.append('confirmed_in_description')
            elif (request['present'] is not None and all(offer['present'] is not None for offer in relevant) and
                  all(request['present'] != offer['present'] for offer in relevant) and
                  (field != 'coating' or request['side'] is None or
                   all(offer['side'] == request['side'] for offer in relevant))):
                statuses.append('contradicts')
            elif (field == 'insulation' and request['thickness_mm'] is not None and
                  not request['qualified_value'] and
                  all(not offer['qualified_value'] and offer['thickness_mm'] is not None and
                      offer['thickness_mm'] != request['thickness_mm'] for offer in relevant)):
                statuses.append('contradicts')
            else:
                statuses.append('unconfirmed')
        status = ('contradicts' if 'contradicts' in statuses else
            'confirmed_in_description' if all(s == 'confirmed_in_description' for s in statuses)
            else 'unconfirmed')
        result[field] = {'status': status, 'request': requested, 'candidate': offered}
    if q.extra_text:
        result['extra_block'] = {
            'status': 'confirmed_in_description' if canonical_text(q.extra_text) == canonical_text(c.extra_text)
                else 'unconfirmed', 'request_text': q.extra_text, 'candidate_text': c.extra_text}
    if q.unknown_core_conditions:
        result['unknown_core_conditions'] = {
            'status': 'confirmed_in_description' if q.unknown_core_conditions == c.unknown_core_conditions
                else 'unconfirmed', 'request_text': q.unknown_core_conditions,
            'candidate_text': c.unknown_core_conditions}
    return result
