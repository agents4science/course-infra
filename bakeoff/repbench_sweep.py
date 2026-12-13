#!/usr/bin/env python3
"""Sweep ReplicationBench with a gateway model via repbench_probe.py.

Resumable: skips (paper,task) pairs already in the results file. Gates on
gateway health (Tara has incidents); prefetches wget/HF datasets; skips
GPU-flagged papers and datasets over --max-gb.

    python bakeoff/repbench_sweep.py --key sk-... [--model argonne-coder]
"""
import argparse, json, glob, os, pathlib, subprocess, time, urllib.request

BENCH = pathlib.Path.home() / "AAA/Code/replicationbench-release"
DATA = pathlib.Path("/tmp/repbench_data")
HERE = pathlib.Path(__file__).parent

def gateway_ok(key, model):
    import requests
    try:
        r = requests.post("http://localhost:4000/v1/chat/completions", timeout=120,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": model, "messages": [{"role": "user", "content": "x " * 60000 + " Say OK"}],
                                "max_tokens": 50})
        return r.status_code == 200
    except Exception:
        return False

def fetch(url, dest):
    if dest.exists() and dest.stat().st_size > 0: return True
    try:
        urllib.request.urlretrieve(url, dest); return True
    except Exception as e:
        print(f"  fetch failed {url}: {e}"); return False

def prefetch(paper, ds, max_gb):
    d = DATA / paper; d.mkdir(parents=True, exist_ok=True)
    kind = ds.get("kind", "none")
    if kind == "none": return str(d)
    if kind == "wget":
        urls = ds.get("url") or []
        urls = urls if isinstance(urls, list) else [urls]
        for u in urls:
            name = u.split("/")[-1]
            if not fetch(u, d / name): return None
        return str(d)
    if kind == "huggingface":
        for repo in ds.get("hf_name", []):
            try:
                with urllib.request.urlopen(f"https://huggingface.co/api/datasets/{repo}/tree/main") as r:
                    files = json.load(r)
            except Exception as e:
                print(f"  HF list failed {repo}: {e}"); return None
            total = sum(f.get("size") or f.get("lfs", {}).get("size", 0) or 0 for f in files)
            if total > max_gb * 1e9:
                print(f"  SKIP {paper}: dataset {total/1e9:.1f} GB > cap"); return None
            for f in files:
                if f["path"].startswith("."): continue
                if not fetch(f"https://huggingface.co/datasets/{repo}/resolve/main/{f['path']}", d / pathlib.Path(f["path"]).name):
                    return None
        return str(d)
    print(f"  SKIP {paper}: dataset kind {kind} unsupported"); return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--model", default="argonne-coder")
    ap.add_argument("--results", default=str(DATA / "sweep_results.jsonl"))
    ap.add_argument("--max-gb", type=float, default=3.0)
    ap.add_argument("--max-diff", type=int, default=9)
    args = ap.parse_args()

    done = set()
    res = pathlib.Path(args.results)
    if res.exists():
        for line in res.open():
            try:
                r = json.loads(line)
                if 'error' not in r: done.add((r.get('paper'), r.get('task')))
            except Exception: pass

    papers = sorted(p.split("/")[-1].removesuffix(".json") for p in glob.glob(str(BENCH / "src/dataset/papers/*.json")))
    for paper in papers:
        meta = json.loads((BENCH / f"src/dataset/papers/{paper}.json").read_text())
        if meta.get("execution_requirements", {}).get("needs_gpu"):
            print(f"SKIP {paper}: needs GPU"); continue
        tasks = sorted(glob.glob(str(BENCH / f"src/dataset/tasks/{paper}/*.json")))
        todo = [t for t in tasks if (paper, pathlib.Path(t).stem) not in done
                and json.loads(open(t).read()).get("difficulty", 9) <= args.max_diff]
        if not todo: continue
        print(f"== {paper}: {len(todo)} tasks")
        ds = meta.get("dataset", {})
        dd = None
        for one in (ds if isinstance(ds, list) else [ds]):
            dd = prefetch(paper, one, args.max_gb)
            if dd is None: break
        if dd is None:
            res.open("a").write(json.dumps({"paper": paper, "task": None, "skipped": "dataset"}) + "\n"); continue
        for t in todo:
            tid = pathlib.Path(t).stem
            tries = 0
            while not gateway_ok(args.key, args.model):
                tries += 1
                if tries > 16: print("gateway unhealthy 4h; aborting"); return
                print("gateway unhealthy; sleeping 15 min"); time.sleep(900)
            out = subprocess.run(["python3", str(HERE / "repbench_probe.py"), "--paper", paper,
                                  "--task", tid, "--key", args.key, "--model", args.model,
                                  "--data", dd], capture_output=True, text=True, timeout=3000,
                                 env={**os.environ, "REPBENCH_IMAGE": "agents4science/sandbox-sci:latest"})
            txt = out.stdout + out.stderr
            i = txt.rfind("{")
            try:
                r = json.loads(txt[i:])
            except Exception:
                r = {"paper": paper, "task": tid, "error": txt[-300:]}
            res.open("a").write(json.dumps(r) + "\n")
            print(f"  {tid}: {'CORRECT' if r.get('correct') else 'wrong/err'}")
        subprocess.run(["rm", "-rf", str(DATA / paper)])  # reclaim disk; refetched on retry
    print("SWEEP COMPLETE")

if __name__ == "__main__":
    main()
