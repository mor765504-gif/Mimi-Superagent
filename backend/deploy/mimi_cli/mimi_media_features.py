"""Mimi-owned composition helpers for native media authority.

Construct before Core starts. No browser input supplies verifier routing or scope.
"""
from .ui26_asr_authority import NativeASRScopeVerifier


class MimiMediaVerifier(NativeASRScopeVerifier):
    """Route explicit ASR purposes without replacing the enterprise verifier.

    ``is_asr_material`` must consult the current Core-owned grant registration,
    not a field supplied by a browser or credential. Unknown or revoked material
    must raise rather than guess. The enterprise verifier remains the very same
    object, including its nonce cache; the integration owner must explicitly
    allow this wrapper at the enterprise identity check before mounting it.
    """
    def __init__(self, enterprise_verifier, *, identity_for, verifier_for,
                 clock, is_asr_material):
        from adapters.secretary_school.turn_auth import TurnVerifier
        if not isinstance(enterprise_verifier, TurnVerifier) or not callable(is_asr_material):
            raise ValueError('trusted_media_verifier_ports_required')
        if enterprise_verifier.clock is not clock:
            raise ValueError('shared_verifier_clock_required')
        super().__init__(identity_for=identity_for, verifier_for=verifier_for, clock=clock)
        self.enterprise_verifier = enterprise_verifier
        self.is_asr_material = is_asr_material

    def verify(self, credential, tool, args, *, consume=True):
        if tool == 'ui26_asr_source_issue':
            asr = True
        elif tool == 'native_extraction_prepare':
            binding = args.get('source_binding') if isinstance(args, dict) else None
            if not isinstance(binding, dict):
                raise ValueError('current_material_binding_required')
            asr = self.is_asr_material(binding)
            if type(asr) is not bool:
                raise ValueError('current_material_binding_required')
        elif tool == 'material_read':
            asr = isinstance(args, dict) and args.get('tool') == 'transcribe_audio'
        elif tool in ('processing_issue', 'processing_revoke'):
            binding = args.get('binding') if isinstance(args, dict) else None
            asr = isinstance(binding, dict) and binding.get('operation') == 'transcribe_audio'
        elif tool == 'material_revoke':
            if not isinstance(args, dict) or not isinstance(args.get('binding'), dict):
                raise ValueError('current_material_binding_required')
            asr = self.is_asr_material(args['binding'])
            if type(asr) is not bool:
                raise ValueError('current_material_binding_required')
        else:
            asr = False
        if asr:
            return super().verify(credential, tool, args, consume=consume)
        return self.enterprise_verifier.verify(credential, tool, args, consume=consume)
