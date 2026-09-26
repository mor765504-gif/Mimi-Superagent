# Official Cloudflare WARP client in tunnel mode (MASQUE) behind microsocks, for the HK -> Korea upstream leg.
# The package drags in desktop libraries (GTK/WebKit/Mesa) for its tray app; keeping it in a
# container keeps them off the host. See docs/runbook.md "WARP 中转".
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends curl gpg ca-certificates dbus iproute2 microsocks >/dev/null \
 && curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | gpg --dearmor -o /usr/share/keyrings/cf.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/cf.gpg] https://pkg.cloudflareclient.com/ noble main" > /etc/apt/sources.list.d/cf.list \
 && apt-get update -qq && apt-get install -y -qq --no-install-recommends cloudflare-warp >/dev/null && rm -rf /var/lib/apt/lists/*
COPY entry.sh /entry.sh
RUN chmod 755 /entry.sh
CMD ["/entry.sh"]
