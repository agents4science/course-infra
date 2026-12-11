#!/bin/bash
# ALCF lane token refresh wrapper (launchd agent com.agents4science.alcf-refresh).
export PATH=/Users/ian/.local/bin:/Users/ian/.pyenv/shims:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin
cd /Users/ian/AAA/Code/course-infra || exit 1
set -a; . ./.env; set +a
echo "=== $(date) ===" >> /tmp/alcf_refresh.log
python3 scripts/refresh_alcf_token.py >> /tmp/alcf_refresh.log 2>&1
