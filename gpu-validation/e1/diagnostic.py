import json,csv
from pathlib import Path
root=Path(__file__).resolve().parent
def sample(p,name):
 values=[float(x.split()[-1]) for x in p.read_text().splitlines() if x.startswith(name+"{") or x.startswith(name+" ")]
 return sum(values) if values else None
def delta(p,name):
 a=sample(p/"measure_prearrival.prom",name);b=sample(p/"measure_after.prom",name)
 return (b-(a or 0))*1000 if b is not None else None
rows=[]
for f in sorted((root/"runs").glob("*/fixed-result.json")):
 p=f.parent;x=json.loads(f.read_text());m=x["return_req"]["meta"]
 cfg=json.loads((p/"config.json").read_text())
 rows.append(dict(seed=x["seed"],policy=x["policy"],mode=cfg["load_mode"],ttft_ms=x["return_req"]["ttft_ms"],prefill_ms=m.get("prefill_latency",0)*1000 if m.get("prefill_latency") is not None else None,prefetch_wait_ms=m.get("storage_prefetch_wait",0)*1000 if m.get("storage_prefetch_wait") is not None else None,forward_wait_delta_ms=delta(p,"sglang:linker_forward_wait_seconds_sum"),finish_wait_delta_ms=delta(p,"sglang:linker_finish_wait_seconds_sum")))
if rows:
 with (root/"diagnostic.csv").open("w",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 for r in rows:print(r)
