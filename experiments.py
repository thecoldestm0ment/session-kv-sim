"""Run the experiments, compare a rerun with the stored results, print the README tables.

python experiments.py try lpm lpm+hint2   quick look at a few policies, one session order
python experiments.py run eval signal     write out/<name>.json
python experiments.py compare eval        out/<name>.json against results/<name>.json
python experiments.py tune                ranking of the session-limit settings
python experiments.py table               README tables from results/

A policy in "try" is a name from POLICIES or a list such as sched=lpm,prefetch=hint5.

Experiments: tune (session-limit settings, calibration sessions only), eval (main
result), signal (how early a notice must come), orders (12 session orders for the
smallest and the largest L1), instant (L3 reads take almost no time), sens (other speed assumptions).
"""
import argparse
import json
import math
import os
import sys
from multiprocessing import Pool

from kvsim import Hazard, Sim

HERE = os.path.dirname(os.path.abspath(__file__))
M = 1_000_000
CLIENTS = 32
SEEDS = 3
ENGINES = ("layer_wise", "queued")
SIZES = (1, 1.5, 2, 3)       # L1 in million tokens
SPEEDS = (7, 25)             # L3 link in GB/s
BASE = dict(evict="lru", prefetch="none")
LPM = dict(BASE, sched="lpm")
GAP = dict(evict="hazard", prefetch="jit", H=30, abstain=True)
ORACLE = dict(evict="oracle", prefetch="oracle")
GATE = (-.5, 600)            # best setting in "tune"

POLICIES = {
    "fcfs": BASE,
    "lpm": LPM,
    "lpm+gap": dict(GAP, sched="lpm"),
    "lpm+oracle": dict(ORACLE, sched="lpm"),
    "lpm+limit": dict(LPM, gate=GATE),
    "lpm+hint2": dict(LPM, prefetch="hint2"),
    "lpm+hint2+quiet": dict(LPM, prefetch="hint2", quiet=True),
    "lpm-all": dict(LPM, sched="lpm-all"),
    "lpm-all+hint2": dict(LPM, sched="lpm-all", prefetch="hint2"),
    "lpm-all+hint2+quiet": dict(LPM, sched="lpm-all", prefetch="hint2", quiet=True),
    "fcfs+hint2": dict(BASE, prefetch="hint2"),
}
LABELS = {
    "fcfs": "FCFS + LRU",
    "fcfs+hint2": "FCFS + 2 s notice",
    "lpm-all": "LPM (L1 and L3) + LRU",
    "lpm-all+hint2": "LPM (L1 and L3) + 2 s notice",
    "lpm-all+hint2+quiet": "LPM (L1 and L3) + 2 s notice, only if no request waits",
    "lpm": "LPM + LRU",
    "lpm+hint2": "LPM + 2 s notice",
    "lpm+hint2+quiet": "LPM + 2 s notice, only if no request waits",
    "lpm+gap": "LPM + gap prediction",
    "lpm+limit": "LPM + session limit",
    "lpm+oracle": "LPM + next-arrival oracle",
}


def configs(name):
    """List of simulator configurations for one experiment."""
    split, seeds = "ev", SEEDS
    if name == "tune":
        split, seeds = "cal", 2
        pol = {"lpm": LPM}
        for tau in (2, 8, 32, -.5, -1, -2):
            for hold in (120, 600):
                pol[f"tau={tau:g}, hold={hold}"] = dict(LPM, gate=(tau, hold))
        grid = [(e, l1, bw) for e in ENGINES for l1 in (1.5, 3) for bw in SPEEDS]
    elif name == "eval":
        pol = POLICIES
        grid = [(e, l1, bw) for e in ENGINES for l1 in SIZES for bw in SPEEDS]
    elif name == "signal":
        pol = {"lpm": LPM, "lpm+oracle_prefetch": dict(LPM, prefetch="oracle")}
        for lead in ("0.2", "0.5", "1", "2", "5"):
            pol["lpm+hint" + lead] = dict(LPM, prefetch="hint" + lead)
        grid = [("layer_wise", l1, bw) for l1 in (1.5, 3) for bw in SPEEDS]
    elif name == "orders":
        seeds = 12
        pol = {n + p: POLICIES[n + p] for n in ("fcfs", "lpm", "lpm-all") for p in ("", "+hint2")}
        grid = [("layer_wise", l1, bw) for l1 in (SIZES[0], SIZES[-1]) for bw in SPEEDS]
    elif name == "instant":
        pol = {n: POLICIES[n] for n in ("fcfs", "lpm", "lpm-all")}
        grid = [("layer_wise", l1, 10**6) for l1 in SIZES]
    elif name == "sens":
        var = {"tpot/2": dict(tpot=.0125), "tpot*2": dict(tpot=.05), "prefill/4": dict(prefill=2000.),
               "prefill*4": dict(prefill=32000.), "gapcap60": dict(gapcap=60.)}
        pol = {f"{v}|{n}": dict(POLICIES[n], **x) for v, x in var.items()
               for n in ("fcfs", "lpm", "lpm+gap", "lpm+oracle", "lpm+limit")}
        grid = [("layer_wise", l1, 7) for l1 in (1.5, 3)]
    else:
        raise ValueError(name)
    return [dict(p, name=n, engine=e, l1=int(l1 * M), bw=bw, n=CLIENTS, seed=s, split=split)
            for e, l1, bw in grid for s in range(seeds) for n, p in pol.items()]


