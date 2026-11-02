-- Native binding captured by the authenticated host; legacy notifications remain unbound.
CREATE TABLE ui26_notification_native_bindings (
    outbox_id TEXT NOT NULL PRIMARY KEY REFERENCES ui26_notifications(outbox_id),
    selector TEXT NOT NULL,
    customer TEXT NOT NULL,
    principal TEXT NOT NULL,
    session TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK(typeof(generation) = 'integer' AND generation > 0)
);
