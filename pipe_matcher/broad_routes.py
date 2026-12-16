"""Broader source contexts to whole observed offers with explicit requirement gaps."""
from collections import defaultdict
from decimal import Decimal

from .canonical import canonical_context, canonical_text
from .parsing import SIZE
from .product_profile import compare_requirements, profile
from .template_routes import expanded_entries

LEVELS = (('core', 1), ('without_method', 2), ('material_standard', 3),
          ('method_standard', 3), ('family_standard', 4))
PROTOCOL = {'version': 'broad-whole-offer-v1', 'levels_minimum_requests': dict(LEVELS),
    'additional_candidate_limit': 64, 'whole_target_preserved': True,
    'independent_material_standard_composition': False,
    'nonzero_size_changes_require_observed_exact_source_size': True,
    'secondary_size_or_insulation_skin_template_resized': False,
    'minimum_wall_positive': True, 'source_contexts_ignore_requirement_text_but_keep_it_in_output': True,
    'ranker': 'same frozen CatBoost v3, no penalties or extra learned scores',
    'automatic_acceptance_enabled': False}


def keys(p):
    a = p.attrs
    if not a.valid:
        return {}
    if not (a.standards or a.steel_grades or a.strength):
        return {}
    family, steel, strength, standards = a.family, a.steel_grades, a.strength, a.standards
    return {
        'core': (family, a.manufacturing, steel, strength, a.group, a.connection, standards),
        'without_method': (family, steel, strength, a.group, a.connection, standards),
        'material_standard': (family, steel, strength, standards) if steel or strength else None,
        'method_standard': (family, a.manufacturing, standards) if standards else None,
        'family_standard': (family, standards) if standards else None,
    }


class BroadRoutes:
    def __init__(self, groups):
        self.groups = list(groups)
        self.source_ids = {g['id'] for g in self.groups}
        if len(self.source_ids) != len(self.groups):
            raise ValueError('Duplicate request IDs.')
        self.observed = {canonical_text(t) for g in self.groups for t in g['targets']}
        self.routes = defaultdict(lambda: defaultdict(dict))
        self.context_requests = defaultdict(set)
        for group in self.groups:
            p = profile(group['text']); q = p.attrs
            contexts = keys(p)
            for level, _ in LEVELS:
                if contexts.get(level) is not None:
                    self.context_requests[(level, contexts[level])].add(group['id'])
            for target in sorted(set(group['targets'])):
                c = profile(target).attrs
                if not q.valid or not c.valid or q.family != c.family:
                    continue
                if q.diameter == c.diameter:
                    mode = ('wall_delta', format((Decimal(c.wall) - Decimal(q.wall)).normalize(), 'f'))
                else:
                    mode = ('exact_size_route', *q.size, *c.size)
                route = (canonical_context(target), mode)
                evidence = {'request_id': group['id'], 'request': group['text'], 'offered': target,
                    'source_size': q.size, 'target_size': c.size,
                    'request_source_refs': group.get('provenance', []),
                    'pair_source_refs': group.get('target_provenance', {}).get(canonical_text(target), [])}
                for level, _ in LEVELS:
                    if contexts.get(level) is not None:
                        self.routes[(level, contexts[level])][route].setdefault(group['id'], evidence)

    def generate(self, text):
        p = profile(text); q = p.attrs
        contexts = keys(p)
        chosen = {}
        for level_index, (level, minimum) in enumerate(LEVELS):
            context = contexts.get(level)
            if context is None:
                continue
            key = (level, context)
            for route, all_evidence in sorted(self.routes.get(key, {}).items()):
                shape, mode = route
                evidence = all_evidence
                if mode[0] == 'exact_size_route':
                    if q.size != tuple(mode[1:3]):
                        continue
                    diameter, wall = mode[3:5]
                else:
                    delta = Decimal(mode[1])
                    diameter, wall = q.diameter, str(Decimal(q.wall) + delta)
                    if delta:
                        evidence = {uid: e for uid, e in evidence.items() if tuple(e['source_size']) == q.size}
                if len(evidence) < minimum or Decimal(wall) <= 0 or Decimal(diameter) <= 0:
                    continue
                target_size = (format(Decimal(diameter).normalize(), 'f'), format(Decimal(wall).normalize(), 'f'))
                aliases = sorted({e['offered'] for e in evidence.values()})
                # Prefer an actual offer at this size over any template transfer.
                aliases.sort(key=lambda raw: (profile(raw).attrs.size != target_size, raw))
                candidate = None
                for raw in aliases:
                    offered = profile(raw)
                    if offered.attrs.size == target_size:
                        candidate = raw
                        break
                    if len(list(SIZE.finditer(raw))) != 1 or any(
                        field in offered.requirements for field in ('insulation', 'skin')):
                        continue
                    match = SIZE.search(raw)
                    candidate = raw[:match.start()] + f'{target_size[0]}х{target_size[1]}' + raw[match.end():]
                    break
                if candidate is None:
                    continue
                c = profile(candidate).attrs
                if not c.valid or c.family != q.family or c.size != target_size:
                    raise ValueError('A whole-offer route produced invalid dimensions or family.')
                if canonical_context(candidate) != shape:
                    raise ValueError('A route changed the whole target specification.')
                size_support = {tuple(e['target_size']) for e in all_evidence.values()}
                outside = any(not min(Decimal(s[i]) for s in size_support) <= Decimal(target_size[i])
                    <= max(Decimal(s[i]) for s in size_support) for i in (0, 1))
                comparison = compare_requirements(text, candidate)
                score = (len(evidence) + 1) / (len(self.context_requests[key]) + 2)
                entry = {'text': candidate, 'source': 'history' if canonical_text(candidate) in self.observed else 'generated',
                    'generation_rule': 'broad_whole_offer', 'backoff_level': level,
                    'support_requests': len(evidence), 'context_requests': len(self.context_requests[key]),
                    'route_frequency_score': score, 'route_mode': mode,
                    'route_provenance': sorted(evidence), 'provenance': sorted(all_evidence),
                    'route_evidence': [evidence[uid] for uid in sorted(evidence)[:3]],
                    'target_template': shape, 'outside_observed_size_envelope': outside,
                    'requirements_comparison': comparison, 'query_conditions_text': text,
                    'requires_expert_review': True, 'engineering_approved': False, 'inventory_confirmed': False,
                    'review_notes': ['Поиск основной трубы по более общему контексту истории.',
                        'Неуказанные покрытие, изоляция, комплектация и требования не считаются выполненными.',
                        'Историческое наблюдение не подтверждает техническую пригодность или наличие изделия.']}
                rank = (level_index, -score, canonical_text(candidate), repr(mode))
                old = chosen.get(canonical_text(candidate))
                if old is None or rank < old[0]:
                    chosen[canonical_text(candidate)] = (rank, entry)
        return [entry for _, entry in sorted(chosen.values(), key=lambda item: item[0])][:64]


def broad_entries(reference, old_router, router, text):
    entries = {canonical_text(e['text']): e for e in expanded_entries(reference, old_router, text)}
    for candidate in router.generate(text):
        key = canonical_text(candidate['text'])
        if key in entries:
            entries[key] = {**entries[key], 'broad_route_evidence': candidate}
        else:
            entries[key] = candidate
    return [{**entries[k], 'requirements_comparison': compare_requirements(text, entries[k]['text']),
             'query_conditions_text': text, 'requires_expert_review': True,
             'inventory_confirmed': False, 'engineering_approved': False} for k in sorted(entries)]
