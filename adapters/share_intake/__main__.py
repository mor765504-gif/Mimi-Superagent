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
    """Build Share Intake senders through the shared notification factory."""
    env = os.environ
    from adapters.notify.factory import backend_name, get_notifier, is_wecom

    # Validate even when neither Lark channel has credentials configured.
    backend = backend_name(env)

    def notifier_for(app_id, app_secret, chat_id):
        channel_env = dict(env)
        channel_env.update({
            "FEISHU_APP_ID": app_id,
            "FEISHU_APP_SECRET": app_secret,
            "SHARE_INTAKE_LARK_CHAT_ID": chat_id or "",
        })
        notifier = get_notifier(source="share_intake", environ=channel_env)
        if is_wecom(notifier):
            return notifier, "owner"
        # ShareIntake's established Lark transport contract takes a raw client
        # plus a per-channel target; preserve that while factory owns routing.
        return notifier.client, chat_id

    if backend == "wecom":
        sender, target = notifier_for(None, None, None)
        # Both WeCom intake routes are private messages to the same owner bot.
        return {"secretary": (sender, target), "link": (sender, target)}

    out = {}
    if env.get("FEISHU_APP_ID") and env.get("FEISHU_APP_SECRET"):
        target = env.get("SHARE_INTAKE_LARK_CHAT_ID") or env.get("ASSISTHUB_LARK_STATUS_CHAT_ID")
        out["secretary"] = notifier_for(env["FEISHU_APP_ID"], env["FEISHU_APP_SECRET"], target)
    if env.get("SHARE_INTAKE_LINK_APP_ID") and env.get("SHARE_INTAKE_LINK_APP_SECRET"):
        out["link"] = notifier_for(env["SHARE_INTAKE_LINK_APP_ID"],
                                   env["SHARE_INTAKE_LINK_APP_SECRET"],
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


if __name__ == "__main__":
    sys.exit(main())
