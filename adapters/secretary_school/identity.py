"""School identity at the adapter boundary; never a Core authority binding.

Native IDs retain their type and namespace. A null term/cohort is explicitly
unknown, not an invitation to copy an adjacent course's identity.
"""
from dataclasses import asdict, dataclass
from urllib.parse import quote
from assisthub_core.contracts import canonical_json


def _text(value, name, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + '_required')


def _native_id(value, name):
    if type(value) is int and value > 0:
        return
    _text(value, name)


@dataclass(frozen=True)
class SchoolObjectRef:
    site_ref: str
    account_ref: str
    term_ref: str | None
    course_ref: str | int
    kind: str
    object_id: str | int
    cohort_ref: str | None = None

    def __post_init__(self):
        for name in ('site_ref', 'account_ref', 'kind'):
            _text(getattr(self, name), name)
        for name in ('term_ref', 'cohort_ref'):
            _text(getattr(self, name), name, nullable=True)
        for name in ('course_ref', 'object_id'):
            _native_id(getattr(self, name), name)

    def to_dict(self):
        return asdict(self)

    @property
    def identity_key(self):
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError('school_ref_fields_mismatch')
        return cls(**value)

    @classmethod
    def from_moodle_ref(cls, value, *, term_ref=None, cohort_ref=None):
        from adapters.moodle_gateway.contract import validate_object_ref
        ref = validate_object_ref(value)
        return cls(ref['site_ref'], ref['account_ref'], term_ref, ref['course_id'],
                   ref['kind'], ref['object_id'], cohort_ref)

    def to_moodle_ref(self):
        return dict(site_ref=self.site_ref, account_ref=self.account_ref,
                    course_id=self.course_ref, kind=self.kind, object_id=self.object_id)


def school_source_event_id(ref):
    """Explicit NEW producer namespace; never rewrites historical Moodle IDs.

    Canonical JSON preserves nulls and native ID types; URL quoting keeps the
    seven-dimensional identity lossless without separator/sentinel collisions.
    """
    if not isinstance(ref,SchoolObjectRef): raise ValueError('school_ref_required')
    return 'school/v1/'+quote(ref.identity_key,safe='')
