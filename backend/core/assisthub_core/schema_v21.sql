-- Pending fragment. I0 assigns migration order in the existing Core registry.
CREATE TABLE ui26_source_bindings (
    principal TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL,
    target TEXT, enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    version INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(principal, profile, source)
);
CREATE TABLE ui26_source_requests (
    principal TEXT NOT NULL, profile TEXT NOT NULL, request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL, state TEXT NOT NULL,
    receipt TEXT, PRIMARY KEY(principal, profile, request_key)
);
CREATE TABLE ui26_source_observations (
    principal TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL,
    observation TEXT NOT NULL, PRIMARY KEY(principal, profile, source)
);
