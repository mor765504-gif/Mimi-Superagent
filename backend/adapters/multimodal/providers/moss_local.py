"""MOSS ASR through an explicitly injected local job driver."""
from .qwen_local import LocalASRAdapter


class MossLocalAdapter(LocalASRAdapter):
    provider = 'moss_local'
