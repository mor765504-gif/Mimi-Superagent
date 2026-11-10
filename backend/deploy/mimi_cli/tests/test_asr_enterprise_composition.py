import unittest
from types import SimpleNamespace
from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
from deploy.mimi_cli.mimi_enterprise_source import MimiTurnVerifier
from deploy.mimi_cli.mimi_media_features import MimiMediaVerifier


class EnterpriseCompositionTests(unittest.TestCase):
    def test_requires_exact_explicit_router_and_original_verifier(self):
        clock = lambda: 100
        original = MimiTurnVerifier(b'e' * 32, owner='p', profile='f')
        original.clock = clock
        def router(verifier):
            return MimiMediaVerifier(verifier, identity_for=lambda _: None,
                verifier_for=lambda *_: None, clock=clock, is_asr_material=lambda _: False)
        expected = router(original)
        other = router(original)
        def core(verifier):
            return SimpleNamespace(services=SimpleNamespace(material_authority=SimpleNamespace(verifier=verifier)),
                                   install_native_enterprise_bindings=lambda: object())
        def enterprise():
            item = MimiEnterprise.__new__(MimiEnterprise)
            item.core = item.bindings = None
            item.material_turn_verifier = original
            return item
        self.assertIs(enterprise().bind_core(core(expected), media_verifier=expected).core.services.material_authority.verifier, expected)
        self.assertIs(enterprise().bind_core(core(original)).core.services.material_authority.verifier, original)
        for actual, supplied in ((other, expected), (expected, other), (expected, None), (original, expected)):
            with self.assertRaises(ValueError): enterprise().bind_core(core(actual), media_verifier=supplied)
        wrong = MimiTurnVerifier(b'x' * 32, owner='p', profile='f'); wrong.clock = clock
        incorrect = router(wrong)
        with self.assertRaises(ValueError): enterprise().bind_core(core(incorrect), media_verifier=incorrect)

if __name__ == '__main__': unittest.main()
