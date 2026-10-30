-- v37: F02-Q answer bindings and export receipts; applied by Core Store.
CREATE TABLE finance_answer_bindings (
 customer TEXT NOT NULL, principal TEXT NOT NULL, session TEXT NOT NULL,
 generation INTEGER NOT NULL, revision TEXT NOT NULL, digest TEXT NOT NULL,
 binding_json TEXT NOT NULL,
 PRIMARY KEY (customer, principal, session, generation, revision, digest, binding_json)
);
CREATE TABLE finance_export_receipts (
 customer TEXT NOT NULL, principal TEXT NOT NULL, session TEXT NOT NULL,
 generation INTEGER NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
 revision TEXT NOT NULL, export_id TEXT NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL,
 PRIMARY KEY (customer, principal, session, generation, request_key)
);
