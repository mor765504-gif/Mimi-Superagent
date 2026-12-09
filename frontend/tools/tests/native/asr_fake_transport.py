"""Local regression ONLY: synthetic account/key/audio and mock HTTP transport."""
import json
from pathlib import Path


def fixture_factory(helper, state, outcome):
    import httpx
    from adapters.multimodal import production as p
    from adapters.multimodal.providers.bailian import BailianBinding
    from adapters.multimodal.tests.bailian_fakes import binding_values
    root = Path(state).parent/(Path(state).name+'-FAKE-account')
    root.mkdir(mode=0o700)
    budget = p.MonthlyBudget(root)
    # Synthetic pre-existing row tests that mirror never copies account history.
    budget.reserve(task_ref='FAKE-prior-task', attempt_id='FAKE-prior-attempt',
                   budget_ref=p.BUDGET_REF, model_id='qwen3-vl-flash')
    account = helper.account_usage.ExistingAccount(root)
    if outcome == 'denied': account.block_quota()
    binding = BailianBinding(**binding_values(budget_ref=p.BUDGET_REF, data_policy=('audio',),
        region='cn-beijing',openai_base_url='https://dashscope.aliyuncs.com/compatible-mode/v1',
        dashscope_base_url='https://dashscope.aliyuncs.com'))
    counts = dict(key_calls=0, transport_calls=0, boundary='FAKE_TRANSPORT_KEY_ACCOUNT')
    def key(ref):
        counts['key_calls'] += 1
        return dict(key='FAKE-ASR-TEST-KEY', provider=binding.provider, region=binding.region,
                    workspace_id=binding.workspace_id)
    def exchange(request):
        counts['transport_calls'] += 1
        body = json.loads(request.content)
        assert body['model'] == 'qwen3-asr-flash'
        assert str(request.url) == 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        if outcome == 'unknown': raise TimeoutError('FAKE timeout')
        return httpx.Response(200, json=dict(choices=[dict(message=dict(content='UI twenty six acceptance test'))],
                                           usage=dict(audio_seconds=2.254)), request=request)
    def build(mm):
        return helper.live_candidate.make_client(binding, httpx.MockTransport(exchange), key,
                                                 helper.account_usage.AccountUsageMirror(account, mm))
    build.account_root = root
    build.fixture_counts = counts
    return build
