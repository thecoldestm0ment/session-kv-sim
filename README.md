# session-kv-sim

English | [한국어](README.ko.md) | [简体中文](README.zh-CN.md)

**When an LLM agent comes back from a tool call, how much of its wait can a better KV-cache policy remove?**

This repository studies session-aware KV-cache orchestration in SGLang. It combines a CPU replay of 393 public Claude Code sessions with controlled GPU experiments on SGLang's Mooncake Direct Linker, where a small local control path starts the native restore before the request arrives, to study the timing and resource trade-offs of pre-arrival restoration.

![GPU evidence: E1 default-mode comparison, P4 competing-demand timeline and paired TTFT deltas](gpu-validation/figures/gpu-evidence.svg)

## GPU evidence

- **P3:** in three matched pairs, restoring the already observed prefix before arrival removed 2,048 logical tokens from the post-arrival path without changing the total load; paired median TTFT fell by 111.1 ms against arrival-time restoration in the same prefetch mode.
- **E1:** nine fresh runs, three matched triplets. Within prefetch mode, the hint reduced TTFT by a paired median of 122.6 ms (median 195.7 → 75.7 ms). Default layer-wise JIT, at 329.8 ms median, serves as the reference for this TCP-loopback, 0.6B setup; its 248.9 ms paired gap to the hint combines the mode change and the hint. [E1 results and verifier](gpu-validation/e1/README.md).
- **P4:** 54 runs across six scenarios reveal how capacity and competing reads affect the value of early restoration. In the competing-demand fixture, Always delayed returning A by 118–218 ms relative to JIT, combining read overlap and the experimental cancellation rule. With the same tight headroom, a correct hint saved TTFT when accepted.

These controlled experiments use RTX 3080, Qwen3-0.6B and external DRAM. Official physical SSD/Weka evaluation is the next step. [GPU methods, results and code](gpu-validation/README.md).

## CPU trace replay

**Simulation result:** assuming a 2-second pre-arrival notice, mean TTFT falls 9–16% with room in L1, but less than 2% with small L1. If scheduling ranks only the resident L1 KV, early-restored requests move ahead and p95 increases by up to 23%.

