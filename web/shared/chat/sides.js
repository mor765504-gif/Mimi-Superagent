// U02-owned side labels bind to Core's durable native session mapping.
// All CRUD/fork effects go through the real mount-v1 server adapter.
const base = '/api/features/groups';
export class SideChats {
  constructor(http, key = () => globalThis.crypto.randomUUID()) {
    this.http = http; this.key = key;
  }
  list() { return this.http(`${base}/items`); }
  create(name, {request_key = this.key()} = {}) {
    return this.http(`${base}/sides`, {method:'POST', body:{name, request_key}});
  }
  fork(parent_session_id, name, {request_key = this.key()} = {}) {
    return this.http(`${base}/sides`, {method:'POST', body:{name, parent_session_id,
      fork_basis:'all_messages_at_fork', request_key}});
  }
  rename(item, name, {request_key = this.key()} = {}) {
    return this.http(`${base}/items/${encodeURIComponent(item.resource_id)}`, {
      method:'PATCH', body:{name, expected_version:item.version, request_key}});
  }
  delete(item, {request_key = this.key()} = {}) {
    return this.http(`${base}/items/${encodeURIComponent(item.resource_id)}`, {
      method:'DELETE', body:{expected_version:item.version, request_key}});
  }
  messages(item) { return this.http(`${base}/items/${encodeURIComponent(item.resource_id)}/messages`); }
}
