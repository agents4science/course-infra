#!/usr/bin/env python3
"""Spending dashboard: Bedrock (real $) and ALCF (shadow $) lanes side by side.

    python scripts/spend_dashboard.py [--out console/index.html] [--aws] [--open]

Reads per-request spend from the gateway's Postgres (via `docker compose exec db`)
and per-key spend/caps from the gateway key API. --aws adds the AWS-billed
Bedrock actual from Cost Explorer as a cross-check (lags ~24h, costs $0.01/call).
Writes a self-contained HTML page; run it anywhere the compose stack runs
(laptop or the course VM).
"""

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
GATEWAY = os.environ.get("AGENTS_GATEWAY_URL", "http://localhost:4000")
MONTHLY_BUDGET_USD = 2500  # mirrors the AWS Budgets alarm "course-monthly"


def master_key() -> str:
    mk = os.environ.get("LITELLM_MASTER_KEY")
    if not mk:
        for line in (REPO / ".env").read_text().splitlines():
            if line.startswith("LITELLM_MASTER_KEY="):
                mk = line.split("=", 1)[1].strip()
    if not mk:
        sys.exit("set LITELLM_MASTER_KEY or put it in .env")
    return mk


def psql(query: str) -> list[list[str]]:
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-U", "litellm",
         "-d", "litellm", "-t", "-A", "-F", "\t", "-c", query],
        cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"psql failed: {r.stderr.strip()}")
    return [row.split("\t") for row in r.stdout.splitlines() if row]


def lane_of(model_group: str) -> str:
    if model_group.startswith("frontier"):
        return "Bedrock"
    if model_group.startswith("argonne"):
        return "ALCF"
    return "other"


