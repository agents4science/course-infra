#!/bin/sh
# Rewrite the AWS temp credentials in .env from the local `aws login` session
# (profile uchicago-course) and recreate the gateway so it picks them up.
# Temp creds expire in hours; run this (or re-run `aws login`) when the
# frontier-* lanes start returning auth errors. Dev convenience only — the
# production VM uses an instance role, not .env credentials.
set -eu
cd "$(dirname "$0")/.."

AWS=${AWS_CLI:-aws}
PROFILE=${AWS_PROFILE_NAME:-uchicago-course}

creds=$("$AWS" configure export-credentials --profile "$PROFILE" --format env) || {
  echo "export-credentials failed - run: aws login --profile $PROFILE" >&2
  exit 1
}

sed -i '' '/^AWS_ACCESS_KEY_ID=/d;/^AWS_SECRET_ACCESS_KEY=/d;/^AWS_SESSION_TOKEN=/d' .env
printf '%s\n' "$creds" | sed 's/^export //' |
  grep -E '^AWS_(ACCESS_KEY_ID|SECRET_ACCESS_KEY|SESSION_TOKEN)=' >> .env

docker compose up -d gateway
