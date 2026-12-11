#!/usr/bin/env python3
"""Probe: run one ReplicationBench task with a gateway model (e.g. Inkling).

    python bakeoff/repbench_probe.py --paper galactic_dtd --task dtd_median_times \
        --key sk-... [--model argonne-coder] [--bench ~/AAA/Code/replicationbench-release]

Minimal bridge, not the full Inspect harness: masked manuscript + task prompt,
a run_python tool executed in the course sandbox image (no network), a submit
tool, tolerance scoring. First used 2026-12-10 for the Inkling probe (no open
model has published ReplicationBench numbers).
"""

import argparse, json, os, pathlib, subprocess, tempfile, requests

IMAGE = os.environ.get("REPBENCH_IMAGE", "agents4science/sandbox:latest")
GATEWAY = "http://localhost:4000"

TOOLS = [
    {"type": "function", "function": {
        "name": "run_python",
        "description": "Run a Python script in the sandbox (scientific Python: numpy, pandas, and on the sci image scipy/astropy; no internet). Returns stdout+stderr tail. Files persist in /work between calls.",
        "parameters": {"type": "object", "properties": {"code": {"type": "string"}},
                       "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "submit",
        "description": "Submit your final numeric answers, in the order the task asks for them.",
        "parameters": {"type": "object", "properties": {"answers": {"type": "array", "items": {"type": "number"}}},
                       "required": ["answers"]}}},
]


def run_python(code: str, workdir: pathlib.Path) -> str:
    (workdir / "snippet.py").write_text(code)
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "--network", "none", "-m", "2g",
             "-v", f"{workdir}:/work", "-w", "/work", IMAGE,
             "python", "snippet.py"],
            capture_output=True, text=True, timeout=240)
        out = (r.stdout + r.stderr)[-4000:]
        return out or f"(no output; exit {r.returncode})"
    except subprocess.TimeoutExpired:
        return "ERROR: execution timed out (240s)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", required=True)
    ap.add_argument("--task", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--model", default="argonne-coder")
    ap.add_argument("--bench", default=str(pathlib.Path.home() / "AAA/Code/replicationbench-release"))
    ap.add_argument("--data", default="", help="dir whose contents are copied into the sandbox /work")
    ap.add_argument("--max-turns", type=int, default=22)
    args = ap.parse_args()

    bench = pathlib.Path(args.bench)
    task = json.loads((bench / f"src/dataset/tasks/{args.paper}/{args.task}.json").read_text())
    manuscript = (bench / f"src/dataset/manuscripts/masked/{args.paper}.txt").read_text()

    workdir = pathlib.Path(tempfile.mkdtemp(prefix=f"repbench_{args.paper}_"))
    if args.data:
        subprocess.run(["cp", "-r", *[str(p) for p in pathlib.Path(args.data).iterdir()], str(workdir)], check=True)

    sys_prompt = ("You are replicating a numeric result from a research paper. Work step by step "
                  "with the run_python tool (scientific Python stack; no internet; files persist in /work). "
                  "Never guess or estimate an answer you did not compute. When confident, call submit "
                  "with the numeric answers in the order requested.")
    user = (f"MASKED MANUSCRIPT:\n{manuscript}\n\n---\nTASK: {task.get('description','')}\n"
            f"INSTRUCTIONS: {task.get('instructions','')}\n"
            "Compute the required values and submit them with the submit tool.")
    messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]

    hdr = {"Authorization": f"Bearer {args.key}"}
    toks_in = toks_out = 0
    answers = None
    for turn in range(args.max_turns):
        r = requests.post(f"{GATEWAY}/v1/chat/completions", headers=hdr, timeout=600,
                          json={"model": args.model, "messages": messages, "tools": TOOLS,
                                "max_tokens": 16000})
        r.raise_for_status()
        d = r.json()
        u = d.get("usage", {})
        toks_in += u.get("prompt_tokens", 0); toks_out += u.get("completion_tokens", 0)
        msg = d["choices"][0]["message"]
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            messages.append({"role": "user", "content": "Continue; use run_python, then submit."})
            continue
        done = False
        for c in calls:
            fn = c["function"]["name"]
            try:
                fnargs = json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": "ERROR: malformed tool arguments (invalid JSON); retry the call"})
                continue
            if fn == "submit":
                answers = fnargs.get("answers"); done = True
                result = "received"
            else:
                result = run_python(fnargs.get("code", ""), workdir)
                print(f"--- turn {turn} run_python ->\n{result[:600]}\n")
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
        if done:
            break

    expected, tol = task["expected_output"], task.get("tolerance")
    exp = expected if isinstance(expected, list) else [expected]
    tl = tol if isinstance(tol, list) else [tol] * len(exp)
    ok = answers is not None and len(answers) == len(exp) and all(
        abs(a - e) <= (t if t else max(1e-9, 0.01 * abs(e))) for a, e, t in zip(answers, exp, tl))
    print(json.dumps({"paper": args.paper, "task": args.task, "model": args.model,
                      "submitted": answers, "expected": exp, "tolerance": tl,
                      "correct": ok, "turns": turn + 1,
                      "tokens_in": toks_in, "tokens_out": toks_out,
                      "workdir": str(workdir)}, indent=1))


if __name__ == "__main__":
    main()
