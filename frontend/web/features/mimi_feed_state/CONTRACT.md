# U24 implementation exports

`feature.js` default mount-v1 module; actions `mark-read` (optional id/content_ids, otherwise current U06 snapshot), `rate` (id + value/dataset.v up/down/null), `feed-state-refresh`.

Consumes U06 `feed:items {items,sources}` and `feed:opened {content_id,item}`. Only successful detail opens produce the latter. Content IDs remain U06 provider/native IDs. Does not override U06 feed/share or shared renderers. Writes only FEED.unread/rate as Core projections. Emits `feed:state {content_ids,states,unread_count,known,scope:'explicit_content_ids'}` for U03/U06. Unknown count is null. No full-source count is inferred.

Server `register(app)` routes POST `/api/features/mimi_feed_state/{get,read,rating}`. New routes implemented here, not pre-existing endpoints. Accept get `{content_ids}`, read `{content_ids,expected_versions,request_key}`, rating `{content_id,rating,expected_version,request_key}`. Browser identity fields rejected by Core. Replies carry states, exact content_ids and scoped unread_count; writes also applied/reason/request_key/replayed; 409 includes conflict receipt.

Concrete binding: host injects `app.services['core_store']` (existing migrated Core Store) and `app.services['mimi_feed_source']` (U06 FeedService with detail(auth,content_id)), or injects `app.services['mimi_feed_state']=FeedStateService(store,source)`. Domain module exposes `call(operation,payload,identity)` for get_feed_states / mark_feed_read / set_feed_rating. Principal comes only from host auth. Source ACL checked on every operation outside SQL transaction. Owner state is shared across sessions/profiles of the same principal. No local database or HTTP proxy fallback.

I0: register pending SQL with an actually allocated schema version; bind service in host process, or expose an equivalent trusted Core host operation with identity mapped server-side. Shared service_host/tool/Store/schema registries are untouched. Reference test-host wiring in tests demonstrates this concrete binding.

Unchanged source authorization does not establish live U07 identity or real-source acceptance. Optional U08 consumer is not implemented as a third-party action; successful Core state/version is available in feed:state.