def spend_rows() -> list[dict]:
    cols = {c[0] for c in psql(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='LiteLLM_SpendLogs'")}
    group_col = "model_group" if "model_group" in cols else "model"
    rows = psql(
        f'SELECT to_char(date_trunc(\'day\',"startTime"),\'YYYY-MM-DD\'), '
        f'COALESCE(NULLIF("{group_col}",\'\'),"model"), '
        f'ROUND(SUM(spend)::numeric,6), COUNT(*), COALESCE(SUM(total_tokens),0) '
        f'FROM "LiteLLM_SpendLogs" GROUP BY 1,2 ORDER BY 1')
    return [{"d": d, "model": m, "lane": lane_of(m),
             "spend": float(s), "requests": int(n), "tokens": int(t)}
            for d, m, s, n, t in rows]


def key_rows(mk: str) -> list[dict]:
    keys, page = [], 1
    while True:
        req = urllib.request.Request(
            f"{GATEWAY}/key/list?return_full_object=true&page={page}&size=100",
            headers={"Authorization": f"Bearer {mk}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            batch = json.load(resp).get("keys", [])
        keys += batch
        if len(batch) < 100:
            break
        page += 1
    out = []
    for k in keys:
        cap = k.get("max_budget")
        if not cap:  # master/service keys: uncapped, not a student
            continue
        out.append({"alias": k.get("key_alias") or k.get("key_name") or "key",
                    "spend": float(k.get("spend") or 0.0), "cap": float(cap)})
    out.sort(key=lambda r: r["spend"] / r["cap"], reverse=True)
    return out


def aws_actual() -> dict | None:
    today = dt.date.today()
    start = today.replace(day=1).isoformat()
    r = subprocess.run(
        ["aws", "ce", "get-cost-and-usage", "--time-period",
         f"Start={start},End={today.isoformat()}", "--granularity", "MONTHLY",
         "--metrics", "UnblendedCost", "--filter",
         '{"Dimensions":{"Key":"SERVICE","Values":["Amazon Bedrock"]}}'],
        capture_output=True, text=True)
    if r.returncode != 0:
        print(f"Cost Explorer unavailable: {r.stderr.strip()[:200]}", file=sys.stderr)
        return None
    results = json.loads(r.stdout)["ResultsByTime"]
    total = sum(float(x["Total"]["UnblendedCost"]["Amount"]) for x in results)
    return {"total": round(total, 4), "from": start, "through": today.isoformat()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "console" / "index.html"))
    ap.add_argument("--aws", action="store_true",
                    help="include AWS Cost Explorer Bedrock actuals")
    ap.add_argument("--open", action="store_true", help="open in browser")
    args = ap.parse_args()

    mk = master_key()
    data = {
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "monthly_budget": MONTHLY_BUDGET_USD,
        "month": dt.date.today().strftime("%Y-%m"),
        "rows": spend_rows(),
        "keys": key_rows(mk),
        "aws_actual": aws_actual() if args.aws else None,
    }
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.replace("__DATA__", json.dumps(data)))

    bed = sum(r["spend"] for r in data["rows"] if r["lane"] == "Bedrock")
    alcf = sum(r["spend"] for r in data["rows"] if r["lane"] == "ALCF")
    print(f"wrote {out}")
    print(f"Bedrock (real) ${bed:.4f} | ALCF (shadow) ${alcf:.4f} | "
          f"{sum(r['requests'] for r in data['rows'])} requests | "
          f"{len(data['keys'])} capped keys")
    if args.open:
        subprocess.run(["open", str(out)])


TEMPLATE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Course spend — Bedrock + ALCF</title>
<style>
.viz-root{
  color-scheme:light;
  --surface-1:#ffffff; --page:#f9f9f9;
  --text-primary:#191919; --text-secondary:#666666;
  --grid:#e7e7e7; --baseline:#c2c2c2; --border:rgba(11,11,11,0.10);
  --series-1:#257de0; --series-2:#f47230;
  --track:#cce3fd;
  --warning:#fbb315; --serious:#f18a59; --critical:#dc3c3d;
  --inset-ink:#ffffff;
}
@media (prefers-color-scheme: dark){
  :root:where(:not([data-theme="light"])) .viz-root{
    color-scheme:dark;
    --surface-1:#191919; --page:#0b0b0b;
    --text-primary:#efefef; --text-secondary:#9c9c9c;
    --grid:#303030; --baseline:#474747; --border:rgba(255,255,255,0.10);
    --series-1:#338ced; --series-2:#e76624;
    --track:#0e3d7e;
  }
}
body{margin:0;background:var(--page);font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--text-primary)}
.viz-root{max-width:1060px;margin:0 auto;padding:24px 20px 48px;background:var(--page)}
h1{font-size:20px;font-weight:600;margin:0}
.sub{color:var(--text-secondary);font-size:13px;margin:4px 0 16px}
.filters{display:flex;gap:8px;margin:0 0 16px}
.filters button{font:inherit;font-size:13px;padding:5px 12px;border:1px solid var(--border);
  border-radius:999px;background:var(--surface-1);color:var(--text-secondary);cursor:pointer}
.filters button[aria-pressed="true"]{color:var(--text-primary);font-weight:600;border-color:var(--baseline)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:12px}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:16px}
.tile .label{font-size:13px;color:var(--text-secondary)}
.tile .value{font-size:26px;font-weight:600;margin-top:4px}
.tile .note{font-size:12px;color:var(--text-secondary);margin-top:4px}
.meter{height:8px;border-radius:999px;background:var(--track);margin-top:10px;overflow:hidden}
.meter>div{height:100%;border-radius:999px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
@media (max-width:760px){.grid2{grid-template-columns:1fr}}
.card h2{font-size:14px;font-weight:600;margin:0 0 2px}
.card .csub{font-size:12px;color:var(--text-secondary);margin:0 0 12px}
.legend{display:flex;gap:16px;font-size:12px;color:var(--text-secondary);margin:0 0 8px}
.legend .key{display:inline-block;width:14px;height:0;border-top:2px solid;border-radius:2px;
  vertical-align:middle;margin-right:5px}
svg text{font-family:inherit}
.tooltip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);
  border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.12);
  display:none;z-index:10;color:var(--text-secondary)}
