"""Conservative formatting identity; no engineering equivalences are inferred.

Version 1 parsers, data splits and model features deliberately stay unchanged.
"""
import re
from decimal import Decimal
from .parsing import normalize, SIZE

VERSION = 'formatting-v2'

def canonical_text(text):
    s = normalize(text)
    s = re.sub(r'(?<!\w)(гост|ту)(?=\d)', r'\1 ', s)
    s = re.sub(r'\bттт\s*-\s*(?=\d)', 'ттт ', s)
    # This is only whitespace between a standard's year and execution letter.
    s = re.sub(r'(\bгост\s+(?:632|633)-80)\s*([аб])\b', r'\1 \2', s)
    match = SIZE.search(s)
    if match:
        a,b = (format(Decimal(v).normalize(), 'f') for v in match.groups())
        before = s[:match.start()].rstrip()
        before = re.sub(r'(?<=[а-я0-9])-$', '', before)
        after = s[match.end():]
        # Only formal separators next to the main size, not temperatures/signs.
        after = re.sub(r'^\s*-\s*(?=(?:к\d|[а-я](?:\s|$)))', ' ', after)
        s = before + ' ' + a + 'х' + b + after
    s = re.sub(r'(?<=\d)\s*-\s*(?=(?:ту|гост|ттт)\s*\d)', ' ', s)
    s = re.sub(r'(?:,\s*){2,}', ', ', s)
    return re.sub(r'\s+', ' ', s).strip()

def canonical_context(text):
    return SIZE.sub('{SIZE}', canonical_text(text), count=1)
