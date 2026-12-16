"""Grammar for domestic/API designations, isolated from frozen ML features.

This extracts literal codes. It does not establish equivalence between grades,
connections, standards, or nominal dimensions.
"""
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
import re

import pyparsing as pp

from .parsing import normalize
from .product_profile import _unknown_core
from .semantic_profile import SemanticProfile, semantic_profile

VERSION = 'designation-grammar-v1'
LETTERS = pp.alphas + 'абвгдежзийклмнопрстуфхцчшщъыьэюя'
CONNECTIONS = {'оттм': 'ОБС', 'оттг': 'ОБС', 'отбт': 'ОБС',
               'нкм': 'НКТ', 'нктв': 'НКТ', 'bc': 'ОБС', 'вс': 'ОБС',
               'б-д': 'ОБС', 'б-м': 'ОБС'}
NUMBER = pp.Combine(pp.Word(pp.nums) + pp.Optional('.' + pp.Word(pp.nums)))
SIZE_GRAMMAR = NUMBER('diameter') + pp.Suppress('х') + NUMBER('wall')
STRENGTH = (pp.Combine(pp.one_of('n l p q r c h j t к') + pp.Word(pp.nums, min=2, max=3))
            | pp.one_of('д е л к м б'))
TOKEN = pp.Word(LETTERS + pp.nums)
DESIGNATION = (pp.one_of(list(CONNECTIONS))('connection') + pp.Optional(pp.Suppress('-'))
               + pp.Optional(STRENGTH('before_strength') + pp.Optional(pp.Suppress('-')))
               + SIZE_GRAMMAR
               + pp.Optional((pp.Suppress('-') + pp.DelimitedList(TOKEN, delim='-')('suffix'))
                             | (STRENGTH('after_strength') + pp.WordEnd(LETTERS + pp.nums))))


@lru_cache(maxsize=30000)
def parse_designation(text):
    """Return spans in normalized input and preserve unknown suffix tokens."""
    normalized = normalize(text)
    for parsed, start, end in DESIGNATION.scan_string(normalized):
        if start and normalized[start-1].isalnum():
            continue
        diameter, wall = (format(Decimal(parsed[k]).normalize(), 'f') for k in ('diameter', 'wall'))
        if Decimal(diameter) <= 0 or Decimal(wall) <= 0:
            continue
        suffix = list(parsed.get('suffix', []))
        strengths = ([parsed['before_strength']] if 'before_strength' in parsed else [])
        if 'after_strength' in parsed: strengths.append(parsed['after_strength'])
        lengths, methods, levels, features, unknown = [], [], [], [], []
        i = 0
        while i < len(suffix):
            token = suffix[i]
            if STRENGTH.matches(token): strengths.append(token)
            elif token in ('r1', 'r2', 'r3'): lengths.append(token)
            elif token in ('s', 'ew'): methods.append(token)
            elif token in ('rc', 'lc', 'sc', 'bc'): features.append(token)
            elif token == 'psl' and i+1 < len(suffix) and suffix[i+1] in ('1', '2', '3'):
                i += 1; levels.append('psl-' + suffix[i])
            else: unknown.append(token)
            i += 1
        return {'version': VERSION, 'normalized_input': normalized,
                'literal': normalized[start:end], 'span': [start, end],
                'connection': parsed['connection'], 'family': CONNECTIONS[parsed['connection']],
                'diameter': diameter, 'wall': wall, 'strength_codes': sorted(set(strengths)),
                'length_codes': lengths, 'manufacturing_codes': methods,
                'product_specification_levels': levels, 'connection_features': features,
                'unknown_suffix': unknown, 'engineering_equivalences_inferred': False}
    return {}


@dataclass(frozen=True)
class StructuredProfile(SemanticProfile):
    designation: dict = None
    unparsed: str = ''

    def to_dict(self):
        return {**super().to_dict(), 'designation': self.designation,
                'unparsed': self.unparsed, 'parser_version': VERSION}


def structured_profile(text, vocabulary=frozenset(), group_evidence=None):
    base = semantic_profile(text, vocabulary, group_evidence)
    designation = parse_designation(base.main_text)
    attrs = base.attrs
    if designation:
        changes = {}
        # Standalone designations are accepted only at the start of the input.
        if not attrs.family and designation['span'][0] == 0:
            label = 'обсадная' if designation['family'] == 'ОБС' else 'НКТ'
            # Reuse whole-description ambiguity checks, including a second
            # contradictory main size; finding one grammatical fragment is
            # insufficient to accept the whole request.
            attrs = semantic_profile('Труба ' + label + ' ' + base.normalized,
                                     vocabulary, group_evidence).attrs
        if attrs.family and attrs.family != designation['family']:
            changes.update(uncertain=True, reason='conflicting_designation_family')
        if attrs.family or changes:
            if not attrs.connection: changes['connection'] = designation['connection']
            codes = designation['strength_codes']
            values = {code[1:] if code.startswith('к') and code[1:].isdigit() else code for code in codes}
            if len(values) == 1:
                value = next(iter(values))
                if not attrs.strength: changes['strength'] = value
                elif attrs.strength != value:
                    changes.update(uncertain=True, reason='conflicting_designation_strength')
            elif len(values) > 1:
                changes.update(uncertain=True, reason='conflicting_designation_strength')
            attrs = replace(attrs, **changes)
    unknown = _unknown_core(base.main_text, attrs)
    qualifiers = tuple(re.findall(r'[а-яa-z0-9]+|[<>≤≥=±%]', unknown))
    base = replace(base, attrs=attrs, qualifiers=qualifiers)
    return StructuredProfile(**base.__dict__, designation=designation, unparsed=unknown)
