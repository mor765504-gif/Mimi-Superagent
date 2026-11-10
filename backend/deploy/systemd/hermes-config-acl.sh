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

# Preserve every unrelated group-class entry's effective permissions. Adding
# read to the mask must not unmask any existing read grants.
permission_bits() {
    case "$1" in
        ---) bits=0 ;; --x) bits=1 ;; -w-) bits=2 ;; -wx) bits=3 ;;
        r--) bits=4 ;; r-x) bits=5 ;; rw-) bits=6 ;; rwx) bits=7 ;;
        *) printf '%s\n' 'Invalid ACL permissions' >&2; exit 65 ;;
    esac
}
group_class_bits=()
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
                group_class_bits+=("$bits")
            fi
            ;;
        group:*)
            permission_bits "$permissions"
            group_class_bits+=("$bits")
            [ -n "$name" ] || group_bits=$bits
            ;;
        mask:)
            permission_bits "$permissions"
            old_mask=$bits
            ;;
    esac
done <<< "$acl"
[ -n "$group_bits" ] || { printf '%s\n' 'Missing group ACL' >&2; exit 65; }
old_mask=${old_mask:-$group_bits}
# A raw named-user grant is readable only through the group-class mask.
if [ "$has_grant" = yes ] && [ "$((old_mask & 4))" -ne 0 ]; then
    exit 0
fi
new_mask=$((old_mask | 4))
for entry_bits in "${group_class_bits[@]}"; do
    [ "$((entry_bits & new_mask))" -eq "$((entry_bits & old_mask))" ] || {
        printf '%s\n' 'Refusing ACL repair that changes effective permissions' >&2
        exit 65
    }
done
mask_permissions=(--- --x -w- -wx r-- r-x rw- rwx)
# Set exactly the checked mask; never let setfacl recalculate it from raw grants.
setfacl -n -m "u:assisthub-core:r,m::${mask_permissions[new_mask]}" -- "$target"
