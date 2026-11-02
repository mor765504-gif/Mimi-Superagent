"""OCR only through the host-selected OCR model; PDF rasterization unavailable."""
from adapters.capability_contracts import CapabilityResult, MaterialRef
from .vision import _inspect, _OPTIONS_SCHEMA

OCR_TOOL_SCHEMA = {
    'name': 'ocr_image',
    'description': 'Extract text and table cells from an authorized image with source evidence. '
                   'Requires an OCR model configured by the host. Unclear fields are flagged; '
                   'PDF rasterization and local OCR engines are unavailable.',
    'parameters': {'type': 'object', 'additionalProperties': False,
                   'required': ['material_ref', 'options'], 'properties': {
                       'material_ref': {'type': 'object'}, 'options': _OPTIONS_SCHEMA}}}


def ocr_image(material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult:
    return _inspect(material_ref, 'Extract the original text and table grid.', options,
                    host_ctx=host_ctx, client=client, mode='ocr')
