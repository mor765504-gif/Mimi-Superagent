FROM mcr.microsoft.com/playwright:v1.55.0-noble AS gateway-runtime
COPY gateway/ /app/gateway/
RUN rm -rf /app/gateway/tests \
    && find /app/gateway -name '._*' -delete \
    && find /app/gateway -type d -exec chmod 0755 {} + \
    && find /app/gateway -type f -exec chmod 0444 {} +

# Native fs-ext is compiled against the same Node/OS as the runtime. Build
# tools stay in this stage; only the installed production modules are copied.
FROM mcr.microsoft.com/playwright:v1.55.0-noble AS node-deps
WORKDIR /app
COPY package.json package-lock.json ./
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 make g++ \
    && npm ci --omit=dev \
    && npm cache clean --force

FROM mcr.microsoft.com/playwright:v1.55.0-noble

RUN apt-get update \
    && apt-get install -y --no-install-recommends x11vnc novnc websockify openbox x11-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY package.json package-lock.json ./
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
COPY --from=node-deps /app/node_modules/ ./node_modules/
COPY --chmod=0555 entrypoint.sh ./
COPY --chmod=0444 collector.mjs assignment_titles.mjs calendar.mjs attendance_helpers.mjs attendance_capture.mjs attendance_watch.mjs login_monitor.mjs lean_mapping.mjs lean_spool.mjs ./
COPY --from=gateway-runtime /app/gateway/ ./gateway/
RUN mkdir -p /data/profile && chown -R pwuser:pwuser /data
USER pwuser
ENTRYPOINT ["/app/entrypoint.sh"]
