"""P2 carries host-provided source identifiers; source verification belongs to P3.

Never promote model-authored links/confidence to verified evidence.
"""

def source_refs(request):
    return tuple(dict.fromkeys(request.source_refs))
