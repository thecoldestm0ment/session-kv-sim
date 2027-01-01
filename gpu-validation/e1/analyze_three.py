import csv, json, statistics, hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
def readj(p): return json.loads(p.read_text())
def rows(p): return [json.loads(x) for x in p.read_text().splitlines() if x]
def metrics(p):
 return sum(float(x.split()[-1]) for x in p.read_text().splitlines() if x.startswith("sglang:linker_load_tokens_total{") or x.startswith("sglang:linker_load_tokens_total "))
def write(name, data):
 if data:
  with (root/name).open("w",newline="") as f:
   w=csv.DictWriter(f, fieldnames=list(data[0]));w.writeheader();w.writerows(data)
def sse(p,req):
 a=(p/(req["stage"]+".sse")).read_text().splitlines()
 assert "data: [DONE]" in a
 z=[json.loads(x[5:]) for x in a if x.startswith("data:") and x[5:].strip()!="[DONE]"][-1]
 assert z["output_ids"]==req["output"]
 assert z["meta_info"].get("cached_tokens_details")==req["meta"].get("cached_tokens_details")
 assert abs((req["first_ns"]-req["start_ns"])/1e6-req["ttft_ms"])<1e-6
runs={}
ind=[]
for rst in sorted((root/"runs").glob("*/fixed-result.json")):
 p=rst.parent; x=readj(rst); config=readj(p/"config.json"); mode=config["load_mode"]
 arm="layer_jit" if mode=="layer_wise" else "prefetch_hint" if x["policy"]=="hint" else "prefetch_jit"
 seed=x["seed"]; req=x["return_req"]; q=rows(p/"requests.jsonl")
 for item in q:sse(p,item)
 assert len(q)==10
 b,m,a=[metrics(p/f"measure_{part}.prom") for part in ("before","prearrival","after")]
 assert m-b==x["prearrival_delta"] and a-m==x["arrival_delta"]
 d=req["meta"].get("cached_tokens_details") or {}
 warm=x["warm_return"]["meta"].get("cached_tokens_details")
 timing=x["prearrival_check_precedes"] and abs(x["arrival_offset_ms"]-500)<10
 correctness=req["output"]==x["warm_return"]["output"] and warm==dict(device=0,host=0,storage=2048)
 ready=None
 if arm=="prefetch_hint" and x["verdict"]=="positive":
  ev=rows(p/"control/events.jsonl")
  before=next(e for e in ev if e["event"]=="hint_received" and e["ticket_id"]==1)
  actual=next(e for e in ev if e["event"]=="native_ready" and e["ticket_id"]==1)
  arrival=next(e for e in ev if e["event"]=="demand_arrival" and e["ticket_id"]==1)
  known=readj(p/"prior_observation.json")
  assert before["known_hash"]==hashlib.sha256(json.dumps(known["prior_ids"][:2048]).encode()).hexdigest()
  assert known["completed_before_hint_ns"]<before["monotonic_ns"]<actual["monotonic_ns"]<req["start_ns"]<arrival["monotonic_ns"]
  assert arrival["match"] and arrival["verdict"]=="ready_match" and actual["matched_device_tokens"]==actual["loaded_tokens"]==2048
  server=(p/"server.log").read_text(); post=server[server.index("rid=__p3hint_1"):]
  assert not any(k in post[:post.index("POST /generate")] for k in ("Prefill batch","Decode batch"))
  ready=(req["start_ns"]-actual["monotonic_ns"])/1e6
  hit_ok=m-b==2048 and a-m==0 and d.get("device")==2048 and d.get("storage",0)==0
 else:
  hit_ok=x["verdict"]=="baseline" and m-b==0 and a-m==2048 and d==dict(device=0,host=0,storage=2048)
 valid=bool(timing and correctness and hit_ok and (arm!="prefetch_hint" or ready is not None))
 r=dict(seed=seed,arm=arm,load_mode=mode,valid=valid,verdict=x["verdict"],pre_free=x["state_before"]["free"],offset_ms=x["arrival_offset_ms"],ttft_ms=req["ttft_ms"],prearrival_logical_tokens=m-b,arrival_logical_tokens=a-m,total_logical_tokens=a-b,device=d.get("device",0),storage=d.get("storage",0),ready_lead_ms=ready,prefetch_wait_ms=(req["meta"]["storage_prefetch_wait"]*1000 if req["meta"].get("storage_prefetch_wait") is not None else None),prompt_hash=req["prompt_hash"],output=req["output"][0])
 manifest=[(z["stage"],z["prompt_hash"],z["output"]) for z in q]
 assert (seed,arm) not in runs
 runs[seed,arm]=(r,manifest);ind.append(r)
write("three-individual.csv",ind)
out=[]
for seed in range(3):
 arms=["layer_jit","prefetch_jit","prefetch_hint"]
 if not all((seed,a) in runs for a in arms):continue
 (l,lm),(j,jm),(h,hm)=[runs[seed,a] for a in arms]
 same=lm==jm==hm and l["pre_free"]==j["pre_free"]==h["pre_free"]
 valid=bool(same and all(x["valid"] for x in (l,j,h)))
 out.append(dict(seed=seed,valid=valid,matched=same,layer_jit_ms=l["ttft_ms"],prefetch_jit_ms=j["ttft_ms"],prefetch_hint_ms=h["ttft_ms"],layer_minus_prefetch_jit_ms=l["ttft_ms"]-j["ttft_ms"],layer_minus_hint_ms=l["ttft_ms"]-h["ttft_ms"],prefetch_jit_minus_hint_ms=j["ttft_ms"]-h["ttft_ms"],layer_after_tokens=l["arrival_logical_tokens"],prefetch_jit_after_tokens=j["arrival_logical_tokens"],hint_after_tokens=h["arrival_logical_tokens"],free_slots=l["pre_free"]))
write("three-pairs.csv",out)
print("verified individual",sum(r["valid"] for r in ind),"/",len(ind),"matched valid triplets",sum(r["valid"] for r in out),"/",len(out))
for r in out:print(r)
if len(out)==3 and all(r["valid"] for r in out):
 for metric in ("layer_minus_prefetch_jit_ms","layer_minus_hint_ms","prefetch_jit_minus_hint_ms"):
  vals=[r[metric] for r in out]; print(metric, "median",statistics.median(vals),"range",min(vals),max(vals))
else: print("INCOMPLETE OR INVALID: no aggregate claim")
