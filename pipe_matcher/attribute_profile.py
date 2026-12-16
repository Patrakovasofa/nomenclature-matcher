"""Corrected attribute view for new hypotheses; frozen model inputs stay unchanged."""
from dataclasses import replace
from functools import lru_cache
import re

from .history_patterns import attributes
from .parsing import SIZE
from .product_profile import STANDARD, _unknown_core, compare_requirements, profile

SPACED_STANDARD = re.compile(
    r'(?:гост\s*(?:р\s*)?|ту\s*|ттт\s*[-−]?\s*)\d[\w.]*(?:\s*[-/]\s*[\w.]+)*', re.I)


def normalize_standard_spacing(text):
    # Split abbreviation is repaired only before a numeric TTT identifier,
    # never by fuzzy replacement of arbitrary words or numeric values.
    text = re.sub(r'(?<!\w)т\s*т\s*т\s*[-−]?\s*(?=\d[\d.]*\s*-\s*\d)', 'ттт ', text, flags=re.I)
    def fix(match):
        # Only numeric identifier segments. A separated grade such as - 09Г2С
        # is not absorbed into a preceding normative identifier.
        return re.sub(r'(?<=\d)\s*-\s*(?=\d+(?:\s|$|[./-]))', '-', match[0])
    return SPACED_STANDARD.sub(fix, text)


@lru_cache(maxsize=30000)
def attribute_profile(text):
    original = profile(text)
    # Extract grades outside normative identifiers. A genuine grade explicitly
    # written elsewhere survives even if the same token occurs inside a standard.
    normalized_main = normalize_standard_spacing(original.main_text)
    outside_standards = STANDARD.sub(' ', normalized_main)
    clean = attributes(outside_standards)
    corrected = replace(original.attrs,
        standards=attributes(normalized_main).standards,
        steel_grades=tuple(g for g in original.attrs.steel_grades if g in clean.steel_grades),
        excluded_steel_grades=tuple(g for g in original.attrs.excluded_steel_grades if g in clean.excluded_steel_grades))
    size = SIZE.search(original.feature_text)
    if size and re.search(r'(?:[-−]\s*){2}$', original.feature_text[:size.start()]):
        corrected = replace(corrected, uncertain=True, reason='ambiguous_double_sign_before_size')
    return replace(original, attrs=corrected,
                   unknown_core_conditions=_unknown_core(normalized_main, corrected))


def attribute_hypotheses(text):
    p = attribute_profile(text)
    size = SIZE.search(p.main_text)
    if not size or p.attrs.group:
        return []
    prefix = p.main_text[:size.start()]
    match = re.search(r'^труб[аы]\s+(?:электросварн\w*|бесшовн\w*|обсадн\w*)\s+([1-4])\s*$', prefix, re.I)
    return [{'field': 'group', 'group_candidate': match[1], 'confirmed': False,
             'raw_span': [match.start(1), match.end(1)], 'source_text': text,
             'reason': 'Bare number before size can be a group or another designation.'}] if match else []


def corrected_requirement_comparison(query, candidate):
    result = compare_requirements(query, candidate)
    q, c = attribute_profile(query), attribute_profile(candidate)
    result.pop('unknown_core_conditions', None)
    if q.unknown_core_conditions:
        result['unknown_core_conditions'] = {
            'status': 'confirmed_in_description' if q.unknown_core_conditions == c.unknown_core_conditions
                else 'unconfirmed', 'request_text': q.unknown_core_conditions,
            'candidate_text': c.unknown_core_conditions}
    return result
