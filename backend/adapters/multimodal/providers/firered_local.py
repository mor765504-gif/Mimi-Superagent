"""FireRed ASR through an explicitly injected local job driver."""
from .qwen_local import LocalASRAdapter


class FireRedLocalAdapter(LocalASRAdapter):
    provider = 'firered_local'
