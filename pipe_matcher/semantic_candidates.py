"""Train-derived main templates and observed requirement bundles, one frozen model."""
from collections import Counter, defaultdict
from decimal import Decimal
import re

from .attribute_mutations import append_to_vacant_tail
from .canonical import canonical_text
from .parsing import SIZE
from .semantic_profile import semantic_profile, semantic_features, standard_vocabulary

PROTOCOL = {'version': 'semantic-main-v1', 'main_context_support': 2,
    'group_retention_support': 3, 'requirement_bundles': 'joint observed values only, frequency ordered',
    'unobserved_numeric_values_generated': False, 'automatic_reverse_size_routes': False,
    'size_routes': 'zero shift supported in context, nonzero only exact observed source size',
    'new_requirement_combinations': 'unverified, vacant positions 5-20 only',
    'identity': 'every valid request, availability and technical suitability unconfirmed',
    'is_identity_feature': 'prepared for next fit; frozen 206-feature model does not use it',
    'fit_calls': 0, 'automatic_acceptance_enabled': False}


def group_slot(text):
    size = SIZE.search(text)
    if not size: return None
    m = re.search(r'(?<!\w)и([1-4])[- ]*$', text[:size.start()])
    if m: return m.span(1), 'prefix'
    m = re.search(r'(?<!\w)к\d{2,3}-([1-4])(?!\d)', text)
    return (m.span(1), 'suffix') if m else None


def context(p, omit_group=False):
    a = p.attrs
    return (a.family, a.manufacturing, a.steel_grades, a.strength,
            '' if omit_group else a.group, a.connection, a.standards)


