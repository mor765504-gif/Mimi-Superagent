-- Pending Core migration fragment. I0 assigns version/registration.
CREATE TABLE ui26_org_proposals (
    proposal_id TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    decision_ref TEXT
);
CREATE TABLE ui26_org_decisions (
    decision_ref TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL REFERENCES ui26_org_proposals(proposal_id),
    revision INTEGER NOT NULL,
    principal TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_body TEXT NOT NULL,
    state TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE(principal, request_key),
    UNIQUE(proposal_id, revision)
);
