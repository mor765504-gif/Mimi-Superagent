"""P7 candidate persistence on the canonical writer, separate from quote pricing.

Workers do public research/extraction between prepare and finish. Neither call
runs a network/model operation. Cached unknown work is never permission to retry.
"""
import json
from .repository import transaction
from .contracts import require
from adapters.flight_compare.intelligence import PromotionRepository, TrustedRequest


class PromotionCandidateService:
    OPERATIONS = frozenset(('prepare', 'finish', 'read'))

    def __init__(self, store, owner, chat):
        self.store, self.owner, self.chat = store, owner, chat

    def call(self, operation, args):
        require(operation in self.OPERATIONS, 'unknown_promotion_operation')
        require(isinstance(args, dict), 'invalid_arguments')
        common = {'comparison_id','request_key','expected_revision','query'}
        require(set(args) <= common | ({'candidates','result'} if operation == 'finish' else set()), 'invalid_arguments')
        require(type(args.get('expected_revision')) is int, 'expected_revision_required')
        require(isinstance(args.get('comparison_id'), str), 'comparison_id_required')
        trusted = TrustedRequest(self.owner, args['comparison_id'], args.get('request_key'),
                                 args['expected_revision'], args.get('query', ''))
        with transaction(self.store) as conn:
            # The gateway registers this exact comparison/revision/query first.
            ingress = conn.execute('SELECT payload_json FROM travel_ingress WHERE id=? AND owner=? AND operation=?',
                                   (trusted.request_key,self.owner,'find_travel_promotions')).fetchone()
            public_args = {k:v for k,v in args.items() if k in common and k != 'request_key'}
            require(ingress is not None and json.loads(ingress[0]) == public_args, 'trusted_ingress_required')
            repo = PromotionRepository(conn)
            if operation == 'prepare':
                query, cached = repo.prepare(trusted)
                return {'prepared':query is not None, 'trip':query, 'result':cached}
            if operation == 'finish':
                candidates, result = args.get('candidates'), args.get('result')
                require(isinstance(candidates,list) and len(candidates)<=5, 'invalid_candidates')
                require(isinstance(result,dict) and result.get('status') in ('ok','partial','unknown','failed'), 'invalid_result')
                require(result.get('applied') is False and result.get('eligibility') == 'unknown', 'candidates_only')
                require(result.get('candidate_count') == len(candidates), 'candidate_count_mismatch')
                for field in ('usage_refs','evidence'):
                    require(isinstance(result.get(field), list) and all(isinstance(x,str) for x in result[field]), 'invalid_result_evidence')
                # P7's validator re-derives terms from source text. Require it on
                # wire submissions; an adapter dict is never a trusted Material.
                for candidate in candidates:
                    require(isinstance(candidate,dict) and isinstance(candidate.get('source_text'),str), 'promotion_evidence_required')
                return repo.finish(trusted, candidates, result)
            repo.comparison(trusted)  # owner check even for persisted reads
            from adapters.flight_compare.intelligence import canonical
            row = conn.execute('SELECT binding,result_json FROM p7_requests WHERE owner=? AND request_key=?',
                               (self.owner,trusted.request_key)).fetchone()
            require(row and row[0] == canonical([trusted.comparison_id,trusted.revision,trusted.query]), 'request_unavailable')
            return json.loads(row[1]) if row[1] else {'status':'unknown','gaps':['request_in_progress']}
