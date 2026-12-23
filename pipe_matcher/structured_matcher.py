"""Structured candidate generation with one unchanged CatBoost v3 classifier."""
from pathlib import Path
import re

from .attribute_mutations import append_to_vacant_tail
from .attribute_profile import attribute_profile, corrected_requirement_comparison
from .auto_acceptance import AutoAcceptancePolicy, generator_fingerprint
from .broad_experiment import broad_scores
from .canonical import canonical_text
from .data import load
from .mutation_experiment import MutationExperimentMatcher
from .structured_reference import StructuredReference

ROOT = Path(__file__).resolve().parents[1]


def echo_key(text):
    """Comparison key that ignores formatting, to recognise the request itself."""
    return re.sub(r'[^0-9a-zа-я.]', '', canonical_text(text)).strip('.')


class StructuredMatcher:
    backend = 'structured_recommender'
    scope = history_scope = 'train'

    def __init__(self, root=ROOT, retrieval=None, groups=None, auto_acceptance=None):
        self.root = Path(root)
        self.config = load(self.root / 'config/structured_v1.json')
        if self.config['engineering_rules']:
            raise ValueError('Unreviewed external engineering rules')
        self.automatic_acceptance_enabled = (self.config['automatic_acceptance_enabled']
            if auto_acceptance is None else auto_acceptance)
        self.acceptance_policy = None
        if self.automatic_acceptance_enabled:
            if groups is not None: raise ValueError('Automatic selection requires the fixed train source')
            self.acceptance_policy = AutoAcceptancePolicy(
                load(self.root/self.config['auto_acceptance_policy']), generator_fingerprint(self.root, self.config))
        self.retrieval = retrieval or self.config['default_retrieval']
        if self.retrieval not in ('none', 'bm25', 'hybrid'): raise ValueError('Unknown retrieval method')
        self.baseline = MutationExperimentMatcher(self.root / self.config['model_directory'], groups=groups)
        self.model_matcher = self.baseline.parent.model_matcher
        self.train = self.model_matcher.train
        self.reference = StructuredReference(self.train, self.config['exact_context_minimum_requests'],
                                             self.config['retrieval_candidates_per_method'])
        self.parse_fn = lambda text: self.reference.profile(text).attrs
        import hashlib
        self.model_sha256 = hashlib.sha256((self.root / self.config['model_directory'] / 'model.cbm').read_bytes()).hexdigest()

    def prepare_embeddings(self, texts=()):
        self.reference.enable_embeddings(texts)

    def match(self, text, top_k=5, retrieval=None):
        if top_k < 1: raise ValueError('top_k must be positive')
        method = retrieval or self.retrieval
        if method not in ('none', 'bm25', 'hybrid'): raise ValueError('Unknown retrieval method')
        q = self.reference.profile(text)
        if not q.attrs.valid:
            return {'request': text, 'backend': self.backend, 'release': 'structured_v1',
                'history_scope': 'train', 'attributes': q.attrs.to_dict(),
                'structured_profile': q.to_dict(), 'retrieval': method, 'candidate_count': 0,
                'baseline_candidate_count': 0, 'added_base_candidates': 0, 'retrieved_candidates': 0,
                'hypothesis_count': 0, 'withheld_hypotheses': [], 'candidates': [],
                'status': 'not_found', 'reason': q.attrs.reason or 'invalid_request',
                'automatic_acceptance_enabled': self.automatic_acceptance_enabled,
                'auto_accepted': False, 'model_fit_calls': 0}
        prepared = text
        # A standalone recognized designation gets an explicit product label
        # for the frozen model; its literal dimensions/codes are unchanged.
        if q.attrs.valid and not attribute_profile(text).attrs.valid:
            name = {'ОБС': 'обсадная', 'НКТ': 'НКТ', 'НГП': 'бесшовная'}[q.attrs.family]
            prepared = 'Труба ' + name + ' ' + text
        old = self.baseline.match(prepared, 10000)
        old_base = [e for e in old['candidates'] if e['source'] != 'new_combination_hypothesis']
        old_hypotheses = [e for e in old['candidates'] + old['withheld_hypotheses']
                          if e['source'] == 'new_combination_hypothesis']
        pools = self.reference.generate(prepared)
        retrieved = self.reference.retrieve(prepared, method)
        base = {canonical_text(e['text']): e for e in old_base}
        additions = {}
        for e in pools['base'] + retrieved:
            key = canonical_text(e['text'])
            if key not in base:
                additions.setdefault(key, e)
            elif e.get('retrieval_methods'):
                base[key] = {**base[key], 'retrieval_methods': e['retrieval_methods']}
        def score(entries):
            return broad_scores(self.model_matcher, prepared, [{**e,
                'requirements_comparison': corrected_requirement_comparison(prepared, e['text'])}
                for e in entries])
        for e in score(list(additions.values())): base[canonical_text(e['text'])] = e
        # The request itself is not a replacement: never offer it back.
        echoes = {echo_key(text), echo_key(prepared)}
        base = {k: e for k, e in base.items() if echo_key(e['text']) not in echoes}
        ranked = sorted(base.values(), key=lambda e: (-e['score'], canonical_text(e['text'])))
        novel = {canonical_text(e['text']): e for e in old_hypotheses
                 if canonical_text(e['text']) not in base}
        new_novel = {canonical_text(e['text']): e for e in pools['hypothesis']
                     if canonical_text(e['text']) not in base and canonical_text(e['text']) not in novel}
        for e in score(list(new_novel.values())):
            e['source'] = 'new_combination_hypothesis'
            novel[canonical_text(e['text'])] = e
        novel = {k: e for k, e in novel.items() if echo_key(e['text']) not in echoes}
        hypotheses = sorted(novel.values(), key=lambda e: (-e['score'], canonical_text(e['text'])))
        displayed, withheld = append_to_vacant_tail(ranked, hypotheses)
        for e in displayed + withheld:
            p = self.reference.profile(e['text'])
            e['attributes'] = p.attrs.to_dict()
            e['structured_profile'] = p.to_dict()
            e['requires_expert_review'] = True
            e['engineering_approved'] = e['inventory_confirmed'] = False
            e['conditions_status'] = 'unconfirmed'
        result = {'request': text, 'backend': self.backend, 'release': 'structured_v1',
                'history_scope': 'train', 'attributes': q.attrs.to_dict(),
                'structured_profile': q.to_dict(), 'retrieval': method,
                'candidate_count': len(displayed), 'baseline_candidate_count': len(ranked),
                'added_base_candidates': len(additions), 'retrieved_candidates': len(retrieved),
                'hypothesis_count': len(hypotheses), 'withheld_hypotheses': withheld,
                'candidates': displayed[:top_k], 'status': 'low_confidence' if displayed or withheld else 'not_found',
                'reason': 'manual_review_required' if displayed or withheld else q.attrs.reason or 'no_candidates',
                'score_kind': 'uncalibrated_classifier_score',
                'automatic_acceptance_enabled': self.automatic_acceptance_enabled, 'auto_accepted': False,
                'project_trained_models_loaded': 1, 'frozen_embedding_encoder_loaded': self.reference.encoder is not None,
                'model_fit_calls': 0,
                'model_feature_parser_changed': False,
                'new_structured_attributes_used_by_model': False}
        if self.acceptance_policy:
            decision = self.acceptance_policy.assess(q.attrs.to_dict(), displayed[0] if displayed else None, method)
            result['auto_acceptance'] = decision
            result['auto_accepted'] = decision['accepted']
            if decision['accepted']:
                result['status'] = 'ok'
                result['reason'] = decision['reason']
                result['candidates'][0]['auto_selected'] = True
        return result
