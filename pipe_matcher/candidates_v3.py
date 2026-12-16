"""Experimental joint size/class-identity transitions mined only from train."""
from collections import defaultdict
import re
from .canonical import canonical_text,canonical_context
from .candidates_v2 import CanonicalGenerator
from .parsing import SIZE,normalize
from .parsing_checked import parse_checked

STRENGTH=re.compile(r'(?<!\w)[кk]\s*\d{2,3}(?!\d)',re.I)

def strength_template(text):
    s=normalize(text);a=parse_checked(s)
    if not a.strength:return None
    if a.strength.isdigit():
        return STRENGTH.sub('{strength}',s,count=1)
    size=SIZE.search(s)
    if not size:return None
    match=re.search(r'(?<!\w)([делкмб]|[nlpqr]\d{2,3})(?:с)?(?=[ -]|$)',s[size.end():])
    if not match or match.group(1)!=a.strength:return None
    start,end=size.end()+match.start(1),size.end()+match.end(1)
    return s[:start]+'{strength}'+s[end:]

def variable_context(text):
    template=strength_template(text)
    return canonical_context(template) if template is not None else None

def compatibility(a):
    return (a.family,a.manufacturing,a.group,a.connection,a.standards,a.strength)

class JointGenerator:
    def __init__(self,train,limit=200):
        train=list(train)
        self.base=CanonicalGenerator(train,limit=limit)
        self.pool=self.base.pool
        self.limit=limit
        self.compatibility=set()
        self.target_shapes=set()
        observed=defaultdict(lambda:{'sizes':set(),'classes':set(),'ids':set(),'template':None})
        for group in train:
            q=parse_checked(group['text'])
            if not q.valid: continue
            for text in group['targets']:
                c=parse_checked(text)
                if not c.valid or q.family!=c.family or q.size!=c.size:continue
                self.compatibility.add(compatibility(c))
                self.target_shapes.add(canonical_context(text))
                if not q.strength or q.strength!=c.strength:continue
                if strength_template(group['text']) is None or strength_template(text) is None:continue
                # Embedded shell/auxiliary sizes cannot be safely scaled by this rule.
                if re.search(r'ппу|skin|скин|трубк|оболоч|изоляц',text,re.I):continue
                key=(variable_context(group['text']),variable_context(text))
                item=observed[key]
                item['sizes'].add(q.size);item['classes'].add(q.strength);item['ids'].add(group['id'])
                item['template']=SIZE.sub('{SIZE}',strength_template(text),count=1)
        self.rules={key:value for key,value in observed.items() if len(value['sizes'])>=2 and len(value['classes'])>=2 and len(value['ids'])>=3}

    def get(self,text):
        q=parse_checked(text)
        if not q.valid:return []
        out={canonical_text(c['text']):dict(c) for c in self.base.get(text) if parse_checked(c['text']).valid}
        if q.strength and strength_template(text) is not None:
            for (signature,_),rule in sorted(self.rules.items()):
                if signature!=variable_context(text):continue
                token=f'к{q.strength}' if q.strength.isdigit() else q.strength
                candidate=rule['template'].replace('{SIZE}',f'{q.diameter}х{q.wall}').replace('{strength}',token)
                c=parse_checked(candidate)
                if not c.valid or c.family!=q.family or c.size!=q.size or c.strength!=q.strength:continue
                if compatibility(c) not in self.compatibility:continue
                if canonical_context(candidate) not in self.target_shapes:continue
                out.setdefault(canonical_text(candidate),{'text':candidate,'source':'generated','provenance':sorted(rule['ids']),
                    'generation_rule':'size_and_preserved_strength','requires_expert_review':True,
                    'support':{'sizes':len(rule['sizes']),'strength_classes':sorted(rule['classes']),'query_groups':len(rule['ids'])}})
        return [out[k] for k in sorted(out)[:self.limit]]