.tooltip .v{color:var(--text-primary);font-weight:600}
.tooltip .lk{display:inline-block;width:10px;border-top:2px solid;border-radius:2px;vertical-align:middle;margin-right:5px}
.row{display:grid;grid-template-columns:minmax(90px,1fr) 2fr auto;gap:10px;align-items:center;
  font-size:13px;padding:5px 0}
.row .fig{font-variant-numeric:tabular-nums;color:var(--text-secondary);white-space:nowrap}
.row .fig .tier{font-weight:600}
details{margin-top:16px}
summary{cursor:pointer;font-size:13px;color:var(--text-secondary)}
table{border-collapse:collapse;font-size:13px;margin-top:8px}
td,th{padding:4px 12px 4px 0;text-align:right;font-variant-numeric:tabular-nums;border-bottom:1px solid var(--grid)}
td:first-child,th:first-child{text-align:left}
.empty{color:var(--text-secondary);font-size:13px}
</style></head>
<body><div class="viz-root">
<h1>Course spend — Bedrock + ALCF</h1>
<p class="sub">CMSC 35370 gateway · Bedrock billed in real dollars, ALCF priced at shadow rates · generated <span id="gen"></span></p>
<div class="filters" id="filters" role="group" aria-label="Date range">
  <button data-days="0" aria-pressed="true">All</button>
  <button data-days="30" aria-pressed="false">Last 30 days</button>
  <button data-days="7" aria-pressed="false">Last 7 days</button>
</div>
<div class="tiles" id="tiles"></div>
<div class="card">
  <h2>Daily spend by lane</h2>
  <p class="csub">USD per day; ALCF is shadow-priced (no invoice behind it)</p>
  <div class="legend" id="legend"></div>
  <div id="linechart"></div>
</div>
<div class="grid2">
  <div class="card"><h2>Spend by model</h2><p class="csub">selected range</p><div id="models"></div></div>
  <div class="card"><h2>Key budgets</h2><p class="csub">quarter to date, against each key's hard cap</p><div id="keys"></div></div>
</div>
<details><summary>Data table — daily totals</summary><div id="table"></div></details>
<div class="tooltip" id="tt"></div>
<script>
const DATA = __DATA__;
const LANES = ["Bedrock","ALCF"];
const css = n => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(n).trim();
const money = v => v>=100 ? "$"+v.toFixed(0) : v>=1 ? "$"+v.toFixed(2) : "$"+v.toFixed(4).replace(/0+$/,"").replace(/\.$/,".00");
const el = (t,attrs={},text) => { const e=document.createElementNS("http://www.w3.org/2000/svg",t);
  for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v); if(text!=null)e.textContent=text; return e; };
let rangeDays = 0;

function rows(){ if(!rangeDays) return DATA.rows;
  const cut = new Date(Date.now()-rangeDays*864e5).toISOString().slice(0,10);
  return DATA.rows.filter(r=>r.d>=cut); }

function render(){
  document.getElementById("gen").textContent = DATA.generated;
  const R = rows();
  const lane = l => R.filter(r=>r.lane===l).reduce((s,r)=>s+r.spend,0);
  const reqs = R.reduce((s,r)=>s+r.requests,0);
  renderTiles(lane("Bedrock"), lane("ALCF"), reqs);
  renderLine(R); renderModels(R); renderKeys(); renderTable(R);
}

