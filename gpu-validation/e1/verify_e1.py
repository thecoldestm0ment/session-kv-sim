"""Verify released CSVs; this is an offline data check, not a GPU rerun."""
import csv, statistics, math
from pathlib import Path
p=Path(__file__).resolve().parent
def read(n):
    with (p/n).open(newline="") as f:return list(csv.DictReader(f))
def eq(a,b): assert math.isclose(float(a),float(b),abs_tol=1e-6)
rows=read("three-individual.csv"); pairs=read("three-pairs.csv"); diag=read("diagnostic.csv")
assert len(rows)==len(diag)==9 and len(pairs)==3
arms=["layer_jit","prefetch_jit","prefetch_hint"]
by={(int(r["seed"]),r["arm"]):r for r in rows}
assert len(by)==9
for pair in pairs:
    seed=int(pair["seed"]); l,j,h=[by[seed,a] for a in arms]
    assert pair["valid"]==pair["matched"]=="True"
    assert all(r["valid"]=="True" and abs(float(r["offset_ms"])-500)<10 for r in (l,j,h))
    assert len({(r["pre_free"],r["prompt_hash"],r["output"]) for r in (l,j,h)})==1
    assert [r["load_mode"] for r in (l,j,h)]==["layer_wise","prefetch","prefetch"]
    assert all(float(r["total_logical_tokens"])==2048 for r in (l,j,h))
    assert [float(r["prearrival_logical_tokens"]) for r in (l,j,h)]==[0,0,2048]
    assert [float(r["arrival_logical_tokens"]) for r in (l,j,h)]==[2048,2048,0]
    assert float(h["ready_lead_ms"])>0 and int(h["device"])==2048
    for arm,r in zip(arms,(l,j,h)):eq(pair[arm+"_ms"],r["ttft_ms"])
    a,b,c=(float(r["ttft_ms"]) for r in (l,j,h))
    for k,v in [("layer_minus_prefetch_jit_ms",a-b),("layer_minus_hint_ms",a-c),("prefetch_jit_minus_hint_ms",b-c)]:eq(pair[k],v)
    for r,mode,policy in ((l,"layer_wise","baseline"),(j,"prefetch","baseline"),(h,"prefetch","hint")):
        d=next(x for x in diag if int(x["seed"])==seed and x["mode"]==mode and x["policy"]==policy)
        eq(d["ttft_ms"],r["ttft_ms"])
        if mode=="layer_wise":assert float(d["forward_wait_delta_ms"])>0
        else:assert d["forward_wait_delta_ms"]==""
for k in ("layer_jit_ms","prefetch_jit_ms","prefetch_hint_ms","layer_minus_hint_ms","prefetch_jit_minus_hint_ms"):
    print(k,round(statistics.median(float(r[k]) for r in pairs),1))
print("Verified 9 recorded runs and 3 matched triplets.")
