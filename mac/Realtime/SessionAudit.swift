import Foundation
import CoreFoundation

/// In-memory diagnostics for the current/last task, written only on explicit
/// export. Never collect images, arguments, prompts, titles or credentials.
@MainActor final class RTSessionAudit {
    private(set) var starts = 0
    private var events = [[String:Any]]()
    private static let kinds: Set<String> = [
        "vision_ready", "request_started", "network", "decision", "turn_failed", "item_ready", "semantic_registered",
        "step_bound", "step_verified", "spatial_ready", "post", "receipt", "receipt_unknown", "feedback",
        "visual_feedback_unknown", "plan_invalidated", "stale", "cancellation", "task_completed", "stopped",
        "request_suppressed", "review_queued", "review_applied", "step_registered", "tracking_ready",
        "review_rejected",
        "target_unavailable", "detection_changed", "spatial_rejected", "proof_stale", "effect_confirmed",
        "effect_rejected", "drain_finished", "visual_feedback_observed", "observation_requested",
        "feedback_deferred", "authorized", "validated", "enqueued", "promoted", "early_grant", "reconciled",
        "waiting_for_frame", "unchanged_after_input", "grid_unresolved", "first_token", "intent"
    ]
    private static let identifiers: Set<String> = [
        "seq", "action_id", "request_id", "demand_id", "intent_id", "instance_id", "solve_id", "solve_seq",
        "validated_seq", "intent_version", "geometry_epoch", "target_epoch", "step", "frame_seq",
        "dependency", "predecessor", "predecessor_action", "observation_version", "evidence_version",
        "phase_version", "state_version", "ordinal"
    ]
    private static let booleans: Set<String> = [
        "unchanged_reuse", "provisional", "lookahead", "local", "ok", "independent", "sealed", "scope_verified", "pipelined",
        "early", "duplicate", "target_changed", "relevant", "visual_feedback_observed",
        "visual_feedback_unknown", "recurring", "network_expired", "initial_binding"
    ]
    private static let numbers: Set<String> = [
        "received", "at", "steps", "count", "down", "shown", "request", "encode_start", "encode_end", "base64_end",
        "preencode_hit", "upload_end", "first_token", "first_action_ready", "parsed", "stream_end",
        "http_status", "not_sent", "invalid_stream", "stream_parse_failure", "stream_trailer_failure",
        "stream_missing_completion", "tool_target_plan", "tool_follow_target", "tool_click", "tool_done",
        "tool_stop", "tool_other", "item_rejected", "requested_none",
        "output_mismatch", "reasoning_tokens", "input_tokens", "output_tokens", "cached_tokens",
        "requested_high", "requested_low", "completed_commands", "final_calls", "no_command",
        "recurring_steps", "missing_network", "missing_network_reports", "network_missing",
        "feedback_observed", "feedback_unknown", "superseded", "headers", "body_start", "completed_at",
        "build_end", "policy_at", "usage_at", "reasoning_start", "arguments_start", "text_start",
        "prompt_tokens", "completion_tokens", "total_tokens", "image_tokens", "image_width", "image_height",
        "request_bytes", "response_bytes", "image_bytes", "encoded_bytes", "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens", "connection_reused", "proxy", "protocol_h2", "protocol_h3", "dns_ms",
        "connect_ms", "tls_ms", "request_send_ms", "ttfb_ms", "transaction_ms", "stream_final_mismatch",
        "stream_reconciliation_failure", "stream_completion_failure", "stream_output_mismatch",
        "stream_item_rejected", "stream_unknown_event", "missing_reports", "server_created", "model_mismatch",
        "binding_pixels", "binding_components", "binding_area_rejected", "binding_fill_rejected",
        "binding_aspect_rejected", "binding_accepted"
    ]
    private static let tags: [String:Set<String>] = [
        "click_basis": ["single_action", "needs_judgment", "no_safe_binding"],
        "occluder": ["same_process", "external"],
        "occlusion_layer": ["normal", "other"],
        "occlusion_alpha": ["opaque", "translucent", "unknown"],
        "occlusion_area": ["full", "under_one_percent", "partial"],
        "editor_overlap": ["unknown", "inside", "outside"],
        "keyboard_failure": ["route", "missing_focus", "focus_guard", "focus_changed", "window_scope", "window_metadata", "window_owner", "window_geometry", "window_hidden", "window_missing", "window_occluded", "permission", "foreground", "packet", "capture", "deadline"],
        "input_failure": [
            "route", "missing_focus", "focus_guard", "focus_changed", "window_scope", "window_metadata",
            "window_owner", "window_geometry", "window_hidden", "window_missing", "window_occluded",
            "permission", "permission_screen", "permission_post", "foreground", "packet", "capture",
            "deadline", "closed", "source_display", "source_capture", "point_outside", "event_source",
            "workspace_route", "window_hit", "click_window", "bound_capture", "source_stale", "drag_scope",
            "entry_rejected"
        ],
        "role": [
            "owner", "successor", "review"
        ],
        "cause": [
            "initial", "intent", "geometry", "lookahead", "next_action", "missing", "ambiguous",
            "no_safe_point", "effect_review", "plan_review", "lost_binding", "no_active_plan",
            "unobservable", "validation_failed", "absent"
        ],
        "method": [
            "explicit", "slq", "templateCenter", "axCenter"
        ],
        "delivery": [
            "delivered", "not_sent", "partial", "unknown", "failed", "posted", "queued"
        ],
        "level": [
            "L1", "L2", "L3"
        ],
        "requested_effort": [
            "high", "low", "none"
        ],
        "plan_kind": [
            "target_plan", "follow_target"
        ],
        "trigger": [
            "once", "appearance", "replacement", "relocation"
        ],
        "binding": [
            "predicate", "named", "template", "visual_rule", "ax_title", "explicit"
        ],
        "state":["absent","ambiguous","unobservable","found"],
        "binding_reason": [
            "no_pixels", "no_components", "filtered_area", "filtered_fill", "filtered_aspect",
            "multiple", "fewer_than_pair", "geometry", "window_layer", "ok"
        ],
        "condition": [
            "absent", "present", "delivery"
        ],
        "source": [
            "model", "observed_absent", "observed_present"
        ],
        "op": [
            "click", "rightClick", "doubleClick", "pressKey", "typeText", "scroll", "move", "mouseMove",
            "drag", "verify", "done", "stop", "target_plan", "follow_target"
        ],
        "reason": [
            "deadline", "limit", "done", "stop", "takeover", "target_closed", "target_exited",
            "feedback_unknown", "cancelled", "cancel", "product_code", "invalid_limits", "invalid_decision",
            "invalid_point", "declined", "stale_action", "receipt_timeout", "model_failed",
            "invalid_stream", "provider_failed", "lease_expired", "transport_failed", "post_failed",
            "partial_input", "capture_failed", "monitor_lost", "target_lost", "capture_error", "geometry",
            "absent", "ambiguous", "unobservable", "no_safe_point", "validation_failed", "missing",
            "lost_binding", "stale", "stale_before_down", "invalidated", "rejected", "mismatch", "unknown",
            "manual", "closed", "replaced", "inactive", "start_failed", "asr_failed", "stopped",
            "shape", "rule", "binding", "evidence", "reconcile"
        ],
        "status": [
            "delivered", "not_sent", "partial", "unknown", "failed", "posted", "queued"
        ],
        "completion_source": [
            "none", "model", "observed_absent", "observed_present"
        ],
    ]

