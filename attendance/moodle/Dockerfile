FROM mcr.microsoft.com/playwright:v1.55.0-noble

RUN apt-get update \
    && apt-get install -y --no-install-recommends x11vnc novnc websockify openbox x11-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY package.json ./
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
RUN npm install --omit=dev && npm cache clean --force
COPY --chmod=0555 entrypoint.sh ./
COPY --chmod=0444 collector.mjs assignment_titles.mjs attendance_helpers.mjs attendance_capture.mjs attendance_watch.mjs login_monitor.mjs lean_mapping.mjs lean_spool.mjs ./
RUN mkdir -p /data/profile && chown -R pwuser:pwuser /data
USER pwuser
ENTRYPOINT ["/app/entrypoint.sh"]
