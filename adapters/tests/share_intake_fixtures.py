"""Synthetic ChatGPT share pages for tests. Nothing here was copied from a real share:
the conversations are invented and the page is produced by encoding them the way the
share page embeds its data (a flattened React Flight list passed to enqueue())."""
import json


def flight_encode(top):
    """{key: value} -> the flattened list: a placeholder, then top-level key/value pairs whose
    values are references; integers are references and object keys "_N" name the string
    at index N. Every scalar is stored in the list and referenced, as the page does."""
    flat = [None]
    slots = []
    for key in top:
        flat += [key, None]
        slots.append(len(flat) - 1)
    strings = {}

    def ref_string(s):
        if s not in strings:
            flat.append(s)
            strings[s] = len(flat) - 1
        return strings[s]

    def enc(value):
        flat.append(None)
        at = len(flat) - 1
        if isinstance(value, dict):
            flat[at] = {"_%d" % ref_string(k): enc(v) for k, v in value.items()}
        elif isinstance(value, list):
            flat[at] = [enc(v) for v in value]
        else:
            flat[at] = value
        return at

    for slot, value in zip(slots, top.values()):
        flat[slot] = enc(value)
    return flat


def message(mid, role, text=None, content=None, recipient="all", **meta):
    return {"id": mid, "author": {"role": role}, "recipient": recipient, "metadata": meta,
            "content": content or {"content_type": "text", "parts": [text]}, "create_time": 1758600000.5}


def conversation(messages, title="测试对话 Test chat"):
    mapping = {m["id"]: {"id": m["id"], "message": m} for m in messages}
    return {"title": title, "mapping": mapping, "linear_conversation": [{"id": m["id"]} for m in messages],
            "model": {"slug": "gpt-test"}, "update_time": 1758600000}


def share_html(data, server_response=None):
    response = server_response or {"data": data}
    flat = flight_encode({"loaderData": {"root": {"x": 1},
                                         "routes/share.$shareId.($action)": {"serverResponse": response,
                                                                            "sharedConversationId": "abc"}}})
    payload = json.dumps(json.dumps(flat, ensure_ascii=False), ensure_ascii=False)
    return ("<!doctype html><html><head><title>ChatGPT</title></head><body><div id=root></div>"
            "<script>window.__reactRouterContext={};</script>"
            "<script>window.__reactRouterContext.streamController.enqueue(%s);</script></body></html>" % payload)


def legacy_html(data):
    """The older chat.openai.com page: __NEXT_DATA__ JSON whose linear_conversation nodes
    carry their messages inline."""
    data = dict(data, linear_conversation=[data["mapping"][e["id"]] for e in data["linear_conversation"]])
    body = json.dumps({"props": {"pageProps": {"serverResponse": {"data": data}}}}, ensure_ascii=False)
    return '<html><body><script id="__NEXT_DATA__" type="application/json">%s</script></body></html>' % body


SECRET_MARKERS = ("SECRET-REASONING", "SECRET-TOOL-OUTPUT", "SECRET-MODEL-CONTEXT", "SECRET-SYSTEM",
                  "SECRET-TOOL-CALL", "SECRET-RECAP", "SECRET-HIDDEN")

MIXED = conversation([
    message("s0", "system", "SECRET-SYSTEM prompt"),
    message("m0", "assistant", content={"content_type": "model_editable_context",
                                        "model_set_context": "SECRET-MODEL-CONTEXT user memory"}),
    message("u1", "user", "我的 CUHK 网申已经提交了。Can you help me plan next steps?"),
    message("a1", "assistant", content={"content_type": "thoughts",
                                        "thoughts": [{"summary": "plan", "content": "SECRET-REASONING"}]}),
    message("a2", "assistant", content={"content_type": "code", "language": "json",
                                        "text": '{"search_query": [{"q": "SECRET-TOOL-CALL"}]}'}, recipient="web"),
    message("t1", "tool", content={"content_type": "tool_response", "output": "SECRET-TOOL-OUTPUT"}),
    message("t2", "tool", "SECRET-TOOL-OUTPUT as plain text"),
    message("a3", "assistant", content={"content_type": "reasoning_recap", "content": "SECRET-RECAP"}),
    message("h1", "user", "SECRET-HIDDEN", is_visually_hidden_from_conversation=True),
    message("a4", "assistant", "好的。下面是材料清单：\n\n| 材料 | 截止 |\n|---|---|\n| 成绩单 | 10月2日 |\n\n"
                               "```python\nprint('hello')\n```\n\nEnglish line with **bold**."),
    message("u2", "user", content={"content_type": "multimodal_text", "parts": [
        {"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-x"}, "这是截图"]}),
    message("a5", "assistant", content={"content_type": "code", "language": "python", "text": "x = 1\n"}),
])