    func record(_ event:[String:Any]) {
        guard let kind = event["kind"] as? String, Self.kinds.contains(kind) else { return }
        var row: [String:Any] = ["kind":kind]
        for (key,value) in event {
            if let tag = value as? String {
                if key == "task_id", let task = UUID(uuidString:tag),
                   task.uuidString.lowercased() == tag.lowercased() {
                    row[key] = task.uuidString.lowercased()
                } else if Self.tags[key]?.contains(tag) == true {
                    row[key] = tag
                }
                continue
            }
            guard let n = value as? NSNumber, n.doubleValue.isFinite else { continue }
            if CFGetTypeID(n) == CFBooleanGetTypeID() {
                if Self.booleans.contains(key) { row[key] = n.boolValue }
            } else if Self.identifiers.contains(key) {
                // Network stats bridge request IDs through Double.
                if n.compare(NSNumber(value:0)) != .orderedAscending,
                   n.compare(NSNumber(value:n.intValue)) == .orderedSame, n.intValue >= 0 {
                    row[key] = n.intValue
                }
            } else if Self.numbers.contains(key) {
                row[key] = n
            }
        }
        if kind == "request_started" { starts += 1 }
        events.append(row)
    }

    func data() throws -> Data {
        try JSONSerialization.data(withJSONObject:["version":2,"starts":starts,"events":events],options:[.sortedKeys])
    }
}
