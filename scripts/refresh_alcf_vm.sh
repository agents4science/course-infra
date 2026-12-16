#!/bin/sh
# ALCF lane token refresh on the course VM (systemd timer alcf-refresh.timer).
# Mac counterpart: refresh_alcf.sh (launchd). Requires: uv in ~/.local/bin,
# the Globus token store in ~/.globus/app (copied once from the instructor
# machine), python3-requests, and /opt/course-infra/.env with the master key.
set -eu
export PATH="$HOME/.local/bin:/usr/bin:/bin"
cd /opt/course-infra
set -a; . ./.env; set +a
exec python3 scripts/refresh_alcf_token.py
