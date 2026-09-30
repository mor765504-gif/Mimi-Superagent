"""Azure OpenAI v1 dialect over the shared Chat Completions attempt lifecycle.

No files, API versions, provider routing preferences or credential fallback.
The model value is the deployment name. Redirects remain disabled by the shared
transport; retry and timeout semantics remain owned by the runner.
"""
from dataclasses import dataclass, field
import os
import re
from urllib.parse import urlsplit

from .openrouter_client import OpenRouterClient


@dataclass(frozen=True)
class AzureClientConfig:
    model: str
    api_key: str = field(repr=False)
    base_url: str
    reasoning_effort: str = 'low'

    def __post_init__(self):
        if not isinstance(self.model, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', self.model):
            raise ValueError('one explicit Azure deployment required')
        # Check raw syntax first: urlsplit strips controls and loses empty ?/#.
        if (not isinstance(self.base_url, str) or not self.base_url
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in self.base_url)
                or any(c in self.base_url for c in ('?', '#', '\\'))):
            raise ValueError('invalid Azure base_url')
        url = urlsplit(self.base_url)
        if (url.scheme != 'https' or not url.hostname or url.username is not None
                or url.password is not None or url.path not in ('/openai/v1', '/openai/v1/')
                or url.port == 0 or url.netloc.endswith(':')):
            raise ValueError('Azure base_url must be a credential-free HTTPS /openai/v1 URL')
        if (not isinstance(self.api_key, str) or not self.api_key
                or any(not 33 <= ord(c) <= 126 for c in self.api_key)):
            raise ValueError('AZURE_OPENAI_API_KEY required')
        if self.reasoning_effort not in ('low', 'medium', 'high'):
            raise ValueError('invalid reasoning effort')

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(model=env.get('LUNA_MODEL', ''), api_key=env.get('AZURE_OPENAI_API_KEY', ''),
                   base_url=env.get('AZURE_OPENAI_ENDPOINT', ''),
                   reasoning_effort=env.get('LUNA_REASONING_EFFORT', 'low'))


class AzureClient(OpenRouterClient):
    gateway = 'azure'

    def _base_body(self, messages, budget):
        return {'model': self.config.model, 'messages': messages,
                'max_completion_tokens': budget.output_tokens,
                'reasoning_effort': self.config.reasoning_effort}

    def _headers(self):
        return {'api-key': self.config.api_key, 'Content-Type': 'application/json'}