function renderTiles(bed, alcf, reqs){
  const t = document.getElementById("tiles"); t.textContent="";
  const tile = (label,value,note)=>{ const d=document.createElement("div");
    d.className="card tile";
    const l=document.createElement("div"); l.className="label"; l.textContent=label;
    const v=document.createElement("div"); v.className="value"; v.textContent=value;
    d.append(l,v);
    if(note){const n=document.createElement("div");n.className="note";n.textContent=note;d.append(n);}
    return d; };
  t.append(tile("Bedrock spend (real)", money(bed), "gateway-metered"));
  t.append(tile("ALCF spend (shadow)", money(alcf), "no invoice — shadow rates"));
  t.append(tile("Requests", reqs.toLocaleString(), "selected range"));
  // budget meter: gateway-metered Bedrock spend this month vs the AWS Budgets alarm
  const monthBed = DATA.rows.filter(r=>r.lane==="Bedrock"&&r.d.startsWith(DATA.month))
                            .reduce((s,r)=>s+r.spend,0);
  const actual = DATA.aws_actual ? DATA.aws_actual.total : null;
  const used = actual!=null ? Math.max(actual,monthBed) : monthBed;
  const frac = Math.min(used/DATA.monthly_budget,1);
  const fill = frac<.5?css("--series-1"):frac<.8?css("--warning"):frac<.95?css("--serious"):css("--critical");
  const d = tile("Bedrock vs monthly budget", money(used)+" of $"+DATA.monthly_budget.toLocaleString(),
    actual!=null ? "AWS-billed "+money(actual)+" (lags ~24h) · gateway "+money(monthBed)
                 : "gateway view; CE actuals not fetched (--aws)");
  const m=document.createElement("div"); m.className="meter";
  const f=document.createElement("div"); f.style.width=(frac*100).toFixed(1)+"%"; f.style.background=fill;
  m.append(f); d.append(m); t.append(d);
}

function renderLine(R){
  const host=document.getElementById("linechart"); host.textContent="";
  const days=[...new Set(R.map(r=>r.d))].sort();
  const leg=document.getElementById("legend"); leg.textContent="";
  LANES.forEach((l,i)=>{ const s=document.createElement("span");
    const k=document.createElement("span"); k.className="key"; k.style.borderTopColor=css("--series-"+(i+1));
    s.append(k,document.createTextNode(l)); leg.append(s); });
  if(!days.length){ host.innerHTML='<p class="empty">No traffic in this range.</p>'; return; }
  const by={}; LANES.forEach(l=>by[l]=days.map(d=>R.filter(r=>r.d===d&&r.lane===l).reduce((s,r)=>s+r.spend,0)));
  const W=Math.min(980,host.clientWidth||980), H=240, M={t:12,r:86,b:26,l:52};
  const max=Math.max(0.001,...LANES.flatMap(l=>by[l]));
  const step=niceStep(max/4), top=step*Math.ceil(max/step);
  const x=i=>days.length===1?(M.l+(W-M.l-M.r)/2):M.l+i*(W-M.l-M.r)/(days.length-1);
  const y=v=>H-M.b-(v/top)*(H-M.t-M.b);
  const svg=el("svg",{width:W,height:H,viewBox:`0 0 ${W} ${H}`,role:"img","aria-label":"Daily spend by lane"});
  for(let v=0;v<=top+1e-9;v+=step){
    svg.append(el("line",{x1:M.l,x2:W-M.r,y1:y(v),y2:y(v),stroke:v?css("--grid"):css("--baseline"),"stroke-width":1}));
    svg.append(el("text",{x:M.l-8,y:y(v)+4,"text-anchor":"end","font-size":11,fill:css("--text-secondary"),
      style:"font-variant-numeric:tabular-nums"},money(v)));
  }
  const tickEvery=Math.max(1,Math.ceil(days.length/8));
  days.forEach((d,i)=>{ if(i%tickEvery===0||i===days.length-1)
    svg.append(el("text",{x:x(i),y:H-8,"text-anchor":"middle","font-size":11,fill:css("--text-secondary")},d.slice(5))); });
  LANES.forEach((l,li)=>{ const c=css("--series-"+(li+1));
    if(days.length>1){
      const dstr=by[l].map((v,i)=>(i?"L":"M")+x(i).toFixed(1)+" "+y(v).toFixed(1)).join(" ");
      svg.append(el("path",{d:dstr,fill:"none",stroke:c,"stroke-width":2,"stroke-linecap":"round","stroke-linejoin":"round"}));
    }
    by[l].forEach((v,i)=>svg.append(el("circle",{cx:x(i),cy:y(v),r:4,fill:c,stroke:css("--surface-1"),"stroke-width":2})));
    // direct end label: identity via the colored mark beside secondary-ink text
    const ly=y(by[l][by[l].length-1]);
    svg.append(el("line",{x1:W-M.r+6,x2:W-M.r+20,y1:ly,y2:ly,stroke:c,"stroke-width":2,"stroke-linecap":"round"}));
    svg.append(el("text",{x:W-M.r+24,y:ly+4,"font-size":11,fill:css("--text-secondary")},l));
  });
  const cross=el("line",{y1:M.t,y2:H-M.b,stroke:css("--baseline"),"stroke-width":1,visibility:"hidden"});
  svg.append(cross);
  const tt=document.getElementById("tt");
  svg.addEventListener("pointermove",ev=>{
    const r=svg.getBoundingClientRect(), px=ev.clientX-r.left;
    let best=0,bd=1e9; days.forEach((d,i)=>{const dd=Math.abs(x(i)-px); if(dd<bd){bd=dd;best=i;}});
    cross.setAttribute("x1",x(best)); cross.setAttribute("x2",x(best)); cross.setAttribute("visibility","visible");
    tt.textContent=""; const h=document.createElement("div"); h.textContent=days[best]; tt.append(h);
    LANES.forEach((l,i)=>{ const row=document.createElement("div");
      const k=document.createElement("span"); k.className="lk"; k.style.borderTopColor=css("--series-"+(i+1));
      const v=document.createElement("span"); v.className="v"; v.textContent=money(by[l][best]);
      row.append(k,v,document.createTextNode(" "+l)); tt.append(row); });
    tt.style.display="block";
    tt.style.left=Math.min(ev.clientX+14,innerWidth-170)+"px"; tt.style.top=(ev.clientY+14)+"px";
  });
  svg.addEventListener("pointerleave",()=>{tt.style.display="none";cross.setAttribute("visibility","hidden");});
  host.append(svg);
}

