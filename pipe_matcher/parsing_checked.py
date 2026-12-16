"""Explicit versioned size checks; the original parser stays reproducible."""
from dataclasses import replace
from decimal import Decimal
import re
from .parsing import parse,normalize,SIZE

def parse_checked(text):
    original=parse(text)
    s=normalize(text)
    if re.search(r'(?:^|[\s(])[-−]\s*\d+(?:\.\d+)?\s*[хx×*]\s*[-−]?\s*\d|\d\s*[хx×*]\s*[-−]\s*\d',s):
        return replace(original,uncertain=True,reason='negative_size')
    matches=list(SIZE.finditer(s))
    if not matches or not original.family or not original.diameter: return original
    main=tuple(Decimal(v) for v in matches[0].groups())
    ambiguous=False
    previous=matches[0]
    for match in matches[1:]:
        current=tuple(Decimal(v) for v in match.groups())
        if current!=main:
            nearby=s[max(previous.end(),match.start()-90):match.start()]
            auxiliary=bool(re.search(r'skin|скин|трубк|муфт|оболоч|изоляц',nearby))
            alternative=bool(re.search(r'\bили\b',nearby))
            if not auxiliary or alternative: ambiguous=True
        previous=match
    return replace(original,uncertain=ambiguous,reason='ambiguous_size' if ambiguous else original.reason if not original.uncertain else '')