class SemanticReference:
    def __init__(self, groups):
        self.groups = list(groups); self.source_ids = {g['id'] for g in self.groups}
        if len(self.source_ids) != len(self.groups): raise ValueError('Duplicate source IDs')
        self.vocabulary = standard_vocabulary(self.groups)
        self.group_evidence = defaultdict(set)
        self.group_routes = defaultdict(dict); self.routes = defaultdict(dict)
        self.bundles = defaultdict(lambda: defaultdict(set)); self.slot_counts = defaultdict(lambda: defaultdict(set))
        self.main_keys = set()
        self.size_routes = defaultdict(set); self.observed = set()
        pairs = []
        for g in self.groups:
            q = semantic_profile(g['text'], self.vocabulary)
            for text in g['targets']:
                c = semantic_profile(text, self.vocabulary); self.observed.add(c.full_key)
                if not q.attrs.valid or not c.attrs.valid or q.attrs.family != c.attrs.family: continue
                pairs.append((g['id'], q, c)); self.main_keys.add(c.key)
                if q.attrs.group and q.attrs.group == c.attrs.group:
                    a = q.attrs
                    self.group_evidence[(a.family,a.manufacturing,a.strength,a.standards,a.group)].add(g['id'])
                if q.attrs.size != c.attrs.size:
                    key = (q.attrs.family, q.attrs.standards, q.attrs.size, c.attrs.standards, c.attrs.size)
                    self.size_routes[key].add(g['id'])
                self.bundles[c.key][c.conditions_text].add(g['id'])
                for slot in c.slots:
                    if 'value_span' in slot:
                        # Values are descriptive counts in the same main key;
                        # joint observed bundles, not an independent cross product, are rendered.
                        key = (c.key,slot['field'],slot.get('unit',''),slot.get('local_test_context',''))
                        self.slot_counts[key][slot['value']].add(g['id'])
        for uid, q, c in pairs:
            if not (q.attrs.standards or q.attrs.strength or q.attrs.steel_grades): continue
            mode = ('same_size',) if q.attrs.size == c.attrs.size else ('exact',q.attrs.size,c.attrs.size)
            key = (context(q), c.key, mode)
            self.routes[key][uid] = c
            slot = group_slot(c.main_text)
            if (slot and q.attrs.group == c.attrs.group and q.attrs.group and
                q.attrs.size == c.attrs.size):
                a,b = slot[0]
                masked = SIZE.sub('{SIZE}',c.main_text[:a]+'{GROUP}'+c.main_text[b:],count=1)
                self.group_routes[(context(q,True),masked,slot[1])][uid] = c

    def profile(self,text): return semantic_profile(text,self.vocabulary,self.group_evidence)

    def entry(self,text,query,ids,rule,**extra):
        c = self.profile(text)
        return {'text':text,'source':'history' if c.full_key in self.observed else 'generated',
            'generation_rule':rule,'support_requests':len(ids),'provenance':sorted(ids),
            'semantic_profile':c.to_dict(),'semantic_features':semantic_features(query,text,self.vocabulary,self.group_evidence),
            'conditions_status':'unconfirmed','engineering_approved':False,'inventory_confirmed':False,
            'requires_expert_review':True,'review_notes':['Основное описание отделено от условий; наличие и гарантированные свойства не подтверждены.'],**extra}

    def generate(self,text):
        q = self.profile(text)
        if not q.attrs.valid: return {'base':[],'hypothesis':[]}
        base = {}; hypotheses = {}
        def add(entry,novel=False):
            dest = hypotheses if novel else base; key = self.profile(entry['text']).full_key
            if key not in dest or entry['support_requests'] > dest[key]['support_requests']: dest[key] = entry
        add(self.entry(q.normalized,text,(), 'request_identity', identity_candidate=True))
        for (ctx,target_key,mode), evidence in sorted(self.routes.items(),key=lambda item:repr(item[0])):
            if ctx != context(q) or len(evidence)<2: continue
            size = q.attrs.size if mode[0]=='same_size' else mode[2] if q.attrs.size==mode[1] else None
            if size is None: continue
            for uid, carrier in sorted(evidence.items()):
                if carrier.attrs.size != size and len(list(SIZE.finditer(carrier.main_text)))!=1: continue
                core = SIZE.sub(f'{size[0]}х{size[1]}',carrier.main_text,count=1)
                if self.profile(core).key != target_key: continue
                add(self.entry(core,text,evidence,'semantic_main_route',route_mode=mode))
                for bundle, ids in sorted(self.bundles[target_key].items(),key=lambda item:(-len(item[1]),item[0]))[:3]:
                    if not bundle: continue
                    # Secondary component sizes are never carried to a new main size.
                    if carrier.attrs.size != size and re.search(r'ппу|skin|скин|оболоч',bundle,re.I): continue
                    complete=core+' '+bundle
                    add(self.entry(complete,text,ids,'observed_requirement_bundle',
                        new_joint_combination=True,requirement_bundle_support=len(ids),
                        main_route_source_ids=sorted(evidence),requirement_source_ids=sorted(ids)),True)
                break
        for (ctx,masked,style), evidence in sorted(self.group_routes.items(),key=lambda item:repr(item[0])):
            if ctx!=context(q,True) or not q.attrs.group or len(evidence)<3: continue
            core=masked.replace('{SIZE}',f'{q.attrs.diameter}х{q.attrs.wall}').replace('{GROUP}',q.attrs.group)
            p=self.profile(core)
            if not p.attrs.valid or p.attrs.group!=q.attrs.group: continue
            novel=p.key not in self.main_keys
            add(self.entry(core,text,evidence,'supported_group_and_size_retention',group_rendering=style,
                group_rule_support=len(evidence),group_placement_is_learned=True,
                new_joint_combination=novel),novel)
        return {'base':[base[k] for k in sorted(base)],'hypothesis':[hypotheses[k] for k in sorted(hypotheses) if k not in base]}

    def facts(self):
        identity=[g['id'] for g in self.groups if any(self.profile(g['text']).full_key==self.profile(t).full_key for t in g['targets'])]
        counts=Counter()
        for g in self.groups:
            for t in [g['text'],*g['targets']]:
                counts['descriptions']+=1; counts['repairs']+=len(self.profile(t).repairs)
        return {'train_groups':len(self.groups),'identity_groups':len(identity),
            'identity_fraction':len(identity)/len(self.groups) if self.groups else 0,
            'identity_source_ids':identity,'standard_vocabulary_size':len(self.vocabulary),
            'normalization':dict(counts),
            'directed_size_routes':[{'family':k[0],'source_standards':k[1],'source_size':k[2],
                'target_standards':k[3],'target_size':k[4],'support_requests':len(v),'source_ids':sorted(v)} for k,v in sorted(self.size_routes.items(),key=lambda item:repr(item[0]))],
            'group_rules':[{'source_context':k[0],'masked_target':k[1],'placement':k[2],
                'support_requests':len(v),'source_ids':sorted(v)} for k,v in sorted(self.group_routes.items(),key=lambda item:repr(item[0]))],
            'slot_distributions':[{'main_key':k[0],'field':k[1],'unit':k[2],'test_context':k[3],
                'values':[{'value':v,'support_requests':len(ids),'source_ids':sorted(ids)} for v,ids in sorted(values.items())]}
                for k,values in sorted(self.slot_counts.items(),key=lambda item:repr(item[0]))]}

