# Real SGLang GPU pilot: pre-arrival KV restoration

[简体中文](README.zh-CN.md)

This directory supplements the CPU trace simulator with a **functional, controlled GPU pilot**. It is not a completed competition submission or official Weka/SSD benchmark.

## What we tested
- RTX 3080 (10 GiB GDDR6X), Qwen3-0.6B BF16, SGLang commit `74f837ad3689fcee089470b3113fae33b60730c5`, Mooncake transfer engine 0.3.14, single rank, 8,192 KV slots, page size 64. External storage: **DRAM**, TCP loopback, not physical SSD.
- P3: a locally authenticated management hint carrying the **already observed prefix** invokes the native Linker restore path. The real inference request arrives independently 500 ms later. No future input or arrival time is passed to the policy.
- P4: 54 fresh-server runs / 18 matched three-arm comparisons across six scenarios and three seeds. Compare JIT, Always (common safety gate), and Selective (additional fixed 1,088-slot margin plus previous restore/recompute cost).

## Measured results
P3: three pairs, both using Linker `load_mode=prefetch` and `prefetch_policy=wait_complete`, same input and output, 2,048 logical loaded tokens in both arms. After-arrival load: 2,048 → 0; median paired TTFT reduction 111.1 ms (97.6–113.4 ms). This is a timing shift, not a reduction in total physical reads. P3 did not include the default `layer_wise` load mode; see the separate [E1 follow-up](e1/README.md) for that comparison.

![P3 timeline](p3/P3-fixed-timeline.svg)

P4: matched median TTFT by policy (ms). The last two columns in p4/summary.csv use paired differences, not differences of medians.

| Scenario | JIT | Always | Selective |
|---|---:|---:|---:|
| Wide, correct 2K hint (A) | 189.3 | 86.0 | 83.4 |
| Tight, correct 2K hint (A) | 189.9 | 89.0 | 221.0 |
| Wide, wrong 2K hint (C) | 221.0 | 245.4 | 254.6 |
| Tight, wrong 2K hint (C) | 253.1 | 241.8 | 225.1 |
| Tight, competing demand (B) | 178.6 | 229.2 | 123.4 |
| Tight, returning demand (A) | 149.7 | 289.6 | 209.3 |
| Wide, correct 1K hint (A) | 114.9 | 77.1 | 122.5 |

![P4 policy comparison](p4/P4-three-policy.svg)

In the competing-demand scenario, B was scheduled 30 ms after the hint and A at 65 ms. Always issued a 2,048-token hint, then the experimental demand-priority rule requested cancellation when B arrived. It did not publish the hint, and A had to restore its prefix on demand. A's TTFT was 118–218 ms higher than JIT across all three matched seeds (paired median 139.9 ms). In-flight reads are not guaranteed to stop immediately; this result combines the native path's cancellation constraint and our overlay's cancellation rule. It does not isolate physical I/O contention or quantify canceled bytes.

The fixed gate avoids 2,048 unused logical tokens in the tight wrong-hint case, but sacrifices a useful restore in the tight correct-hint case (132.0 ms median paired cost relative to Always). A restore/recompute break-even estimate after arrival does not determine the benefit of restoring before arrival; the wide 1K correct-hint case exposes this distinction. The historical 1K/2K restore-cost estimates in the gate come from a separate preliminary measurement, whose raw runs are not included here. Same-action TTFT variation was 40.1 ms median absolute paired difference, so small differences are not interpreted as policy effects.

## E1: default-mode comparison (2027-01-02)

Nine fresh GPU runs (three matched triplets) compared layer-wise JIT, prefetch JIT and prefetch + hint. Median TTFT: 329.8 / 195.7 / 75.7 ms. Median paired reduction: 248.9 ms against layer-wise JIT (mode + hint), 122.6 ms against prefetch JIT (same mode). Both JIT arms loaded 2,048 logical tokens after arrival; hint moved those reads before arrival. [E1 details and offline verification](e1/README.md).

## Files and reproducibility
- `p3/overlay/`, `p4/overlay/`: experimental local-only scheduler bridge. It reuses native Linker restoration; it is not a production RPC interface.
- `p3/fixed.py`, `p4/p4.py`, `p4/p4_fixture2.py`: synthetic request generation and measurements.
- `p3/fixed-individual.csv`, `p3/fixed-pairs.csv`, `p4/runs.csv`, `p4/individual.csv`, `p4/triples.csv`, `p4/summary.csv`: recorded paired evidence and derived data. The private raw logs are intentionally not part of this public subset; stage-specific `analyze.py` scripts require those logs, while `verify_csv.py` runs on the released CSVs.
- `verify_csv.py`: recompute and compare the stored statistical summaries offline.
- `summary_figure.py`: regenerate the root README GPU evidence figure (EN/KO/ZH) from the E1 and P4 released CSVs with standard-library Python.
- `p3/test_policy.py`: 9 state-machine tests; run from p3/ with `python -m unittest -v test_policy`.
- `p3/run_fixed.sh` and `p4/run.sh`, `run_fixture2.sh` are the experimental runner templates, adapted only for local model/cache and disk-guard paths. They need the pinned GPU environment before use. The original launch configuration expects .venv and optional local dependency directories under gpu-validation/. No model weights or patched SGLang checkout are included. Prepare a compatible CUDA/PyTorch/SGLang/Mooncake installation, set MODEL_PATH to a local Qwen3-0.6B snapshot and activate the environment. Initialize a fresh runs/ directory within the corresponding stage. The detailed P3/P4 reports and P3 method notes are in Korean; the English and Chinese READMEs summarize the evidence. See `p3/METHOD.md`, `p4/PREREG.md` and the shell scripts for exact arguments. The P4 stress fixture uses run_fixture2.sh instead of run.sh; all arms use the same fixture. Do not overwrite recorded evidence during experiments.
- The P3/P4 results were GPU measured; their publication checks included offline CSV recomputation, 9 policy unit tests and syntax checks. E1 is a distinct GPU follow-up with its own offline verifier.

## Research direction
Estimate the expected marginal demand-path wait saved using only observed session events and past return intervals, under capacity and demand-priority constraints. Separate physical I/O stalls from scheduling-rank effects and consider the externality imposed on other requests. Compare keep / demote / prefetch on the official task branch, physical SSD and closed-loop Weka workload. No general advantage of the proposed policy, real SSD read reduction, production integration, or official throughput/p95 improvement has been established.

Upstream: SGLang and Mooncake are referenced, not bundled; their respective licenses apply. This pilot adds research tooling around the pinned upstream. 

