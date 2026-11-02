"""Gateway-only Lark file ceiling; shared p34 document policy stays unchanged.

Ticket R4-MG supplies the im/v1/files 30 MB constraint. Use decimal bytes,
with 1 MB reserved for multipart overhead and provider boundary differences.
"""
LARK_UPLOAD_MAX_BYTES = 30_000_000
ORIGINAL_PART_MAX_BYTES = LARK_UPLOAD_MAX_BYTES - 1_000_000
