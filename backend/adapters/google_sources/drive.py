"""Drive -> source events. Read-only: file metadata only, no contents are downloaded.

One kind, ``file``: a file changed in the last few days, with who changed it and
whether it was shared with the user. A later change is a new version of the same key.
"""
from __future__ import annotations

from datetime import timedelta

from assisthub_core import contracts

API = "https://www.googleapis.com/drive/v3/files"
LOOKBACK = timedelta(days=3)
LIMIT = 50
FIELDS = ("files(id,name,mimeType,webViewLink,modifiedTime,sharedWithMeTime,"
          "lastModifyingUser(displayName,me),owners(displayName,me))")


def file_envelope(item, observed_at):
    modifier = item.get("lastModifyingUser") or {}
    owner = (item.get("owners") or [{}])[0]
    payload = {
        "name": item.get("name") or "",
        "mime_type": item.get("mimeType"),
        "link": item.get("webViewLink"),
        "modified_at": item.get("modifiedTime"),
        "modified_by": modifier.get("displayName"),
        "modified_by_me": bool(modifier.get("me")),
        "shared_with_me_at": item.get("sharedWithMeTime"),
        "owner": owner.get("displayName"),
        "owned_by_me": bool(owner.get("me")),
    }
    return contracts.make_envelope("drive", item["id"], "file", payload, observed_at,
                                   occurred_at=payload["modified_at"])


def read(api, now, observed_at):
    since = (now - LOOKBACK).strftime("%Y-%m-%dT%H:%M:%S")
    listed = api.fetch(API, {"q": "modifiedTime > '%s' and trashed = false" % since,
                             "orderBy": "modifiedTime desc", "pageSize": LIMIT, "fields": FIELDS})
    return [file_envelope(item, observed_at) for item in listed.get("files") or []]
