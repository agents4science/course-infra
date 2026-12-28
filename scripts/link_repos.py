#!/usr/bin/env python3
"""Grant each student push access to their work-<cnetid> repo.

GitHub email invitations don't reveal the accepting account's login, so this
runs after acceptance and matches org members to the roster:

  1. exact/loose profile-name match against roster names (auto-link), or
  2. manual overrides: --map cnetid=githublogin (repeatable).

Unmatched repos and unmatched members are listed at the end — chase those by
hand (or on the studio floor). Safe to rerun; existing collaborators are fine.

Usage:
    python link_repos.py roster.csv [--map cnetid=login ...] [--dry-run]
"""

import argparse
import csv
import json
import subprocess
import sys

ORG = "agents4science"
STAFF = set()  # filled from the staff team, never auto-linked


def gh_json(*args: str):
    r = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"gh api {' '.join(args)}: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def norm(s: str) -> str:
    return "".join(c for c in (s or "").lower() if c.isalpha())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("roster")
    ap.add_argument("--map", action="append", default=[], metavar="cnetid=login")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    overrides = dict(m.split("=", 1) for m in args.map)

    with open(args.roster) as f:
        students = {row["email"].strip().lower().split("@")[0]: row["name"]
                    for row in csv.DictReader(f)}

    staff = {m["login"] for m in gh_json(f"orgs/{ORG}/teams/winter-2027/members")}
    members = [m["login"] for m in gh_json(f"orgs/{ORG}/members", "--paginate")
               if m["login"] not in staff]
    profiles = {login: norm(gh_json(f"users/{login}").get("name", "")) for login in members}

    linked, unmatched_repos = [], []
    used = set()
    for cnetid, name in students.items():
        login = overrides.get(cnetid)
        if not login:
            hits = [lg for lg, pn in profiles.items()
                    if pn and pn == norm(name) and lg not in used]
            login = hits[0] if len(hits) == 1 else None
        if not login:
            unmatched_repos.append(f"work-{cnetid} ({name})")
            continue
        used.add(login)
        if args.dry_run:
            print(f"would link work-{cnetid} -> {login}")
            continue
        r = subprocess.run(
            ["gh", "api", "-X", "PUT",
             f"repos/{ORG}/work-{cnetid}/collaborators/{login}",
             "-f", "permission=push"],
            capture_output=True, text=True)
        status = "linked" if r.returncode == 0 else f"FAILED: {r.stderr.strip()[:150]}"
        print(f"work-{cnetid} -> {login}: {status}")
        linked.append(cnetid)

    leftover = [lg for lg in members if lg not in used]
    print(f"\n{len(linked)} linked; {len(unmatched_repos)} unmatched repos; "
          f"{len(leftover)} unmatched members")
    for x in unmatched_repos:
        print(f"  no login for: {x}")
    for lg in leftover:
        print(f"  no repo for member: {lg}")
    if unmatched_repos:
        print("resolve with: --map cnetid=githublogin")


if __name__ == "__main__":
    main()
