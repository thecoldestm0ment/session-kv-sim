# E1: comparison against the default layer-wise mode (2027-01-02)

[简体中文](README.zh-CN.md)

We added the default `layer_wise` mode to the P3 fixed-arrival experiment. At pinned SGLang commit `74f837ad3689fcee089470b3113fae33b60730c5`, `UnifiedCacheLinkerWrapper.prefetch()` returns immediately unless load_mode is `prefetch`. Thus this experiment has three arms, not a purported native layer-wise hint arm.

RTX 3080 10 GiB, Qwen3-0.6B BF16, Mooncake 0.3.14, local external DRAM (TCP loopback), TP1, 8,192 slots, page size 64; 2,048 reusable KV tokens and independent 500 ms target arrival. Each run uses a fresh server and store. The three modes are balanced in run order across seeds.

| Seed | layer_wise JIT (ms) | prefetch JIT (ms) | prefetch + hint (ms) |
|---:|---:|---:|---:|
| 0 | 508.9 | 195.7 | 73.1 |
| 1 | 329.8 | 184.3 | 80.9 |
| 2 | 320.7 | 236.4 | 75.7 |
| Median | 329.8 | 195.7 | 75.7 |

All nine runs and all three matched triplets passed input, output, initial slot, SSE, counter and readiness checks. The **median paired TTFT reduction** was 248.9 ms versus layer-wise JIT (245.0–435.7 ms) and 122.6 ms versus prefetch JIT (103.4–160.7 ms). The former combines a mode change and a hint; the latter isolates the hint within the prefetch mode. The prefetch JIT mode itself was 145.5 ms faster than layer-wise JIT by median paired difference in this fixture. Both JIT arms loaded 2,048 logical tokens after arrival; the hint arm loaded 2,048 before arrival and zero after. Total logical load was unchanged.

The layer-wise forward-wait counter increased by 444.3, 256.7 and 258.9 ms. In prefetch JIT, request-level storage-prefetch wait was 114.2, 94.2 and 115.6 ms. These metrics cover different intervals; they cannot be directly added or interpreted as physical SSD latency.

## Reproduction and verification

- `three-individual.csv`, `three-pairs.csv`, `diagnostic.csv`: recorded results and diagnostics.
- `python verify_e1.py`: offline recomputation and verification of published rows and paired statistics.
- `PLAN.md`, `fixed.py`, `run_fixed.sh`: fixture, client and runner (local environment paths generalized). Reuses the native bridge in `../p3/overlay`. Requires the pinned GPU/software environment from the parent README, with compatible .venv and dependencies; set MODEL_PATH to a local model snapshot, HF_HOME if needed, DISK_GUARD_PATH to the disk to guard. In a separate work copy, run for each row of the plan with `bash run_fixed.sh baseline 0 1 layer` (layer JIT), `bash run_fixed.sh baseline 0 2 dram` (prefetch JIT), or `bash run_fixed.sh hint 0 3 dram` (prefetch hint), adjusting seed and unique port index. The template refuses an existing run directory. No model or source checkout bundled; do not overwrite the recorded CSVs.
- `analyze_three.py`, `diagnostic.py`: raw-log analysis scripts, require the original run directories, which are not published. The raw data verification was executed at measurement time; the release verifier uses the selected CSVs.

This is a controlled DRAM-backed microbenchmark, not an official AgentX Weka, SSD, production throughput or tail-latency evaluation. It does not establish that layer-wise loading is worse generally, and does not validate a final session-selection policy.
