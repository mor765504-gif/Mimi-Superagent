"""Materialize non-secret host allowlists for Hermes's raw gateway YAML loader.

Print YAML only; never read bot credentials, install files or start a gateway.
"""
import argparse
import os
from pathlib import Path
import sys

import yaml

OFFICE = Path(__file__).resolve().parent


def _ids_from_env(name, *, single=False):
    raw = os.environ.get(name, "")
    ids = [part.strip() for part in raw.split(",")]
    # The adapter supports '*' and scoped prefixes. Do not let those turn a
    # supposedly finite group/owner allowlist into an open intake policy.
    if (not ids or any(not item or any(c in item for c in "*${}:") for item in ids)
            or single and len(ids) != 1):
        raise ValueError(f"{name} must contain {'one id' if single else 'comma-separated ids'}; "
                         "empty ids, wildcards, prefixes and placeholders are forbidden")
    return list(dict.fromkeys(ids))


def render_config(profile="wecom-office"):
    if profile == "wecom-office":
        config = yaml.safe_load((OFFICE / "config.sample.yaml").read_text(encoding="utf-8"))
        config["platforms"]["wecom"]["group_allow_from"] = _ids_from_env("ASSISTHUB_WECOM_GROUP_CHAT_IDS")
    elif profile == "default":
        path = OFFICE.parent / "plugins/wecom_chat_guard/default.config.fragment.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["platforms"]["wecom"]["allow_from"] = _ids_from_env("ASSISTHUB_WECOM_OWNER_USERID", single=True)
    else:
        raise ValueError("unknown profile")
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("wecom-office", "default"), default="wecom-office")
    args = parser.parse_args()
    try:
        output = yaml.safe_dump(render_config(args.profile), allow_unicode=True, sort_keys=False)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    sys.stdout.write(output)


if __name__ == "__main__":
    main()
