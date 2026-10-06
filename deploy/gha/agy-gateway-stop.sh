# Rollback for agy-gateway-install.sh: stops and disables the gateway user service.
# Leaves the release, config, agent file and Google login in place.
set -u
U=assisthub-agy; UID_AGY=$(id -u "$U")
runuser -u "$U" -- env XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
  systemctl --user disable --now assisthub-agy
runuser -u "$U" -- env XDG_RUNTIME_DIR=/run/user/"$UID_AGY" systemctl --user is-active assisthub-agy || true
