"""Deterministic preliminary parsers; unknown requirements remain explicit."""
from dataclasses import dataclass, asdict
from decimal import Decimal
import re

SIZE = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*[хx×*]\s*(\d+(?:[.,]\d+)?)", re.I)
# «группа-диаметр-стенка-прочность»: 1-219-16-К48
HYPHEN_SIZE = re.compile(r"(?<![\w.\-/])([1-4])-(\d{2,4}(?:\.\d+)?)-(\d{1,2}(?:\.\d+)?)-(?=[кk]\d{2,3}(?!\d))")
HEAD = re.compile(r"(?<![а-яa-z])(?:труб[аы]\s+(?:электросварн\w*|бесшовн\w*|обсадн\w*|насосно-компрессорн\w*|нкт\w*|нкм\b|пш\b|ош\b|тип\s+\d)|насосно-компрессорные\s+трубы\b)", re.I)

def normalize(text):
    text = str(text).lower().replace('ё', 'е').replace('\xa0', ' ')
    text = re.sub(r'\bили\s+эквивалент\b', '', text)
    text = re.sub(r'(?<=\d),(?=\d)', '.', text)
    text = re.sub(r'(?<=\d)\s*[хx×*]\s*(?=\d)', 'х', text)
    text = re.sub(r'(?<!\w)k(?=\d)', 'к', text)
    text = HYPHEN_SIZE.sub(r'\1 \2х\3-', text)
    text = re.sub(r'\s+', ' ', text).strip(' ,;\"\'')
    return re.sub(r'\s+или$', '', text).strip(' ,;')

def split_replacements(text):
    starts = [m.start() for m in HEAD.finditer(text)]
    if not starts:
        return [normalize(text)] if normalize(text) else []
    out = []
    for i, start in enumerate(starts):
        part = text[start:starts[i+1] if i+1 < len(starts) else len(text)]
        part = re.split(r'\b(?:по\s+цене|цена|ценой)\b', part, maxsplit=1, flags=re.I)[0]
        if normalize(part): out.append(normalize(part))
    return sorted(set(out))

@dataclass(frozen=True)
class Attributes:
    family: str = ''
    diameter: str = ''
    wall: str = ''
    strength: str = ''
    group: str = ''
    manufacturing: str = ''
    connection: str = ''
    standards: tuple = ()
    requirements: tuple = ()
    uncertain: bool = False
    reason: str = ''

    @property
    def size(self): return (self.diameter, self.wall)
    @property
    def valid(self): return bool(self.family and self.diameter and self.wall and not self.uncertain)
    def to_dict(self): return asdict(self)

def parse(text):
    s = normalize(text)
    if re.match(r'труб[аы]\s+обсад', s): family = 'ОБС'
    elif re.match(r'(?:труб[аы]\s+(?:нкт\w*|нкм\b|насосно-компрессор)|насосно-компрессорные\s+трубы)', s): family = 'НКТ'
    elif re.match(r'труб[аы]\s+(?:электросвар|бесшов|пш\b|ош\b|тип\s+\d)', s): family = 'НГП'
    else: return Attributes(reason='unknown_family')
    matches = list(SIZE.finditer(s))
    if not matches: return Attributes(family=family, reason='size_missing')
    first = matches[0]
    diameter, wall = (format(Decimal(v).normalize(), 'f') for v in first.groups())
    if Decimal(diameter) <= 0 or Decimal(wall) <= 0:
        return Attributes(family=family, reason='invalid_size')
    # Auxiliary sizes are allowed only when the intervening text names an auxiliary part.
    uncertain = any(m.groups() != first.groups() and not re.search(r'skin|скин|трубк|муфт|оболоч|изоляц', s[first.end():m.start()]) for m in matches[1:])
    strength = re.search(r'(?<!\w)к\s*(\d{2,3})(?!\d)', s)
    group = re.search(r'(?:группа\s*|(?<!\w)и)([1-4])\b', s)
    if not group: group = re.search(r'к\d{2,3}\s*-\s*([1-4])\b', s)
    connection = re.search(r'(?<!\w)(оттм|оттг|отбт|нкм|нктв|б-д|б-м)(?!\w)', s)
    if not strength and family != 'НГП':
        strength = re.search(r'(?<!\w)([делкмб]|[nlpqr]\d{2,3})(?:с)?(?=[ -]|$)', s[first.end():])
    standards = tuple(sorted(set(re.findall(r'(?:гост\s*(?:р\s*)?|ту\s*|ттт\s*-?\s*)\d[\w.\-/]*', s))))
    req = tuple(sorted(set(re.findall(r'(?:внутрен\w*\s+покрыт\w*|наружн\w*\s+покрыт\w*|kcu|kcv|исключая|не допускается|ппу|конструкци[яи]\s*№?\s*\d+)', s))))
    method = 'электросварная' if re.search(r'электросвар|\bпш\b|\bош\b', s) else 'бесшовная' if 'бесшов' in s else ''
    return Attributes(family, diameter, wall, strength.group(1) if strength else '', group.group(1) if group else '', method, connection.group(1) if connection else '', standards, req, uncertain, 'ambiguous_size' if uncertain else '')

def size_template(text):
    return SIZE.sub('{SIZE}', normalize(text), count=1)

def context(text):
    # Full normalized request minus size: preserves coupled standards and requirements.
    return size_template(text)
