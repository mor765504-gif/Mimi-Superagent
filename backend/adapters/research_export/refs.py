"""Resolve explicit references using authenticated, local host bindings only."""
from collections.abc import Mapping
from pathlib import Path

from adapters.capability_contracts import MaterialRef


class BundleRefError(ValueError):
    """Invalid selection, host binding, or controlled filesystem path."""


def _absolute_path(value):
    try:
        path = Path(value)
    except (TypeError, ValueError) as exc:
        raise BundleRefError('host path must be an absolute filesystem path') from exc
    if not path.is_absolute() or '..' in path.parts:
        raise BundleRefError('host path must be absolute and contain no parent traversal')
    # Check the lexical path, not only resolve(): symlinks inside a root are unsafe too.
    for part in (*reversed(path.parents), path):
        if part.is_symlink():
            raise BundleRefError('symlink paths are not allowed')
    return path


def _host_context(host_ctx):
    if not isinstance(host_ctx, Mapping):
        raise BundleRefError('authenticated host_ctx mapping required')
    for key in ('owner_ref', 'task_ref'):
        value = host_ctx.get(key)
        if not isinstance(value, str) or not value.strip():
            raise BundleRefError('host binding required: ' + key)
    if not callable(host_ctx.get('resolve_material')):
        raise BundleRefError('local host resolve_material callback required')
    roots = host_ctx.get('allowed_blob_roots')
    if not isinstance(roots, (tuple, list)) or not roots:
        raise BundleRefError('host allowed_blob_roots required')
    roots = tuple(_absolute_path(root) for root in roots)
    if any(not root.is_dir() or root == Path(root.anchor) for root in roots):
        raise BundleRefError('blob roots must be existing, bounded directories')
    return roots


def resolve_bundle_refs(material_refs, *, host_ctx) -> tuple:
    """Return validated host binding mappings containing MaterialRef and blob_path.

    Host callback resolve_material(ref) -> {owner_ref, task_ref, material_ref,
    blob_path}. Input refs are opaque strings or exact MaterialRef contracts.
    No directory scan, ambient environment, or model-supplied ownership fallback.
    """
    roots = _host_context(host_ctx)
    if not isinstance(material_refs, (list, tuple)) or not material_refs:
        raise BundleRefError('explicit nonempty material_refs array required')
    result = []
    for ref in material_refs:
        if not isinstance(ref, (str, MaterialRef)) or (isinstance(ref, str) and not ref.strip()):
            raise BundleRefError('refs must be opaque strings or MaterialRef contracts')
        try:
            record = host_ctx['resolve_material'](ref)
        except (LookupError, PermissionError) as exc:
            raise BundleRefError('material unavailable in authenticated scope') from exc
        if not isinstance(record, Mapping):
            raise BundleRefError('host resolver must return a binding mapping')
        if any(record.get(key) != host_ctx[key] for key in ('owner_ref', 'task_ref')):
            raise BundleRefError('material owner/task does not match authenticated scope')
        material = record.get('material_ref')
        if not isinstance(material, MaterialRef):
            raise BundleRefError('host resolver must supply capability/v1 MaterialRef')
        material.validate()
        if isinstance(ref, MaterialRef) and ref != material:
            raise BundleRefError('supplied material differs from host-authorized revision')
        path = _absolute_path(record.get('blob_path'))
        if not any(path.is_relative_to(root) for root in roots) or not path.is_file():
            raise BundleRefError('blob is not a regular file under allowed roots')
        result.append({'owner_ref': host_ctx['owner_ref'], 'task_ref': host_ctx['task_ref'],
                       'material_ref': material, 'blob_path': path})
    return tuple(result)
