"""Additional literal attributes for the rules experiment; no engineering equivalences."""
from dataclasses import dataclass
import re

from .parsing import Attributes, normalize
from .parsing_checked import parse_checked


@dataclass(frozen=True)
class ExtendedAttributes(Attributes):
    steel_grades: tuple = ()
    excluded_steel_grades: tuple = ()
    coatings: tuple = ()
    insulation: tuple = ()
    impact_requirements: tuple = ()


STEEL = re.compile(r'(?<![а-я0-9])(?:\d{2}[гхмснюфабт][а-я0-9]{0,8}|ст\d[а-я0-9]*)(?![а-я0-9])')
LATIN_STEEL = str.maketrans('cxmhat', 'схмнат')


def steel_tokens(text):
    # Only digit-containing tokens are transliterated, not the surrounding prose.
    text = re.sub(r'[a-zа-я0-9]+', lambda m: m[0].translate(LATIN_STEEL)
                  if any(c.isdigit() for c in m[0]) else m[0], text)
    return tuple(sorted(set(STEEL.findall(text))))


def parse_extended(text):
    base = parse_checked(text)
    s = normalize(text)
    excluded = []
    positive = s
    for m in re.finditer(r'(?:исключая|не допускается|не допускаются|кроме)\s+[^,;.]{1,100}', s):
        excluded.extend(steel_tokens(m[0]))
        positive = positive.replace(m[0], ' ')
    coatings = []
    for m in re.finditer(r'(?:(?:без|с)\s+)?(?:наружн\w*|внутрен\w*)\s+(?:(?:одно|двух|трех)слойн\w*\s+)?покрыт\w*', s):
        side = 'наружное' if 'наруж' in m[0] else 'внутреннее'
        absence = m[0].startswith('без ')
        layers = next((n for word, n in [('однослойн', '1'), ('двухслойн', '2'), ('трехслойн', '3')]
                       if word in m[0]), '')
        coatings.append(('без ' if absence else '') + side + ('; слоев=' + layers if layers else ''))
    insulation = tuple(sorted(set(m[0] for m in re.finditer(
        r'(?:ппу(?:\s*[- ]\s*\d+(?:\.\d+)?(?:\s*мм)?)?(?:\s*-\s*мп)?|пенополиуретан\w*|скин|skin)', s))))
    # Preserve the literal clause: temperatures, thresholds and signs are not erased.
    impacts = tuple(sorted(set(m[0].strip() for m in re.finditer(
        r'(?<!\w)kc[uv][^,;\n]{0,100}?(?=\s+(?:гост|ту|ттт)\b|[,;\n]|$)', s))))
    return ExtendedAttributes(**base.to_dict(), steel_grades=steel_tokens(positive),
                              excluded_steel_grades=tuple(sorted(set(excluded))),
                              coatings=tuple(sorted(set(coatings))), insulation=insulation,
                              impact_requirements=impacts)
