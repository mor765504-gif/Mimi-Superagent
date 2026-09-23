"""python -m adapters.share_intake serve   -- the daemon (download endpoint, socket, GC)
python -m adapters.share_intake convert <url>   -- print the Markdown for a link (no storage, no model)
python -m adapters.share_intake gc      -- one GC pass
"""
import os
import sys

from assisthub_core.core_protocol import CoreClient

from . import extractor, service


def _channels():
    """secretary: 秘秘's app and private chat (lark.env); link: the 「转链接」 app, when configured."""
    from adapters.lark_status.lark import LarkClient
    env, domain = os.environ, os.environ.get("FEISHU_DOMAIN") or "lark"
    out = {}
    if env.get("FEISHU_APP_ID") and env.get("FEISHU_APP_SECRET"):
        out["secretary"] = (LarkClient(env["FEISHU_APP_ID"], env["FEISHU_APP_SECRET"], domain),
                            env.get("SHARE_INTAKE_LARK_CHAT_ID") or env.get("ASSISTHUB_LARK_STATUS_CHAT_ID"))
    if env.get("SHARE_INTAKE_LINK_APP_ID") and env.get("SHARE_INTAKE_LINK_APP_SECRET"):
        out["link"] = (LarkClient(env["SHARE_INTAKE_LINK_APP_ID"], env["SHARE_INTAKE_LINK_APP_SECRET"], domain),
                       env.get("SHARE_INTAKE_LINK_CHAT_ID"))
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else ""
    if command == "convert" and len(argv) == 2:
        try:
            html = extractor.fetch_share(argv[1], os.environ.get("SHARE_INTAKE_HTTPS_PROXY") or None)
            sys.stdout.write(extractor.to_markdown(extractor.parse_share_html(html)))
        except extractor.ShareError as exc:
            print("failed: %s" % exc, file=sys.stderr)
            return 1
        return 0
    if command in ("serve", "gc"):
        svc = service.build(os.environ, CoreClient(os.environ["ASSISTHUB_CORE_SOCKET"]), channels=_channels())
        if command == "gc":
            print(svc.gc())
            return 0
        from .download_server import serve
        serve(svc, os.environ["SHARE_INTAKE_SOCKET"], int(os.environ.get("SHARE_INTAKE_HTTP_PORT") or 8791))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


sys.exit(main())
