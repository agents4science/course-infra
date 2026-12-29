#!/usr/bin/env python3
"""Predicted vs. actual lab cost, one dot per student: the calibration reveal.

Pulls each student's actual token total from the gateway spend logs and their
predicted total from lab1/PREDICTION.md in their work repo, then writes a
self-contained calibration.html (scatter on log axes, diagonal = perfectly
calibrated) plus a table. Predictions are free text; numbers are extracted
heuristically ("50k", "2 million", "120,000") and anything unparseable is
listed for manual entry via --pred email=tokens.

Usage:
    LITELLM_MASTER_KEY=... python3 calibration_chart.py keys.csv \
        [--gateway URL] [--since 2027-01-01] [--pred email=tokens ...] \
        [--out calibration.html]

Needs `gh` authenticated for the course org (prediction fetch).
"""

import argparse
import base64
import csv
import html
import json
import math
import os
import re
import subprocess
import sys

import requests

ORG = "agents4science"


def actual_tokens(gateway: str, master: str, key: str, since: str) -> tuple[int, float]:
    r = requests.get(f"{gateway}/spend/logs", params={"api_key": key},
                     headers={"Authorization": f"Bearer {master}"}, timeout=60)
    r.raise_for_status()
    logs = [x for x in r.json() if not since or x.get("startTime", "") >= since]
    return (sum(x.get("total_tokens") or 0 for x in logs),
            sum(x.get("spend") or 0.0 for x in logs))


def predicted_tokens(cnetid: str) -> int | None:
    r = subprocess.run(
        ["gh", "api", f"repos/{ORG}/work-{cnetid}/contents/lab1/PREDICTION.md",
         "--jq", ".content"],
        capture_output=True, text=True)
    if r.returncode != 0:
        return None
    text = base64.b64decode(r.stdout).decode(errors="replace")
    # keep the cost question's section if present
    m = re.search(r"2\..*", text, re.S)
    scope = m.group(0) if m else text
    best = None
    for num, suffix in re.findall(
            r"([\d][\d,\.]*)\s*(million|thousand|[mMkK])?\b", scope):
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        mult = {"million": 1e6, "m": 1e6, "M": 1e6,
                "thousand": 1e3, "k": 1e3, "K": 1e3}.get(suffix, 1)
        v *= mult
        if v >= 100:  # ignore small numbers (question numbering, "8 iterations")
            best = max(best or 0, int(v))
    return best


def render(rows: list[dict], out: str) -> None:
    pts = [r for r in rows if r["pred"] and r["actual"]]
    lo = min([min(r["pred"], r["actual"]) for r in pts] or [100]) * 0.5
    hi = max([max(r["pred"], r["actual"]) for r in pts] or [1e6]) * 2

    def sx(v):  # log scale to 0..640
        return 60 + 580 * (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))

    def sy(v):
        return 420 - 380 * (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))

    dots = "\n".join(
        f'<circle cx="{sx(r["pred"]):.1f}" cy="{sy(r["actual"]):.1f}" r="5" '
        f'class="dot"><title>{html.escape(r["name"])}: predicted '
        f'{r["pred"]:,}, actual {r["actual"]:,}</title></circle>'
        for r in pts)
    ticks = ""
    v = 10 ** math.ceil(math.log10(lo))
    while v < hi:
        ticks += (f'<line x1="{sx(v):.0f}" y1="420" x2="{sx(v):.0f}" y2="424" class="tick"/>'
                  f'<text x="{sx(v):.0f}" y="438" class="lbl" text-anchor="middle">{v:,.0f}</text>'
                  f'<line x1="56" y1="{sy(v):.0f}" x2="60" y2="{sy(v):.0f}" class="tick"/>'
                  f'<text x="52" y="{sy(v):.0f}" class="lbl" text-anchor="end" dy="4">{v:,.0f}</text>')
        v *= 10

    ratios = sorted(r["actual"] / r["pred"] for r in pts)
    med = ratios[len(ratios) // 2] if ratios else 0
    table = "\n".join(
        f'<tr><td>{html.escape(r["name"])}</td>'
        f'<td>{r["pred"]:,}</td><td>{r["actual"]:,}</td>'
        f'<td>{r["actual"]/r["pred"]:.1f}×</td></tr>'
        for r in sorted(pts, key=lambda r: -r["actual"] / r["pred"]))
    missing = ", ".join(html.escape(r["name"]) for r in rows if not r["pred"]) or "none"

    open(out, "w").write(f"""<!doctype html><meta charset="utf-8">
<title>Lab 1 calibration</title>
<style>
:root {{ --ink:#1a1f24; --mut:#667380; --sur:#ffffff; --dot:#4A90D9; --line:#99a3ad; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --ink:#e8ecef; --mut:#9aa6b2; --sur:#14181c; --dot:#6aa8e8; --line:#5a646e; }} }}
body {{ background:var(--sur); color:var(--ink); font:15px/1.5 -apple-system,sans-serif;
       max-width:46rem; margin:2rem auto; padding:0 1rem; }}
h1 {{ font-size:1.3rem }} .n {{ color:var(--mut) }}
.dot {{ fill:var(--dot); fill-opacity:.75; stroke:var(--sur); stroke-width:2 }}
.diag {{ stroke:var(--line); stroke-dasharray:5 4 }}
.tick {{ stroke:var(--line) }} .lbl {{ fill:var(--mut); font-size:11px }}
.ax {{ fill:var(--mut); font-size:12px }}
table {{ border-collapse:collapse; width:100% }} td,th {{ padding:.3rem .6rem;
  border-bottom:1px solid var(--line); text-align:right }}
td:first-child,th:first-child {{ text-align:left }}
</style>
<h1>Lab 1: predicted vs. actual tokens</h1>
<p class="n">{len(pts)} of {len(rows)} students plotted · median miss {med:.1f}×
 · diagonal = perfectly calibrated · dots above it under-predicted</p>
<svg viewBox="0 0 680 450" role="img" aria-label="scatter of predicted versus actual tokens">
<line x1="{sx(lo):.0f}" y1="{sy(lo):.0f}" x2="{sx(hi):.0f}" y2="{sy(hi):.0f}" class="diag"/>
{ticks}{dots}
<text x="360" y="449" class="ax" text-anchor="middle">predicted tokens</text>
<text x="14" y="230" class="ax" transform="rotate(-90 14 230)" text-anchor="middle">actual tokens</text>
</svg>
<details><summary>table</summary>
<table><tr><th>student</th><th>predicted</th><th>actual</th><th>miss</th></tr>{table}</table>
</details>
<p class="n">No parseable prediction: {missing}</p>
""")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("keys_csv")
    ap.add_argument("--gateway", default="https://gateway.agents4science.dev")
    ap.add_argument("--since", default="")
    ap.add_argument("--pred", action="append", default=[], metavar="email=tokens")
    ap.add_argument("--out", default="calibration.html")
    args = ap.parse_args()

    master = os.environ.get("LITELLM_MASTER_KEY") or sys.exit("set LITELLM_MASTER_KEY")
    overrides = {k: int(v) for k, v in (p.split("=", 1) for p in args.pred)}

    rows = []
    for r in csv.DictReader(open(args.keys_csv)):
        cnetid = r["email"].split("@")[0]
        tokens, spend = actual_tokens(args.gateway, master, r["key"], args.since)
        pred = overrides.get(r["email"]) or predicted_tokens(cnetid)
        rows.append({"name": r["name"], "pred": pred, "actual": tokens, "spend": spend})
        print(f'{r["email"]}: actual={tokens:,} pred={pred or "—"}')
    render(rows, args.out)
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