function niceStep(raw){ const p=Math.pow(10,Math.floor(Math.log10(Math.max(raw,1e-6))));
  for(const m of [1,2,2.5,5,10]) if(m*p>=raw) return m*p; return 10*p; }

function renderModels(R){
  const host=document.getElementById("models"); host.textContent="";
  const agg={}; R.forEach(r=>{ const a=agg[r.model]??={spend:0,requests:0,tokens:0,lane:r.lane};
    a.spend+=r.spend; a.requests+=r.requests; a.tokens+=r.tokens; });
  const items=Object.entries(agg).sort((a,b)=>b[1].spend-a[1].spend).slice(0,12);
  if(!items.length){ host.innerHTML='<p class="empty">No traffic in this range.</p>'; return; }
  const max=Math.max(...items.map(([,a])=>a.spend),1e-9);
  const W=host.clientWidth||440,BARMAX=W-230,H=items.length*30+4;
  const svg=el("svg",{width:W,height:H,viewBox:`0 0 ${W} ${H}`,role:"img","aria-label":"Spend by model"});
  const tt=document.getElementById("tt");
  items.forEach(([name,a],i)=>{
    const yy=i*30+4, bw=Math.max(2,a.spend/max*BARMAX);
    svg.append(el("text",{x:150,y:yy+14,"text-anchor":"end","font-size":12,fill:css("--text-primary")},
      name.length>20?name.slice(0,19)+"…":name));
    const bar=el("path",{d:roundedRight(158,yy,bw,20,4),fill:css("--series-1")});
    bar.style.cursor="default";
    bar.addEventListener("pointermove",ev=>{ tt.textContent="";
      const h=document.createElement("div"); h.textContent=name+" · "+a.lane; tt.append(h);
      const v=document.createElement("div"); v.className="v"; v.textContent=money(a.spend); tt.append(v);
      const n=document.createElement("div");
      n.textContent=a.requests.toLocaleString()+" req · "+a.tokens.toLocaleString()+" tok"; tt.append(n);
      tt.style.display="block"; tt.style.left=Math.min(ev.clientX+14,innerWidth-170)+"px"; tt.style.top=(ev.clientY+14)+"px"; });
    bar.addEventListener("pointerleave",()=>tt.style.display="none");
    svg.append(bar);
    svg.append(el("text",{x:158+bw+6,y:yy+14,"font-size":11,fill:css("--text-secondary"),
      style:"font-variant-numeric:tabular-nums"},money(a.spend)));
  });
  host.append(svg);
}
function roundedRight(x,y,w,h,r){ r=Math.min(r,w);
  return `M${x} ${y} h${w-r} a${r} ${r} 0 0 1 ${r} ${r} v${h-2*r} a${r} ${r} 0 0 1 -${r} ${r} h-${w-r} Z`; }

