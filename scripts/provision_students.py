#!/usr/bin/env python3
"""Create per-student course access: gateway key, GitHub org invite, work repo.

Usage:
    python provision_students.py roster.csv [--budget-usd 25] [--gateway URL]
                                 [--invites] [--repos]

roster.csv columns: name,email  (optional: github)
  - key:    gateway virtual key, alias = email, hard cap = --budget-usd
  - --invites: GitHub org email invitation onto the winter-2027-students team
  - --repos:   private repo work-<cnetid> from course-template (cnetid = email
               local part), staff team granted read; the student is added as a
               collaborator later by link_repos.py, once their invite is
               accepted and their GitHub login is known.

Writes keys.csv (name,first,email,key) for the mail merge — distribute
individually; never commit. GitHub steps shell out to `gh` (needs admin:org).
Reruns are safe: existing invites/repos are reported and skipped; keys are
NOT deduplicated (a rerun mints a second key), so cut the roster down first.
"""

import argparse
import csv
import os
import subprocess
import sys

import requests

ORG = "agents4science"
STUDENT_TEAM_ID = 21348010   # winter-2027-students
STAFF_TEAM = "winter-2027"
TEMPLATE = "course-template"


def gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True)


def invite(email: str) -> str:
    r = gh(f"orgs/{ORG}/invitations", "-f", f"email={email}",
           "-F", f"team_ids[]={STUDENT_TEAM_ID}")
    if r.returncode == 0:
        return "invited"
    if "already" in r.stderr + r.stdout:
        return "already invited/member"
    return f"INVITE FAILED: {(r.stderr or r.stdout).strip()[:200]}"


def make_repo(cnetid: str) -> str:
    name = f"work-{cnetid}"
    r = gh(f"repos/{ORG}/{TEMPLATE}/generate", "-f", f"owner={ORG}",
           "-f", f"name={name}", "-F", "private=true")
    if r.returncode != 0:
        if "already exists" in r.stderr + r.stdout:
            return f"{name}: already exists"
        return f"{name}: REPO FAILED: {(r.stderr or r.stdout).strip()[:200]}"
    g = gh("-X", "PUT", f"orgs/{ORG}/teams/{STAFF_TEAM}/repos/{ORG}/{name}",
           "-f", "permission=pull")
    return name if g.returncode == 0 else f"{name}: STAFF GRANT FAILED"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("roster")
    ap.add_argument("--budget-usd", type=float, default=25.0,
                    help="initial hard spend cap per student (top up at the gates)")
    ap.add_argument("--gateway",
                    default=os.environ.get("GATEWAY_URL", "http://localhost:4000"))
    ap.add_argument("--invites", action="store_true", help="send GitHub org invitations")
    ap.add_argument("--repos", action="store_true", help="create work-<cnetid> repos")
    args = ap.parse_args()

    master_key = os.environ.get("LITELLM_MASTER_KEY")
    if not master_key:
        sys.exit("set LITELLM_MASTER_KEY")

    out = []
    with open(args.roster) as f:
        for row in csv.DictReader(f):
            email = row["email"].strip().lower()
            cnetid = email.split("@")[0]
            resp = requests.post(
                f"{args.gateway}/key/generate",
                headers={"Authorization": f"Bearer {master_key}"},
                json={
                    "key_alias": email,
                    "max_budget": args.budget_usd,  # hard cap: refused beyond this
                    "metadata": {
                        "name": row["name"],
                        "github": row.get("github", ""),
                        "cohort": "winter-2027",
                        "role": "student",
                    },
                },
                timeout=30,
            )
            resp.raise_for_status()
            out.append({"name": row["name"],
                        "first": row["name"].split()[0],
                        "email": email,
                        "key": resp.json()["key"]})
            notes = []
            if args.invites:
                notes.append(invite(email))
            if args.repos:
                notes.append(make_repo(cnetid))
            print(f"provisioned {email}" + (f"  ({'; '.join(notes)})" if notes else ""))

    with open("keys.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["name", "first", "email", "key"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"\n{len(out)} keys written to keys.csv — distribute individually; do not commit.")


if __name__ == "__main__":
    main()
