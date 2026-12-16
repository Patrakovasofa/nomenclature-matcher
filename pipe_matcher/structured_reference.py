"""Source-only directional whole-description rules and literal-size retrieval."""
from collections import defaultdict
from functools import lru_cache
import hashlib
import json

from .canonical import canonical_text, canonical_context
from .designation_grammar import structured_profile
from .parsing import SIZE
from .rules import BM25
from .semantic_candidates import SemanticReference


def source_fingerprint(groups):
    return hashlib.sha256(json.dumps(groups, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_context(p):
    a = p.attrs
    # Unknown qualifiers are retained. A new grammar must not silently equate
    # unknown grades, connection categories, or API specification levels.
    return (a.family, a.manufacturing, a.steel_grades, a.excluded_steel_grades,
            a.strength, a.group, a.connection, a.standards, p.qualifiers)


class StructuredReference:
    def __init__(self, groups, minimum_support=2, retrieval_limit=12):
        self.groups = list(groups)
        self.source_ids = {g['id'] for g in self.groups}
        if len(self.source_ids) != len(self.groups): raise ValueError('Duplicate source IDs')
        self.minimum_support, self.retrieval_limit = minimum_support, retrieval_limit
        self.semantic = SemanticReference(self.groups)
        self.vocabulary = self.semantic.vocabulary
        self.profile = lru_cache(maxsize=30000)(lambda text: structured_profile(
            text, self.vocabulary, self.semantic.group_evidence))
        self.routes = defaultdict(dict)
        self.catalogue = {}
        for group in self.groups:
            q = self.profile(group['text'])
            for text in sorted(set(group['targets'])):
                c = self.profile(text)
                if not c.attrs.valid: continue
                key = canonical_text(text)
                entry = self.catalogue.setdefault(key, {'text': text, 'provenance': set()})
                entry['provenance'].add(group['id'])
                if not q.attrs.valid or q.attrs.family != c.attrs.family: continue
                mode = ('same_size',) if q.attrs.size == c.attrs.size else ('exact', q.attrs.size, c.attrs.size)
                route = (source_context(q), canonical_context(text), mode)
                self.routes[route][group['id']] = {'text': text, 'source_size': q.attrs.size,
                    'target_size': c.attrs.size, 'request': group['text'],
                    'source_refs': group.get('target_provenance', {}).get(key, [])}
        self.catalogue = [{**self.catalogue[k], 'provenance': sorted(self.catalogue[k]['provenance'])}
                          for k in sorted(self.catalogue)]
        self.documents = [self.profile(c['text']).main_text for c in self.catalogue]
        self.bm25 = BM25(self.documents)
        self.embedding_scores = None
        self.encoder = None
        self.revision = None

    def enable_embeddings(self, query_texts=()):
        """Local, frozen encoder; no fitting, network download, or vector server."""
        from e5_baseline import load_encoder, encode
        self.encoder, self.revision = load_encoder(False, None, 4)
        self.embeddings, _ = encode(self.encoder, self.revision, self.documents, 'passage', 32)
        self.query_embeddings = {}
        if query_texts:
            docs = [self.profile(t).main_text for t in query_texts]
            vectors, _ = encode(self.encoder, self.revision, docs, 'query', 32)
            self.query_embeddings.update(zip(query_texts, vectors))

    def entry(self, text, ids, rule, **metadata):
        return {'text': text, 'source': 'history' if canonical_text(text) in self.observed else 'generated',
                'generation_rule': rule, 'provenance': sorted(ids), 'support_requests': len(ids),
                'requires_expert_review': True, 'engineering_approved': False,
                'inventory_confirmed': False, 'conditions_status': 'unconfirmed',
                'review_notes': ['Историческое наблюдение; допустимость и наличие не подтверждены.'],
                **metadata}

    @property
    def observed(self):
        if not hasattr(self, '_observed'):
            self._observed = {canonical_text(c['text']) for c in self.catalogue}
        return self._observed

    def generate(self, text):
        q = self.profile(text)
        if not q.attrs.valid: return {'base': [], 'hypothesis': []}
        pools = self.semantic.generate(text)
        base = {canonical_text(c['text']): c for c in pools['base']}
        for (ctx, template, mode), evidence in sorted(self.routes.items(), key=lambda item: repr(item[0])):
            if ctx != source_context(q) or len(evidence) < self.minimum_support: continue
            size = q.attrs.size if mode[0] == 'same_size' else mode[2] if q.attrs.size == mode[1] else None
            if size is None: continue
            for uid, row in sorted(evidence.items(), key=lambda item: (item[1]['target_size'] != size, item[0])):
                candidate = row['text']
                if row['target_size'] != size:
                    p = self.profile(candidate)
                    if (len(list(SIZE.finditer(candidate))) != 1 or p.attrs.insulation
                        or any(word in candidate.lower() for word in ('ппу', 'skin', 'скин', 'оболоч'))): continue
                    candidate = SIZE.sub(f'{size[0]}х{size[1]}', candidate, count=1)
                c = self.profile(candidate)
                if not c.attrs.valid or c.attrs.family != q.attrs.family or c.attrs.size != size: continue
                if canonical_context(candidate) != template: raise ValueError('Whole target changed')
                entry = self.entry(candidate, evidence, 'structured_whole_target_route',
                    route_mode=mode, route_provenance=sorted(evidence),
                    direction='source_to_target_only', rule_status='historical_observation')
                base.setdefault(canonical_text(candidate), entry)
                break
        return {'base': list(base.values()), 'hypothesis': pools['hypothesis']}

    def retrieve(self, text, method='bm25'):
        if method not in ('none', 'bm25', 'hybrid'): raise ValueError('Unknown retrieval method')
        q = self.profile(text)
        if method == 'none' or not q.attrs.valid: return []
        eligible = [i for i, e in enumerate(self.catalogue)
                    if (c := self.profile(e['text']).attrs).valid
                    and c.family == q.attrs.family and c.size == q.attrs.size]
        lists = {'bm25': sorted(eligible, key=lambda i: (
            -self.bm25.score(q.main_text, self.documents[i]), canonical_text(self.catalogue[i]['text'])))}
        cosine = None
        if method == 'hybrid':
            if self.encoder is None: raise ValueError('Enable frozen embeddings explicitly before hybrid retrieval')
            from e5_baseline import encode
            vector = self.query_embeddings.get(text)
            if vector is None:
                vector = encode(self.encoder, self.revision, [q.main_text], 'query', 32)[0][0]
            cosine = self.embeddings @ vector
            lists['embedding'] = sorted(eligible, key=lambda i: (-float(cosine[i]), canonical_text(self.catalogue[i]['text'])))
        selected = {}
        for name, indices in lists.items():
            for rank, index in enumerate(indices[:self.retrieval_limit], 1):
                row = self.catalogue[index]
                e = selected.setdefault(index, self.entry(row['text'], row['provenance'],
                    'retrieved_observed_product', retrieval_methods=[], retrieval_ranks={},
                    retrieval_size_policy='exact_literal_family_and_size'))
                e['retrieval_methods'].append(name); e['retrieval_ranks'][name] = rank
                if name == 'embedding': e['retrieval_cosine'] = float(cosine[index])
        return [selected[i] for i in sorted(selected)]

    def ledger(self):
        rules = []
        for (ctx, template, mode), evidence in sorted(self.routes.items(), key=lambda item: repr(item[0])):
            if len(evidence) < self.minimum_support: continue
            rules.append({'id': hashlib.sha256(repr((ctx, template, mode)).encode()).hexdigest(),
                'source_context': ctx, 'target_template': template, 'size_mode': mode,
                'direction': 'source_to_target_only', 'status': 'historical_observation',
                'engineering_approved': False, 'support_requests': len(evidence),
                'source_ids': sorted(evidence), 'examples': [evidence[k] for k in sorted(evidence)[:3]]})
        return {'version': 'structured-rules-v1', 'source_scope': 'train',
                'source_fingerprint': source_fingerprint(self.groups), 'source_ids': sorted(self.source_ids),
                'minimum_support_requests': self.minimum_support, 'rules': rules,
                'engineering_rules': [], 'automatic_reverse_rules': False,
                'size_and_strength_equivalences_added': False}