function renderKeys(){
  const host=document.getElementById("keys"); host.textContent="";
  if(!DATA.keys.length){ host.innerHTML='<p class="empty">No budget-capped keys yet.</p>'; return; }
  DATA.keys.slice(0,14).forEach(k=>{
    const frac=Math.min(k.spend/k.cap,1);
    const tier=frac>=.95?["⛔","critical",css("--critical")]:frac>=.8?["⚠","warning",css("--serious")]
              :frac>=.5?["△","notice",css("--warning")]:["","",css("--series-1")];
    const row=document.createElement("div"); row.className="row";
    const name=document.createElement("span"); name.textContent=k.alias;
    const m=document.createElement("div"); m.className="meter"; m.style.marginTop="0";
    const f=document.createElement("div"); f.style.width=(frac*100).toFixed(1)+"%"; f.style.background=tier[2];
    m.append(f);
    const fig=document.createElement("span"); fig.className="fig";
    fig.textContent=money(k.spend)+" / "+money(k.cap)+" ";
    if(tier[1]){ const t=document.createElement("span"); t.className="tier";
      t.textContent=tier[0]+" "+tier[1]; fig.append(t); }
    row.append(name,m,fig); host.append(row);
  });
}

function renderTable(R){
  const host=document.getElementById("table"); host.textContent="";
  const days=[...new Set(R.map(r=>r.d))].sort();
  const tbl=document.createElement("table");
  const hr=document.createElement("tr");
  ["Day","Bedrock $","ALCF $","Other $","Requests"].forEach(h=>{
    const th=document.createElement("th"); th.textContent=h; hr.append(th); });
  tbl.append(hr);
  days.forEach(d=>{
    const tr=document.createElement("tr");
    const cell=t=>{const td=document.createElement("td");td.textContent=t;return td;};
    const of=l=>R.filter(r=>r.d===d&&r.lane===l).reduce((s,r)=>s+r.spend,0);
    tr.append(cell(d),cell(of("Bedrock").toFixed(4)),cell(of("ALCF").toFixed(4)),
      cell(of("other").toFixed(4)),
      cell(R.filter(r=>r.d===d).reduce((s,r)=>s+r.requests,0).toLocaleString()));
    tbl.append(tr);
  });
  host.append(tbl);
}

document.getElementById("filters").addEventListener("click",ev=>{
  const b=ev.target.closest("button"); if(!b)return;
  rangeDays=+b.dataset.days;
  document.querySelectorAll("#filters button").forEach(x=>x.setAttribute("aria-pressed",x===b));
  render();
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",render);
render();
</script>
</div></body></html>
"""

if __name__ == "__main__":
    main()
