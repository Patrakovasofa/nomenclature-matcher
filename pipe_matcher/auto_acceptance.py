"""Validation-selected abstention policy; no engineering approval or model fit."""
import hashlib
import json
import math
from pathlib import Path

FAMILIES = ('НГП', 'ОБС', 'НКТ')
POLICY_VERSION = 'validation-thresholds-v1'


def generator_fingerprint(root, config):
    root = Path(root)
    files = [*sorted((root/'pipe_matcher').glob('*.py')),
             root/config['model_directory']/'model.cbm', root/config['model_directory']/'train.json']
    # Windows-style separators keep the fingerprint identical on every OS.
    content = {'\\'.join(p.relative_to(root).parts): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    content['generator_configuration'] = {k: v for k, v in config.items()
        if k not in ('automatic_acceptance_enabled', 'auto_acceptance_policy')}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def eligibility(attributes, candidate):
    """Necessary descriptive guards, not a certificate of technical suitability."""
    if not candidate: return False, 'no_candidates'
    c = candidate.get('structured_profile', {}).get('attributes', candidate.get('attributes', {}))
    if any(not a.get('family') or not a.get('diameter') or not a.get('wall') or a.get('uncertain')
           for a in (attributes, c)):
        return False, 'unparsed_or_ambiguous_attributes'
    if attributes['family'] != c['family']: return False, 'different_family'
    if any(attributes[k] != c[k] for k in ('diameter', 'wall')): return False, 'different_size'
    if candidate.get('source') == 'new_combination_hypothesis' or candidate.get('new_joint_combination'):
        return False, 'unconfirmed_new_combination'
    if any(v.get('status') == 'contradicts' for v in candidate.get('requirements_comparison', {}).values()):
        return False, 'explicit_requirement_conflict'
    if set(attributes.get('excluded_steel_grades', [])) & set(c.get('steel_grades', [])):
        return False, 'excluded_material'
    score = candidate.get('score')
    if not isinstance(score, (int, float)) or not math.isfinite(score): return False, 'invalid_score'
    return True, 'eligible_for_statistical_selection'


def select_threshold(rows, minimum_accuracy=.8):
    eligible = [r for r in rows if r['eligible']]
    curve = []
    for threshold in sorted({r['score'] for r in eligible}, reverse=True):
        accepted = [r for r in eligible if r['score'] >= threshold]
        correct = sum(r['correct'] for r in accepted)
        curve.append({'threshold': threshold, 'accepted': len(accepted), 'correct': correct,
            'accuracy': correct/len(accepted), 'coverage': len(accepted)/len(rows) if rows else 0})
    feasible = [r for r in curve if r['accuracy'] >= minimum_accuracy]
    best = max(feasible, key=lambda r: (r['accepted'], r['accuracy'], r['threshold'])) if feasible else {
        'threshold': None, 'accepted': 0, 'correct': 0, 'accuracy': None, 'coverage': 0}
    return {**best, 'queries': len(rows), 'eligible_queries': len(eligible),
            'goal_80_accuracy_60_coverage': bool(best['accuracy'] is not None and
                best['accuracy'] >= .8 and best['coverage'] >= .6)}, curve


class AutoAcceptancePolicy:
    def __init__(self, policy, fingerprint):
        if policy.get('version') != POLICY_VERSION or policy.get('generator_fingerprint') != fingerprint:
            raise ValueError('Политика автоподтверждения не соответствует генератору; пересчитайте на validation.')
        if policy.get('selection_split') != 'validation' or policy.get('test_used_for_selection') is not False:
            raise ValueError('Пороги должны подбираться только на validation.')
        self.policy = policy
        self.thresholds = policy['thresholds']
        if set(self.thresholds) != set(FAMILIES): raise ValueError('Missing family thresholds')
        if any(t is not None and (isinstance(t, bool) or not isinstance(t, (int, float))
                                  or not math.isfinite(t) or not 0 <= t <= 1)
               for t in self.thresholds.values()): raise ValueError('Invalid classifier threshold')

    def assess(self, attributes, candidate, retrieval):
        eligible, reason = eligibility(attributes, candidate)
        threshold = self.thresholds.get(attributes.get('family'))
        accepted = False
        if retrieval != self.policy['retrieval']: reason = 'retrieval_policy_mismatch'
        elif not eligible: pass
        elif threshold is None: reason = 'no_validation_threshold_for_family'
        elif candidate['score'] < threshold: reason = 'below_validation_threshold'
        else: accepted, reason = True, 'auto_accepted_validation_threshold'
        return {'accepted': accepted, 'eligible': eligible, 'reason': reason, 'threshold': threshold,
                'score': candidate.get('score') if candidate else None,
                'family': attributes.get('family'), 'selection_split': 'validation',
                'policy_version': self.policy['version'], 'engineering_approved': False}
