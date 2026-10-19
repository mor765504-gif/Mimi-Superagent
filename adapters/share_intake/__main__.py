"""python -m adapters.share_intake serve   -- the daemon (download endpoint, socket, GC)
python -m adapters.share_intake convert <url>   -- print the Markdown for a link (no storage, no model)
python -m adapters.share_intake gc      -- one GC pass
"""
import os
import sys

from assisthub_core.core_protocol import CoreClient

from . import extractor, service


def _configure_release(svc, env):
    # Missing implementation/configuration must never select legacy downloads.
    from .release_authority import (ShareAuthorityState, ShareReleaseAuthority,
                                    ShareReceiptJournal, make_download_context)
    state = ShareAuthorityState(svc.store.root.parent / 'authority',
                                principal=env['SHARE_INTAKE_PRINCIPAL'])
    authority = ShareReleaseAuthority(state, store=svc.store,
                                      channels={key: value[1] for key, value in svc.channels.items()})
    journal = ShareReceiptJournal(svc.store.root.parent / 'receipts')
    svc.authority = authority
    svc.revocation_query = state.revocation
    if svc.link_host is not None:
        svc.link_host.release_authority = authority
        svc.link_host.receipt_journal = journal
    context = make_download_context(svc.store, authority)
    if not callable(context):
        raise ValueError('download_context_required')
    return context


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
        try:
            download_context = _configure_release(svc, os.environ)
        except (ImportError, KeyError, ValueError, OSError) as exc:
            print('release_authority_unavailable: %s' % type(exc).__name__, file=sys.stderr)
            return 1
        if command == "gc":
            print(svc.gc())
            return 0
        from .download_server import serve
        serve(svc, os.environ["SHARE_INTAKE_SOCKET"], int(os.environ.get("SHARE_INTAKE_HTTP_PORT") or 8791),
              download_context=download_context)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
