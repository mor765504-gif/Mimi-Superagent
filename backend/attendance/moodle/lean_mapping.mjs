// JS port of assisthub-lean-integration adapters/mapping/moodle.py
// (map_moodle_assignment), plus the flag-guarded spool hook used by
// collector.mjs. Expected outputs in lean_mapping.test.mjs were produced by
// the Python mapping; change both together.
//
// This module deliberately does NOT import lean_spool.mjs: the spool writer is
// loaded (dynamic import) only when ASSISTHUB_SPOOL_DIR is set.

// Returns the makeEnvelope() argument object (lean_spool.mjs) for one
// assignment item as built by collector.mjs scrape(). Extra keys are ignored.
export function moodleAssignmentEnvelopeArgs(item, observedAt, occurredAt = null) {
  const payload = {
    course_external_id: item.courseExternalId ?? null,
    title: item.title ?? null,
    url: item.url ?? null,
    due_text: item.dueText ?? null,
    submission_status: item.submissionStatus ?? null,
  };
  return {
    source: "moodle",
    sourceEventId: String(item.externalId),
    kind: "assignment",
    payload,
    observedAt,
    // null when unparsed; never substitute observedAt
    occurredAt: occurredAt ?? item.dueAt ?? null,
  };
}

// spoolDir falsy -> disabled; importSpool is never called.
// spoolDir set   -> importSpool() is called once, immediately, with a .catch
// attached so a load failure cannot crash the process; it is logged at append.
// append() never throws and returns the number of envelopes written.
export function createAssignmentSpooler({ spoolDir, importSpool, log = console.error }) {
  if (!spoolDir) {
    return { enabled: false, async append() { return 0; } };
  }
  let spoolModule;
  try {
    spoolModule = Promise.resolve(importSpool());
  } catch (error) {
    spoolModule = Promise.reject(error);
  }
  spoolModule.catch(() => {});
  return {
    enabled: true,
    async append(items, observedAt = new Date().toISOString()) {
      let mod;
      try {
        mod = await spoolModule;
      } catch (error) {
        log("moodle_spool_load_failed", error?.message ?? String(error));
        return 0;
      }
      let written = 0;
      for (const item of items) {
        try {
          await mod.appendEnvelope(spoolDir, "moodle", mod.makeEnvelope(moodleAssignmentEnvelopeArgs(item, observedAt)));
          written += 1;
        } catch (error) {
          log("moodle_spool_append_failed", item?.externalId, error?.message ?? String(error));
        }
      }
      return written;
    },
  };
}

// G4 object/catalog ingestion; assignment's cmid-based mapping above is fixed.
// This uses G0 ObjectRef/EvidenceRef JSON; Python's existing capability/v1
// mapping owns the cross-line MaterialRef projection.
export function moodleChangeEnvelopeArgs(change, observedAt) {
  const ref = change.object_ref;
  const kind = change.surface === "catalog" ? "moodle_catalog" : "moodle_object";
  const snapshotHash = typeof change.sha256 === "string" && /^[a-f0-9]{64}$/.test(change.sha256) ? `sha256:${change.sha256}` : change.sha256;
  if (!ref || !Number.isFinite(Date.parse(observedAt)) || typeof snapshotHash !== "string" || snapshotHash.length !== 71 || !/^sha256:[a-f0-9]{64}$/.test(snapshotHash)) throw new TypeError("Identified Moodle change required");
  const namespace = { course_module: "cmid", assignment: "module_instance_id" }[ref.kind] || ref.kind;
  const quote = value => encodeURIComponent(String(value)).replace(/[!'()*]/g, char => `%${char.charCodeAt(0).toString(16).toUpperCase()}`);
  const identity = "gateway/" + [kind, ref.site_ref, ref.account_ref, ref.course_id, namespace, ref.object_id].map(quote).join("/");
  const content = kind === "moodle_catalog"
    ? { catalog_ref: ref, catalog: change.content ?? null }
    : { object_ref: ref, ...(change.content && typeof change.content === "object" && !Array.isArray(change.content) ? change.content : { content: change.content ?? null }) };
  return {
    source: "moodle", sourceEventId: identity, kind,
    payload: { content, scope_key: change.scope_key ?? null, previous_sha256: change.previous_sha256 ?? null,
      observed_at: observedAt, attempt_id: change.attempt_id ?? `${String(Date.parse(observedAt)).padStart(20, "0")}:${change.sha256}`,
      snapshot_hash: snapshotHash, parser_version: "g5/v1", coverage_gaps: change.coverage_gaps ?? [], evidence: change.evidence ?? [] },
    observedAt, occurredAt: null,
  };
}
