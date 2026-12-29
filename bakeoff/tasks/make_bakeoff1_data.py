#!/usr/bin/env python3
"""Generate bakeoff1_data/ deterministically and print the check values.

Rerunning always reproduces the same files (fixed seed), so the YAML checks
stay valid. Committed alongside the generated files as their provenance.
"""

import csv
import random
import statistics
from pathlib import Path

random.seed(20270113)
out = Path(__file__).parent / "bakeoff1_data"
out.mkdir(exist_ok=True)

# measurements.csv — mean of the value column
rows = [(f"m{i:04d}", round(random.uniform(0, 500), 4)) for i in range(500)]
with open(out / "measurements.csv", "w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["id", "value"])
    w.writerows(rows)
mean = statistics.mean(v for _, v in rows)
print(f"measurements mean: {mean:.2f}")

# runs.log — count FAILED lines
statuses = random.choices(["OK", "OK", "OK", "FAILED", "RETRY"], k=800)
with open(out / "runs.log", "w") as f:
    for i, s in enumerate(statuses):
        f.write(f"2026-11-{(i % 28) + 1:02d}T{i % 24:02d}:00 run-{i:04d} status={s}\n")
print(f"FAILED count: {statuses.count('FAILED')}")

# samples.csv + labels.csv — label of the sample with the highest value
ids = [f"s{i:03d}" for i in range(120)]
vals = {i: round(random.uniform(0, 100), 3) for i in ids}
minerals = ["basalt", "gneiss", "obsidian", "pumice", "schist", "granite"]
labels = {i: random.choice(minerals) for i in ids}
with open(out / "samples.csv", "w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["sample_id", "value"])
    w.writerows(sorted(vals.items()))
with open(out / "labels.csv", "w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["sample_id", "label"])
    w.writerows(sorted(labels.items()))
top = max(vals, key=vals.get)
print(f"highest sample: {top} -> {labels[top]}")

# environment.yml — which numpy is pinned
(out / "environment.yml").write_text(
    "name: paper-env\ndependencies:\n  - python=3.11\n  - numpy==1.26.4\n"
    "  - pandas==2.1.3\n  - pip:\n    - arxiv==2.1.0\n")
print("numpy pin: 1.26.4")
