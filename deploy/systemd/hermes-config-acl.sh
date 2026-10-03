#!/bin/bash
set -euo pipefail

# The optional path is for synthetic tests only; the production unit passes none.
[ "$#" -le 1 ] || { printf '%s\n' 'Expected at most one test path' >&2; exit 64; }
target=${1-/home/hermes/.hermes/config.yaml}
[ ! -L "$target" ] || { printf '%s\n' 'Refusing symlink' >&2; exit 65; }
[ -f "$target" ] || { printf '%s\n' 'Expected a regular config file' >&2; exit 65; }
[ "$(stat -c '%U' -- "$target")" = hermes ] || {
    printf '%s\n' 'Expected config owner hermes' >&2
    exit 65
}
acl=$(getfacl -cp -- "$target")

# setfacl recalculates the group-class mask by default. Refuse a repair that
# would change the existing group mode bits, including masked unrelated grants.
permission_bits() {
    case "$1" in
        ---) bits=0 ;; --x) bits=1 ;; -w-) bits=2 ;; -wx) bits=3 ;;
        r--) bits=4 ;; r-x) bits=5 ;; rw-) bits=6 ;; rwx) bits=7 ;;
        *) printf '%s\n' 'Invalid ACL permissions' >&2; exit 65 ;;
    esac
}
new_mask=4
old_mask=
group_bits=
has_grant=no
while IFS=: read -r kind name permissions; do
    # getfacl can append an effective-permission comment. Never print the ACL.
    permissions=${permissions%%[[:space:]]*}
    case "$kind:$name" in
        user:assisthub-core)
            [ "$permissions" != r-- ] || has_grant=yes
            ;;
        user:*)
            if [ -n "$name" ]; then
                permission_bits "$permissions"
                new_mask=$((new_mask | bits))
            fi
            ;;
        group:*)
            permission_bits "$permissions"
            new_mask=$((new_mask | bits))
            [ -n "$name" ] || group_bits=$bits
            ;;
        mask:)
            permission_bits "$permissions"
            old_mask=$bits
            ;;
    esac
done <<< "$acl"
[ "$has_grant" != yes ] || exit 0
[ -n "$group_bits" ] || { printf '%s\n' 'Missing group ACL' >&2; exit 65; }
old_mask=${old_mask:-$group_bits}
[ "$new_mask" -eq "$old_mask" ] || {
    printf '%s\n' 'Refusing ACL repair that changes group mode bits' >&2
    exit 65
}
setfacl -m u:assisthub-core:r -- "$target"