![One round trip of session A: the answer ends, A's KV is evicted from L1 while its tool runs, A returns and waits for space, the missing KV is read from L3, and the first token comes out](docs/img/overview.svg)

An agent gets an answer, runs a tool, and sends the next request, over and over. While the tool runs, other sessions can push its KV out of GPU memory (L1), and then the next request has to read it back from a remote store (L3). I built this to find out which policy is worth building first, before proposing session-aware KV management for SGLang.

<details>
<summary>New to these terms?</summary>

| Term | Meaning |
|---|---|
| KV cache | Results already computed for a prompt. Keeping them saves computing them again |
| L1, L3 | Where KV is kept: L1 is GPU memory, L3 is a store across the network |
| Prefill | Processing the new part of a prompt before the first token |
| TTFT | Time from the arrival of a request to its first token |
| p95 | 95% of requests get their first token within this time. It shows how slow the slow ones are |
| FCFS | First come, first served |
| LPM | Longest prefix match: serve the request with the longest cached prefix first. Plain LPM counts KV in L1, LPM (L1 and L3) counts both |
| LRU | Evict the session that has been idle the longest |
| Prefetch | Move KV from L3 to L1 before the next request arrives |
| Oracle | An imaginary policy that knows when the next request arrives. It serves as a reference |

</details>

## Quick start

You need Python 3.10 or later. The data extracted from the trace is included.

```bash
python experiments.py try lpm lpm+hint2 lpm+oracle --l1 3 --link 7
```

```text
L1 3M tokens, L3 7 GB/s, 32 agents
            mean TTFT  p95 TTFT
lpm             5.9 s    23.7 s
lpm+hint2       5.2 s    21.5 s
lpm+oracle      4.0 s    19.1 s
```

`--l1` is the size of L1 in million tokens and `--link` is the L3 speed in GB/s. Try `--l1 1.5` for a very different picture.

## CPU simulation findings

All results in this section are simulated and meant for comparing policies with each other. The baseline is LPM + LRU, with LPM counting KV in L1. It had a lower mean TTFT than FCFS + LRU in all 16 settings (four L1 sizes, two L3 speeds, two ways to read L3).

### 1. With a small L1, capacity comes first

The prompts of 32 agents add up to about 4.4M tokens on average. With an L1 of 1M tokens, even L3 reads that take almost no time only bring the mean TTFT from 111 s down to 91 s. Nearly all of the rest is waiting for L1 space and for a turn.

### 2. One slow read also delays the requests behind it

![If A's KV is only in L3, A's TTFT grows from 0.24 s to 4.94 s, and the TTFT of B, which came just after A, grows from 0.48 s to 5.18 s](docs/img/timeline.svg)

The server is held while A reads its KV, so B waits too, even though all of B's KV is in L1. The full runs show the same effect. With 3M tokens and 7 GB/s, a request stalls 0.68 s on its own read on average, but removing all L3 reads cuts the mean TTFT by 2.5 s.

### 3. Prefetching pays off once L1 has room

![Change in mean and p95 TTFT from prefetching, for three queue orders. With 3M tokens all three get faster. With 1M and 1.5M tokens the mean barely moves, and p95 gets slower only when LPM counts KV in L1 alone](docs/img/prefetch.svg)

- **With 3M tokens,** a notice 2 seconds before the next request cuts the mean TTFT by 9% to 16%, whichever order the queue uses. A 5-second notice cuts it by 20% (LPM, 7 GB/s). These are what-if runs: they assume that the agent side sends such a notice.
- **With 1M or 1.5M tokens,** the same prefetch moves the mean by less than 2%, while L3 reads grow by 2% to 25%. Much of the KV that arrives early is pushed out again before its request gets a turn.

### 4. The queue order decides whether prefetching hurts

LPM serves the request with the longest cached prefix first. In SGLang, [what counts as cached](https://github.com/sgl-project/sglang/blob/74f837ad3689fcee089470b3113fae33b60730c5/python/sglang/srt/managers/schedule_policies/planner.py#L487) depends on how Linker Mode reads L3: `layer_wise` loading counts KV in L1 and L3, and `prefetch` loading counts only what is already in GPU memory.

- **If only KV in L1 counts,** a prefetched session moves ahead in the queue and the others fall behind. With a small L1, p95 grows by up to 23%. At 1.5M tokens and 7 GB/s, the first request of a new session slows down from 144 s to 181 s on average.
- **If KV in L3 counts too, or with FCFS,** prefetching leaves the order alone, and p95 grows by 2% at most in all 16 settings.
- **Skipping prefetch while a request waits** also protects p95 and keeps about half of the gain (6% instead of 13% with LPM, 3M tokens, and 7 GB/s). [CacheScout](https://arxiv.org/abs/2608.14624) does something similar.

Runs with 12 session orders point the same way. With 3M tokens the mean fell in all 12, for every queue order. With 1M tokens and LPM over L1 only, p95 rose in all 12, by 20% to 25% on average.

Two other policies gained little in the mean. Predicting the next request from past gaps changed it by -5.0% to +0.6%. Admitting only the sessions that fit in L1 together beat the best existing setting in one of eight combinations of L1 size and L3 speed (3M, 7 GB/s: 5.8 → 5.1 s). At 25 GB/s with up to 2M tokens, that limit trades mean for tail: p95 fell by 21% to 44% and the mean rose by 12% to 19%.

<details>
<summary>Full result tables</summary>

**What removing L3 reads would save** (LPM + LRU)

| L1 | Link | Mean TTFT with LPM | Stalled on its own L3 read | Mean TTFT if L3 reads took no time |
|---:|---:|---:|---:|---:|
| 1M | 7 GB/s | 110.8 s | 2.23 s | 91.3 s (-18%) |
| 1M | 25 GB/s | 96.9 s | 0.68 s | 91.3 s (-6%) |
| 1.5M | 7 GB/s | 49.7 s | 1.92 s | 35.1 s (-29%) |
| 1.5M | 25 GB/s | 38.8 s | 0.67 s | 35.1 s (-10%) |
| 2M | 7 GB/s | 21.9 s | 1.52 s | 12.1 s (-45%) |
| 2M | 25 GB/s | 14.5 s | 0.55 s | 12.1 s (-17%) |
| 3M | 7 GB/s | 5.8 s | 0.68 s | 3.4 s (-42%) |
| 3M | 25 GB/s | 3.7 s | 0.18 s | 3.4 s (-9%) |

**Policies** (mean TTFT / p95 TTFT in seconds / late L3 reads; tight = 1.5M tokens, roomy = 3M)

| Policy | Tight L1, 7 GB/s | Tight L1, 25 GB/s | Roomy L1, 7 GB/s | Roomy L1, 25 GB/s |
|---|---:|---:|---:|---:|
| FCFS + LRU | 92.9 / 139 / 88% | 43.5 / 90 / 95% | 8.9 / 33 / 17% | 4.2 / 20 / 17% |
| FCFS + 2 s notice | 93.3 / 139 / 88% | 43.7 / 89 / 96% | 7.5 / 30 / 13% | 3.8 / 19 / 6% |
| LPM (L1 and L3) + LRU | 51.1 / 250 / 53% | 37.7 / 173 / 77% | 7.3 / 28 / 16% | 3.9 / 19 / 17% |
| LPM (L1 and L3) + 2 s notice | 50.6 / 249 / 52% | 37.1 / 171 / 73% | 6.2 / 25 / 12% | 3.5 / 18 / 6% |
| LPM (L1 and L3) + 2 s notice, only if no request waits | 50.6 / 232 / 53% | 37.6 / 168 / 76% | 6.6 / 27 / 14% | 3.7 / 19 / 10% |
| LPM + LRU | 49.7 / 220 / 43% | 38.8 / 149 / 62% | 5.8 / 23 / 15% | 3.7 / 18 / 16% |
| LPM + 2 s notice | 48.8 / 254 / 43% | 38.4 / 175 / 61% | 5.1 / 21 / 12% | 3.4 / 18 / 5% |
| LPM + 2 s notice, only if no request waits | 49.5 / 223 / 42% | 39.0 / 149 / 62% | 5.5 / 23 / 13% | 3.6 / 18 / 9% |
| LPM + gap prediction | 49.1 / 225 / 42% | 38.6 / 155 / 61% | 5.6 / 23 / 14% | 3.7 / 18 / 15% |
| LPM + session limit | 57.9 / 211 / 41% | 45.5 / 97 / 94% | 6.0 / 24 / 15% | 3.8 / 18 / 17% |
| LPM + next-arrival oracle | 47.6 / 274 / 42% | 37.7 / 206 / 58% | 3.8 / 19 / 3% | 3.3 / 18 / 3% |

- Late L3 reads are the share of reusable tokens that were missing from L1 when the request got its space.
- FCFS + LRU is a simplified version of SGLang's default settings. The two LPM rows stand for its longest-prefix-match scheduling with and without L3 in the count. LPM has the lower mean, but a higher p95 than FCFS when L1 is small.
- The oracle uses the next arrival for both eviction and prefetch.
- The tables and figures use L3 reads inside the forward pass. When L3 is read while the request waits, the 2-second notice changes the mean TTFT by -5% to +2% with 3M tokens, and p95 grows by up to 26% with LPM over L1 only. Those runs are also in `results/eval.json`.

</details>

## Mix your own policy

`try` also takes options instead of a policy name.

```bash
python experiments.py try lpm sched=lpm,prefetch=hint5,quiet=true --l1 2
```

| Option | Values |
|---|---|
| `sched` | `fcfs` in order of arrival<br>`lpm` longest prefix in L1 first<br>`lpm-all` longest prefix in L1 or L3 first |
| `evict` | `lru` longest idle first<br>`hazard` least likely to return soon first<br>`oracle` last to return first |
| `prefetch` | `none` off<br>`jit` predict from past gaps<br>`hint5` notice 5 seconds before arrival<br>`oracle` knows the arrival time |
| `quiet` | `true` skip prefetch while a request waits |

New policies go into [`kvsim.py`](kvsim.py): `score` decides what to evict, `pick` which request goes next, and `plan` when to prefetch.

## The model

| Part | Setting |
|---|---|
| Load | 32 agents at once. Each sends its next request a recorded gap after its last answer ends |
| L1 | One pool of 1M to 3M tokens. At 256 KiB per token (Qwen3-32B) that is 262 to 786 GB, or several GPUs |
| L3 | Keeps the KV of every finished request. Reads run at 7 or 25 GB/s |
| Compute | Prefill handles one request at a time at 8,000 tokens/s. Decode takes 25 ms per token |
| What policies see | Past events only. The next arrival goes only to the oracle and the notice, and the tests check this |

The speeds are assumptions. CPU memory (L2), a router that spreads sessions over workers, sub-agent requests, the cost of writing to L3, and interference between prefill and decode are outside the model.

<details>
<summary>How policies are compared, and detailed assumptions</summary>

- Every policy is measured on the same 19,820 requests from 266 sessions, averaged over three session orders. The other 127 sessions fill the system beforehand and keep it loaded until the last measured request.
- The session limit was tuned, and the rule for skipping prefetch was picked, on the 127 sessions. The 266 measured sessions were also used while developing an earlier version.
- Prefetched KV counts as present in L1 once its transfer has finished.
- In 10 settings with other compute speeds or shorter gaps, gap prediction stayed between -5.8% and +0.5% of LPM in mean TTFT.
- Prompts go up to 256K tokens. Only the KV size per token comes from Qwen3-32B, whose default context length is 40,960.
- Each session has its own KV, because the trace's block ids are local to a session.
- Gaps are capped at 600 seconds (675 requests), and requests that overlap the previous one get a gap of 0 (826 requests).
- When L1 is full of running requests, output beyond 4,096 tokens continues without L1 space (less than 3% of output tokens).
- The session limit applies to new sessions. Sessions already let in can keep growing.

</details>

## Reproduce the results

```bash
python -m unittest                                       # tests
python experiments.py run eval orders signal instant     # writes out/*.json
python experiments.py compare eval orders signal instant # checks every value against results/
python experiments.py table                              # the tables above
python figures.py                                        # the figures above
```

| File | Purpose |
|---|---|
| `kvsim.py` | The simulator and its policies |
| `experiments.py` | Settings, runs, comparison, tables |
| `figures.py` | Figures |
| `extract_turns.py` | Builds `data/turns.json` from the [Weka trace](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k) (569 MB) |
| `test_kvsim.py` | Hand-computed cases, token accounting, and a check that policies see only the past |

## Related work

- [Continuum](https://arxiv.org/abs/2511.02230) keeps KV on the GPU while a tool runs
- [CONCUR](https://arxiv.org/abs/2601.22705) adjusts how many agents run at once
- [CacheScout](https://arxiv.org/abs/2608.14624) prefetches KV for agents and pauses while requests wait

The policies here are simple versions of these ideas.

## License

[Apache License 2.0](LICENSE). [NOTICE](NOTICE) lists the source of the data and the changes made to it.
