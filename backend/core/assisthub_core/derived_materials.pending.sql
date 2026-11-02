-- Pending I-D migration: run through Core's existing single writer.
CREATE TABLE derived_materials (
    task TEXT NOT NULL,
    attempt TEXT NOT NULL,
    relation TEXT NOT NULL,
    PRIMARY KEY (task, attempt)
);
