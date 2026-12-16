"""Versioned candidate generator using formatting-equivalent contexts only."""
from collections import defaultdict
from .canonical import canonical_text, canonical_context
from .parsing import parse, SIZE

class CanonicalGenerator:
    def __init__(self, train, min_sizes=2, limit=200):
        self.limit, self.min_sizes = limit, min_sizes
        self.pool = {}
        observed = defaultdict(lambda: defaultdict(set))
        examples = defaultdict(set)
        self.templates = {}
        for group in train:
            q = parse(group['text'])
            if not q.valid: continue
            signature = canonical_context(group['text'])
            for text in group['targets']:
                c = parse(text)
                if not c.valid or c.family != q.family or c.size != q.size: continue
                key = canonical_text(text)
                entry = self.pool.setdefault(key, {'text': text, 'source': 'history', 'provenance': [], 'aliases': []})
                if group['id'] not in entry['provenance']: entry['provenance'].append(group['id'])
                if text not in entry['aliases']: entry['aliases'].append(text)
                template = canonical_context(text)
                observed[signature][template].add(q.size)
                examples[(signature,template)].add(group['id'])
                self.templates[(signature,template)] = SIZE.sub('{SIZE}', text, count=1)
        self.rules = {signature: {t: sorted(sizes) for t,sizes in targets.items() if len(sizes)>=min_sizes} for signature,targets in observed.items()}
        self.examples = examples
        self.index = defaultdict(list)
        for value in self.pool.values():
            a = parse(value['text'])
            self.index[(a.family,a.size)].append(value)

    def get(self, text):
        q = parse(text)
        if not q.valid: return []
        out = {canonical_text(c['text']): dict(c) for c in self.index.get((q.family,q.size), [])}
        signature = canonical_context(text)
        for template in sorted(self.rules.get(signature, {})):
            raw_template = self.templates[(signature,template)]
            candidate = raw_template.replace('{SIZE}', f'{q.diameter}х{q.wall}')
            c = parse(candidate)
            if c.valid and c.family == q.family and c.size == q.size:
                out.setdefault(canonical_text(candidate), {'text':candidate,'source':'generated','provenance':sorted(self.examples[(signature,template)]),'aliases':[]})
        return [out[k] for k in sorted(out)[:self.limit]]
