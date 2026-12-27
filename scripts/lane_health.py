#!/usr/bin/env python3
"""Probe every gateway lane and email (SNS) on state change.

Runs on the VM from lane-health.timer. Probes the public gateway URL — the
same path students use, so DNS, TLS, Caddy, the gateway, and the provider
are all under test. Emails only when a lane changes state (fail or recover),
so a long outage is one message, not one per run.

Env (from /opt/course-infra/.env via the systemd unit):
    LANE_HEALTH_KEY   gateway key for the probes (small cap, alias lane-health)
    LANE_HEALTH_TOPIC SNS topic ARN
Usage: lane_health.py [--test]   (--test publishes a test email and exits)
"""

import json
import os
import sys
import urllib.error
import urllib.request

GATEWAY = os.environ.get("LANE_HEALTH_GATEWAY", "https://gateway.agents4science.dev")
LANES = ["frontier-general", "frontier-reasoning", "argonne-general", "argonne-coder"]
STATE = "/opt/course-infra/.lane_health_state.json"
TOPIC = os.environ.get("LANE_HEALTH_TOPIC", "")
KEY = os.environ.get("LANE_HEALTH_KEY", "")
TIMEOUT = 120  # Argonne models may cold-start


def probe(lane: str) -> tuple[bool, str]:
    body = json.dumps({
        "model": lane,
        "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
        "max_tokens": 300,
    }).encode()
    req = urllib.request.Request(
        f"{GATEWAY}/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            reply = json.load(r)
        content = reply["choices"][0]["message"].get("content") or ""
        if "OK" in content.upper():
            return True, ""
        return False, f"unexpected reply: {content[:200]!r}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}"
    except Exception as e:  # noqa: BLE001  - any failure is a lane failure
        return False, f"{type(e).__name__}: {e}"


def publish(subject: str, message: str) -> None:
    import boto3
    boto3.client("sns", region_name="us-east-1").publish(
        TopicArn=TOPIC, Subject=subject[:99], Message=message)


def main() -> None:
    if "--test" in sys.argv:
        publish("[course gateway] lane-health test", "Test message; the alert path works.")
        print("test published")
        return

    results = {lane: probe(lane) for lane in LANES}
    try:
        with open(STATE) as f:
            previous = json.load(f)
    except (OSError, ValueError):
        previous = {}

    changes = []
    for lane, (ok, err) in results.items():
        was_ok = previous.get(lane, True)
        if ok and not was_ok:
            changes.append(f"RECOVERED: {lane}")
        elif not ok and was_ok:
            changes.append(f"DOWN: {lane}\n  {err}")
        print(f"{lane}: {'ok' if ok else 'FAIL ' + err}")

    with open(STATE, "w") as f:
        json.dump({lane: ok for lane, (ok, _) in results.items()}, f)

    if changes:
        down = sum(1 for ok, _ in results.values() if not ok)
        subject = f"[course gateway] {down} lane(s) down" if down else "[course gateway] all lanes recovered"
        publish(subject, "\n".join(changes) + f"\n\nProbed {GATEWAY} at max_tokens=300.")
        print("alert published")


if __name__ == "__main__":
    main()
