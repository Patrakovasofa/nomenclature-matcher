"""Attribute routes to whole observed product templates; train-only, no approvals."""
from collections import defaultdict
from decimal import Decimal
import re

from .canonical import canonical_text,canonical_context
from .candidates_v3 import JointGenerator,strength_template
from .parsing import SIZE
from .parsing_checked import parse_checked

STANDARD=re.compile(r'(?:гост\s*(?:р\s*)?|ту\s*|ттт\s*-?\s*)\d[\w.\-/]*')
AUXILIARY=re.compile(r'ппу|skin|скин|трубк|муфт|оболоч|изоляц|\b(?:d|ду|dn)\s*=?\s*\d',re.I)


def attribute_context(text):
    """Keep every residual condition, including quantities, signs and unknown words.

    Manufacturing is a comparison/ranking attribute, as in the historic catalogue.
    Its omission here does not establish engineering interchangeability.
    """
    s=canonical_text(text);a=parse_checked(s)
    if not a.valid:return None
    residual=strength_template(s) or s
    residual=residual.replace('{strength}',' ')
    residual=SIZE.sub(' ',residual,count=1)
    residual=re.sub(r'^(?:насосно-компрессорные\s+трубы|труб[аы])\s*','',residual,count=1)
    residual=re.sub(r'^(?:бесшовная|электросварная|обсадная|насосно-компрессорная|нкт\w*|нкм)\b\s*','',residual,count=1)
    if a.group:
        residual=re.sub(r'\bгруппа\s*'+re.escape(a.group)+r'\b',' ',residual,count=1)
        residual=re.sub(r'^и'+re.escape(a.group)+r'\b',' ',residual,count=1)
    if a.connection:residual=re.sub(r'(?<!\w)'+re.escape(a.connection)+r'(?!\w)',' ',residual,count=1)
    residual=STANDARD.sub(' ',residual)
    # Strip only punctuation left as standalone separators, never signs on numbers.
    residual=re.sub(r'(?<!\S)[,;:\-]+(?!\S)',' ',residual)
    residual=re.sub(r'\s+',' ',residual).strip()
    return (a.family,a.strength,a.group,a.connection,a.standards,residual)


def preserves_labels(query,candidate):
    return all(not getattr(query,key) or getattr(query,key)==getattr(candidate,key)
               for key in ['strength','group','connection'])


def product_format_key(text):
    """Optional clause commas do not create another coating specification.

    Do not erase words, numeric punctuation, signs, or other delimiters.
    Evaluation still uses the original canonical_text method for both versions.
    """
    s=canonical_text(text)
    return re.sub(r',\s*(?=с\s+(?:наружн\w*|внутрен\w*)\s+)', ' ',s)


class AttributeGenerator:
    def __init__(self,train,min_sizes=2,min_groups=2,limit=200):
        if min_sizes<2 or min_groups<2 or limit<1:raise ValueError('Недостаточная поддержка шаблонов или неверный лимит.')
        train=list(train);self.base=JointGenerator(train,limit=limit)
        self.pool=self.base.pool;self.limit=limit
        products=defaultdict(lambda:{'sizes':set(),'ids':set(),'aliases':set()})
        routes=defaultdict(lambda:defaultdict(set))
        for group in train:
            q=parse_checked(group['text'])
            if not q.valid:continue
            context=attribute_context(group['text'])
            for text in group['targets']:
                c=parse_checked(text)
                if not c.valid or c.family!=q.family:continue
                # A product observed in a size-changing historical pair remains a
                # product observation, never a permitted source-query transition.
                if AUXILIARY.search(text) or len(list(SIZE.finditer(text)))!=1:continue
                shape=canonical_context(text)
                product=products[shape];product['sizes'].add(c.size);product['ids'].add(group['id']);product['aliases'].add(text)
                # Attribute relations require an exact-size historical pair.
                if q.size==c.size and preserves_labels(q,c):routes[context][shape].add(group['id'])
        self.products={shape:p for shape,p in products.items() if len(p['sizes'])>=min_sizes and len(p['ids'])>=min_groups}
        self.routes={context:{shape:sorted(ids) for shape,ids in targets.items() if shape in self.products}
                     for context,targets in routes.items()}
        for product in self.products.values():
            raw=min(product['aliases'])
            match=SIZE.search(raw)
            product['prefix']=raw[:match.start()];product['suffix']=raw[match.end():]

    def get(self,text):
        q=parse_checked(text)
        if not q.valid:return []
        base=self.base.get(text)
        out={canonical_text(c['text']):dict(c) for c in base}
        additions={}
        products_seen={product_format_key(c['text']):c for c in out.values()}
        context=attribute_context(text)
        for shape,route_ids in sorted(self.routes.get(context,{}).items()):
            product=self.products[shape]
            # Stay inside the observed diameter and wall envelope. This is a
            # statistical support guard, not a dimensional approval/tolerance.
            if any(not min(Decimal(size[i]) for size in product['sizes'])<=Decimal(q.size[i])<=max(Decimal(size[i]) for size in product['sizes']) for i in [0,1]):continue
            candidate=product['prefix']+f'{q.diameter}х{q.wall}'+product['suffix']
            c=parse_checked(candidate)
            if not c.valid or c.family!=q.family or c.size!=q.size or not preserves_labels(q,c):continue
            if canonical_context(candidate)!=shape:raise ValueError('Перенос изменил полный шаблон изделия.')
            key=canonical_text(candidate)
            if key in out:continue
            entry={'text':candidate,'source':'generated','provenance':sorted(product['ids']),
                'generation_rule':'attribute_condition_template','requires_expert_review':True,
                'route_provenance':route_ids,'request_condition_signature':context[-1],
                'support':{'product_sizes':[list(s) for s in sorted(product['sizes'])],'product_query_groups':len(product['ids']),
                           'exact_size_route_groups':len(route_ids)},
                'review_notes':['Перенос полного исторического шаблона. Наличие изделия и выполнение всех условий заявки требуют проверки.']}
            format_key=product_format_key(candidate)
            if format_key in products_seen:
                existing=products_seen[format_key]
                # Keep the established representative and its score/features.
                # Assign a new list so base catalogue/provenance is not mutated.
                existing['equivalent_generation_evidence']=[*existing.get('equivalent_generation_evidence',[]),entry]
                continue
            additions[key]=entry;products_seen[format_key]=entry
        # Preserve v3 membership at the same candidate budget before appending additions.
        return (list(out.values())+[additions[key] for key in sorted(additions)])[:self.limit]