DATA = None


def init():
    global DATA
    with open(os.path.join(HERE, "data", "turns.json"), encoding="utf-8") as f:
        d = json.load(f)
    DATA = Hazard(d["calibration"]), d["calibration"], d["evaluation"]


def job(cfg):
    """Calibration sessions also serve as the unreported background load."""
    hazard, cal, ev = DATA
    return dict(cfg=cfg, res=Sim(ev if cfg["split"] == "ev" else cal, cal, hazard, cfg).run())


def read(folder, name):
    with open(os.path.join(HERE, folder, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def cell(cfg):
    return cfg["engine"], cfg["l1"] / M, cfg["bw"], cfg["name"]


def grouped(rows):
    """{(engine, L1 in M tokens, bandwidth, policy): one result per session order}"""
    groups = {}
    for r in rows:
        groups.setdefault(cell(r["cfg"]), []).append(r["res"])
    return groups


def means(rows):
    return {k: {m: sum(x[m] for x in v) / len(v) for m in v[0]} for k, v in grouped(rows).items()}


def run(name, jobs):
    with Pool(jobs, init) as pool:
        rows = pool.map(job, configs(name), chunksize=1)
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    with open(os.path.join(HERE, "out", name + ".json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(rows, f, indent=1)
    for (e, l1, bw, n), r in means(rows).items():
        print(f"{e:10s} L1={l1:3.1f}M {bw:2d}GB/s {n:22s} TTFT mean {r['ttft_mean']:6.1f} p50 {r['ttft_p50']:6.1f}"
              f" p95 {r['ttft_p95']:6.0f} s | late {100 * r['late_share']:5.1f}% | stall {r['stall_mean']:5.2f} s"
              f" | {r['output_tokens_per_s']:6.0f} tok/s")


def parse(text):
    """A policy by name, or built from "key=value,key=value" (keys: see kvsim.py)."""
    if text in POLICIES:
        return POLICIES[text]
    allowed = {"sched": ("fcfs", "lpm", "lpm-all"), "evict": ("lru", "hazard", "oracle"), "quiet": ("true", "false"),
               "prefetch": ("none", "jit", "oracle")}
    policy = dict(BASE, H=30)
    for part in text.split(","):
        k, _, v = part.partition("=")
        hint = k == "prefetch" and v.startswith("hint") and v[4:].replace(".", "", 1).isdigit()
        if not hint and v not in allowed.get(k, ()):
            sys.exit(f"unknown policy or option: {part}\nnames: {', '.join(POLICIES)}\noptions: "
                     + "; ".join(f"{a}={'|'.join(b)}" for a, b in allowed.items()) + "; prefetch=hint<seconds>")
        policy[k] = v == "true" if v in ("true", "false") else v
    return policy


def quick(names, l1, bw, jobs):
    """One session order only. The README reports averages over three."""
    cfgs = [dict(parse(n), name=n, engine="layer_wise", l1=int(l1 * M), bw=bw, n=CLIENTS, seed=0, split="ev")
            for n in names]
    with Pool(min(jobs, len(cfgs)), init) as pool:
        rows = pool.map(job, cfgs, chunksize=1)
    width = max(map(len, names))
    print(f"L1 {l1:g}M tokens, L3 {bw:g} GB/s, {CLIENTS} agents\n{'':{width}}  mean TTFT  p95 TTFT")
    for n, r in zip(names, rows):
        print(f"{n:{width}}  {r['res']['ttft_mean']:7.1f} s {r['res']['ttft_p95']:7.1f} s")


def compare(name):
    """Every configuration and every metric must match the stored run."""
    bad, sides = [], []
    for folder in ("out", "results"):
        rows = read(folder, name)
        side = {json.dumps(r["cfg"], sort_keys=True): r["res"] for r in rows}
        if len(side) != len(rows):
            bad.append(f"{folder}: duplicate configurations")
        sides.append(side)
    new, old = sides
    if new.keys() != old.keys():
        bad.append("different set of configurations")
    for k in new.keys() & old.keys():
        if new[k].keys() != old[k].keys():
            bad.append(f"{k}: different metrics")
        for m in new[k].keys() & old[k].keys():
            if not math.isclose(old[k][m], new[k][m], rel_tol=1e-9, abs_tol=1e-12):
                bad.append(f"{k}: {m} {old[k][m]} -> {new[k][m]}")
    print(f"{name}: {len(old)} stored runs, {len(bad)} differences")
    print("\n".join(bad[:20]))
    return not bad


def tune_ranking():
    """Selection rule, fixed in advance: lowest mean TTFT relative to LPM, averaged
    geometrically over the calibration cells."""
    m = means(read("results", "tune"))
    cells = sorted({k[:3] for k in m})
    ratio = lambda n: math.exp(sum(math.log(m[c + (n,)]["ttft_mean"] / m[c + ("lpm",)]["ttft_mean"])
                                   for c in cells) / len(cells))
    return sorted((ratio(n), n) for n in {k[3] for k in m})


def table(engine="layer_wise"):
    m = means(read("results", "eval"))
    out = ["| Policy | Tight L1, 7 GB/s | Tight L1, 25 GB/s | Roomy L1, 7 GB/s | Roomy L1, 25 GB/s |",
           "|---|---:|---:|---:|---:|"]
    for name, label in LABELS.items():
        cells = []
        for l1, bw in ((1.5, 7), (1.5, 25), (3, 7), (3, 25)):
            r = m[engine, l1, bw, name]
            cells.append(f"{r['ttft_mean']:.1f} / {r['ttft_p95']:.0f} / {100 * r['late_share']:.0f}%")
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    return out


def headroom_table():
    """How much of the TTFT could any L3 policy remove? LPM, layer_wise."""
    m, z = means(read("results", "eval")), means(read("results", "instant"))
    out = ["| L1 | Link | Mean TTFT with LPM | Stalled on its own L3 read | Mean TTFT if L3 reads took no time |",
           "|---:|---:|---:|---:|---:|"]
    for l1 in SIZES:
        for bw in SPEEDS:
            r, t0 = m["layer_wise", l1, bw, "lpm"], z["layer_wise", l1, 10**6, "lpm"]["ttft_mean"]
            out.append(f"| {l1:g}M | {bw} GB/s | {r['ttft_mean']:.1f} s | {r['stall_mean']:.2f} s"
                       f" | {t0:.1f} s ({100 * (t0 / r['ttft_mean'] - 1):.0f}%) |")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("try", "run", "compare", "tune", "table"))
    ap.add_argument("names", nargs="*", metavar="name", help="policies for try, experiments for run and compare")
    ap.add_argument("--l1", type=float, default=3, help="try: L1 size in million tokens")
    ap.add_argument("--link", type=float, default=7, help="try: L3 link in GB/s")
    ap.add_argument("--jobs", type=int, default=min(12, os.cpu_count() or 1))
    a = ap.parse_args()
    if a.action == "try":
        quick(a.names or list(POLICIES), a.l1, a.link, a.jobs)
    elif a.action == "table":
        print("\n".join(table() + [""] + headroom_table()))
    elif a.action == "tune":
        print("\n".join(f"{r:.3f}  {n}" for r, n in tune_ranking()))
    elif a.action == "run":
        for n in a.names:
            run(n, a.jobs)
    else:
        sys.exit(0 if all([compare(n) for n in a.names]) else 1)
