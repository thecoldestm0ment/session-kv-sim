# session-kv-sim

[English](README.md) | [한국어](README.ko.md) | 简体中文

**LLM agent 调用完工具回来时，只靠改进 KV cache 策略，能省下多少等待时间？**

本仓库研究 SGLang 中的会话感知 KV Cache 编排。结合 393 个公开 Claude Code 会话的 CPU trace 回放，以及在 SGLang Mooncake Direct Linker 上的受控 GPU 实验（通过本地控制路径，在请求到达前启动原生恢复），分析会话返回时机与资源竞争对提前恢复收益的影响。

![GPU 实测：E1 默认模式对照、P4 竞争请求时序及 TTFT 配对差值](gpu-validation/figures/gpu-evidence.zh-CN.svg)

## GPU 实测证据

- **P3：** 三组配对实验在请求到达前恢复已观测的前缀。到达后的逻辑恢复量由 2048 降至 0，总恢复量不变；与同一 prefetch 模式下的到达后恢复相比，TTFT 配对降幅中位数为 111.1ms。
- **E1：** 新增 9 次运行（3 组匹配对照）。在同一 prefetch 模式下，提前恢复使 TTFT 的配对降幅中位数达到 122.6ms（中位数 195.7 → 75.7ms）。默认 layer_wise JIT（中位数 329.8ms）是本机 TCP 回环、0.6B 环境下的参考值，它与提前恢复的配对差 248.9ms 同时包含模式变化和提示的效果。[E1 结果与校验](gpu-validation/e1/README.zh-CN.md)。
- **P4：** 六种场景共 54 次运行。在竞争请求场景中，Always 的续轮 A 的 TTFT 比 JIT 高 118–218ms，涉及读取重叠和实验中的取消规则。在相同显存压力下，正确提示被接受时，续轮 TTFT 可以缩短。

这些受控实验采用 RTX 3080、Qwen3-0.6B 和外部 DRAM；下一步计划使用官方物理 SSD/Weka 环境验证。[GPU 实验方法、结果与代码](gpu-validation/README.zh-CN.md)。

## CPU trace 回放

**模拟结果：** 假设可提前 2 秒收到返回提示，L1 充足时平均 TTFT 缩短 9%–16%，L1 较小时降幅不足 2%。如果只按 L1 中的 KV 排序，提前恢复的会话会排到前面，p95 最多增加 23%。

![会话 A 的一次往返：回答结束后，A 运行工具期间它的 KV 被挤出 L1；A 返回后先等待空间，再从 L3 读取缺失的 KV，最后输出首个 token](docs/img/overview.zh-CN.svg)

agent 不断重复同样的过程：收到回答，运行工具，再发出下一个请求。工具运行期间，它留在 GPU 显存（L1）里的 KV 可能被其他会话挤出去，这时下一个请求就要从远端存储（L3）重新读取。我打算为 SGLang 提出会话级的 KV 管理方案，所以先做了这个模拟器，看看哪种策略最值得动手实现。

<details>
<summary>不熟悉这些术语？</summary>

| 术语 | 含义 |
|---|---|
| KV cache | 注意力层为已处理的 token 保存的键和值。保留下来就能复用，省去重新计算 |
| L1、L3 | 存放 KV 的位置。L1 是 GPU 显存，L3 是网络另一端的存储 |
| prefill | 输出首个 token 之前，处理 prompt 新增部分的阶段 |
| TTFT | 首 token 延迟：从请求到达到输出首个 token 所用的时间 |
| p95 | 95% 的请求能在这个时间内拿到首个 token，用来看慢请求有多慢 |
| FCFS | 先来先服务 |
| LPM | 最长前缀匹配：优先处理已缓存前缀最长的请求。单写 LPM 时只计 L1，LPM（L1+L3）两者都计 |
| LRU | 优先淘汰闲置最久的会话 |
| 预取（prefetch） | 在下一个请求到达之前，把 KV 从 L3 搬到 L1 |
| oracle | 假想的策略，事先知道下一个请求何时到达，用作参照 |

</details>

## 快速开始

需要 Python 3.10 或更高版本。从 trace 中提取的数据已经包含在仓库里。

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

`--l1` 是 L1 容量（百万 token），`--link` 是 L3 速度（GB/s）。换成 `--l1 1.5`，结果会很不一样。

## CPU 模拟实验结果

本节所有时间都是模拟值，用来比较不同策略。基准是只计 L1 的 LPM + LRU：在全部 16 种设置（4 种 L1 容量、2 种 L3 速度、2 种读取方式）下，它的平均 TTFT 都低于 FCFS + LRU。

### 1. L1 较小时，首先是容量问题

32 个 agent 的 prompt 加起来平均约 4.4M token。L1 只有 1M token 时，即使假设 L3 读取几乎不花时间，平均 TTFT 也只从 111 秒降到 91 秒。剩下的几乎都是在等 L1 空间和处理轮次。

### 2. 一次慢速读取也会拖慢后面的请求

![如果 A 的 KV 只在 L3 中，A 的 TTFT 会从 0.24 秒增加到 4.94 秒，紧随其后的 B 会从 0.48 秒增加到 5.18 秒](docs/img/timeline.zh-CN.svg)

A 读取 KV 时会占住服务器，所以 B 的 KV 虽然都在 L1 里，也得一起等。完整实验中也能看到同样的现象：L1 为 3M token、速度为 7 GB/s 时，请求因自己的读取平均只停顿 0.68 秒，但去掉所有 L3 读取后，平均 TTFT 会缩短 2.5 秒。

### 3. L1 有余量时，预取才见效

![三种处理顺序下，打开预取后平均 TTFT 和 p95 TTFT 的变化。L1 为 3M token 时，三种顺序都更快；为 1M 和 1.5M 时，平均值几乎不变，只有在 LPM 只计 L1 时 p95 变慢](docs/img/prefetch.zh-CN.svg)

- **L1 为 3M token 时**，提前 2 秒收到下一个请求的提示，三种处理顺序下平均 TTFT 都缩短 9% 到 16%。提前 5 秒则缩短 20%（LPM，7 GB/s）。这是一个假设性实验，前提是 agent 一侧会发出这样的提示。
- **L1 为 1M 或 1.5M token 时**，同样的预取让平均值变化不到 2%，L3 读取量却增加 2% 到 25%。提前读进来的 KV，有很大一部分在轮到该请求之前又被挤了出去。

### 4. 预取会不会拖慢其他请求，取决于处理顺序

LPM 优先处理已缓存前缀最长的请求。在 SGLang 中，[哪些 KV 算作已缓存](https://github.com/sgl-project/sglang/blob/74f837ad3689fcee089470b3113fae33b60730c5/python/sglang/srt/managers/schedule_policies/planner.py#L487)取决于 Linker Mode 读取 L3 的方式：`layer_wise` 计入 L1 和 L3 中的 KV，`prefetch` 只计已经进入 GPU 显存的 KV。

- **只计 L1 中的 KV 时**，预取过的会话会排到前面，其他请求被挤到后面。L1 较小时，p95 最多增加 23%。在 1.5M token、7 GB/s 下，新会话的第一个请求平均从 144 秒增加到 181 秒。
- **也计入 L3 中的 KV，或使用 FCFS 时**，预取不改变处理顺序，全部 16 种设置下 p95 的增幅都在 2% 以内。
- **有请求在等待时跳过预取**，同样能保护 p95，收益保留约一半（LPM、3M token、7 GB/s 下为 6%，总是预取时为 13%）。[CacheScout](https://arxiv.org/abs/2608.14624) 也采用类似的做法。

把会话顺序换 12 次，方向都一致。L1 为 3M token 时，无论哪种处理顺序，12 次的平均 TTFT 全部下降。L1 为 1M token 且只计 L1 时，12 次的 p95 全部上升，平均增幅为 20% 到 25%。

另外两种策略对平均值的改善不大。根据过去的间隔预测下一个请求，平均 TTFT 的变化在 -5.0% 到 +0.6% 之间。只放行 L1 能同时容纳的会话，在 L1 容量和 L3 速度的 8 种组合中，只有 1 种优于现有的最佳设置（3M、7 GB/s：5.8 → 5.1 秒）。在 25 GB/s、L1 不超过 2M token 时，这种限制以平均值换取慢请求的改善：p95 下降 21% 到 44%，平均值上升 12% 到 19%。

<details>
<summary>完整结果表</summary>

**去掉 L3 读取能省多少**（LPM + LRU）

| L1 | L3 速度 | 平均 TTFT | 因自己的 L3 读取而停顿 | L3 读取不花时间时的平均 TTFT |
|---:|---:|---:|---:|---:|
| 1M | 7 GB/s | 110.8 s | 2.23 s | 91.3 s (-18%) |
| 1M | 25 GB/s | 96.9 s | 0.68 s | 91.3 s (-6%) |
| 1.5M | 7 GB/s | 49.7 s | 1.92 s | 35.1 s (-29%) |
| 1.5M | 25 GB/s | 38.8 s | 0.67 s | 35.1 s (-10%) |
| 2M | 7 GB/s | 21.9 s | 1.52 s | 12.1 s (-45%) |
| 2M | 25 GB/s | 14.5 s | 0.55 s | 12.1 s (-17%) |
| 3M | 7 GB/s | 5.8 s | 0.68 s | 3.4 s (-42%) |
| 3M | 25 GB/s | 3.7 s | 0.18 s | 3.4 s (-9%) |

**策略比较**（平均 TTFT / p95 TTFT（秒）/ 迟到的 L3 读取比例；紧张 = 1.5M，宽裕 = 3M）

| 策略 | L1 紧张，7 GB/s | L1 紧张，25 GB/s | L1 宽裕，7 GB/s | L1 宽裕，25 GB/s |
|---|---:|---:|---:|---:|
| FCFS + LRU | 92.9 / 139 / 88% | 43.5 / 90 / 95% | 8.9 / 33 / 17% | 4.2 / 20 / 17% |
| FCFS + 提前 2 秒提示 | 93.3 / 139 / 88% | 43.7 / 89 / 96% | 7.5 / 30 / 13% | 3.8 / 19 / 6% |
| LPM（L1+L3）+ LRU | 51.1 / 250 / 53% | 37.7 / 173 / 77% | 7.3 / 28 / 16% | 3.9 / 19 / 17% |
| LPM（L1+L3）+ 提前 2 秒提示 | 50.6 / 249 / 52% | 37.1 / 171 / 73% | 6.2 / 25 / 12% | 3.5 / 18 / 6% |
| LPM（L1+L3）+ 提前 2 秒提示，仅在没有请求等待时 | 50.6 / 232 / 53% | 37.6 / 168 / 76% | 6.6 / 27 / 14% | 3.7 / 19 / 10% |
| LPM + LRU | 49.7 / 220 / 43% | 38.8 / 149 / 62% | 5.8 / 23 / 15% | 3.7 / 18 / 16% |
| LPM + 提前 2 秒提示 | 48.8 / 254 / 43% | 38.4 / 175 / 61% | 5.1 / 21 / 12% | 3.4 / 18 / 5% |
| LPM + 提前 2 秒提示，仅在没有请求等待时 | 49.5 / 223 / 42% | 39.0 / 149 / 62% | 5.5 / 23 / 13% | 3.6 / 18 / 9% |
| LPM + 间隔预测 | 49.1 / 225 / 42% | 38.6 / 155 / 61% | 5.6 / 23 / 14% | 3.7 / 18 / 15% |
| LPM + 会话数限制 | 57.9 / 211 / 41% | 45.5 / 97 / 94% | 6.0 / 24 / 15% | 3.8 / 18 / 17% |
| LPM + 知道下次到达时间的 oracle | 47.6 / 274 / 42% | 37.7 / 206 / 58% | 3.8 / 19 / 3% | 3.3 / 18 / 3% |

- 迟到的 L3 读取比例，是指可复用的 token 中，请求分到 L1 空间时还不在 L1 里的比例。
- FCFS + LRU 是 SGLang 默认设置的简化版。两种 LPM 对应 SGLang 最长前缀匹配调度中计入 L3 和只计 L1 的情况。LPM 的平均值更低，但 L1 较小时，p95 高于 FCFS。
- oracle 在淘汰和预取时都会用到下次到达时间。
- 表格和图展示的是在 forward pass 内读取 L3 的结果。如果在请求等待期间读取，L1 为 3M token 时，提前 2 秒的提示让平均 TTFT 变化 -5% 到 +2%；使用只计 L1 的 LPM 时，p95 最多增加 26%。这些结果也在 `results/eval.json` 中。

</details>

## 组合自己的策略

`try` 也可以直接接受选项，代替策略名。

```bash
python experiments.py try lpm sched=lpm,prefetch=hint5,quiet=true --l1 2
```

| 选项 | 取值 |
|---|---|
| `sched` | `fcfs` 按到达顺序<br>`lpm` L1 中前缀更长的优先<br>`lpm-all` L1 或 L3 中前缀更长的优先 |
| `evict` | `lru` 先淘汰闲置最久的会话<br>`hazard` 先淘汰短期内最不可能返回的会话<br>`oracle` 先淘汰最晚返回的会话 |
| `prefetch` | `none` 关闭<br>`jit` 根据过去的间隔预测<br>`hint5` 到达前 5 秒收到提示<br>`oracle` 事先知道到达时间 |
| `quiet` | `true` 有请求等待时跳过预取 |

新策略写在 [`kvsim.py`](kvsim.py) 里：`score` 决定淘汰谁，`pick` 决定下一个处理哪个请求，`plan` 决定何时预取。

## 模型

| 部分 | 设置 |
|---|---|
| 负载 | 32 个 agent 同时运行。上一个回答结束后，经过 trace 中记录的间隔再发出下一个请求 |
| L1 | 一个可容纳 1M 到 3M token 的整体空间。按每个 token 256 KiB（Qwen3-32B）计算为 262 到 786 GB，相当于多张 GPU |
| L3 | 保存所有已完成请求的 KV。读取速度为 7 或 25 GB/s |
| 计算 | prefill 一次处理一个请求，每秒 8,000 token。decode 每个 token 25 ms |
| 策略能看到的信息 | 只有过去的事件。下次到达时间只提供给 oracle 和提前提示，并由测试检查 |

这些速度都是假设值。CPU 内存（L2）、把会话分配到多个 worker 的 router、sub-agent 请求、写入 L3 的开销，以及 prefill 与 decode 之间的干扰，都在模型范围之外。

<details>
<summary>比较方法和详细假设</summary>

- 所有策略都用同样的 19,820 个请求（来自 266 个会话）来衡量，并对三种会话顺序取平均。其余 127 个会话用于在测量前填满系统，并在测量结束前维持负载。
- 会话数限制的参数和跳过预取的规则，是用这 127 个会话选出来的。用于测量的 266 个会话，在开发早期版本时也使用过。
- 预取的 KV 在传输完成之后才算进入 L1。
- 在改变计算速度或缩短间隔的 10 种设置下，间隔预测的平均 TTFT 相对 LPM 在 -5.8% 到 +0.5% 之间。
- prompt 最长为 256K token。这里只借用了 Qwen3-32B 每个 token 的 KV 大小（它的默认 context 长度为 40,960）。
- 每个会话各自拥有 KV，因为 trace 的 block id 只在会话内部有效。
- 间隔以 600 秒为上限（675 个请求），与上一个请求重叠的请求间隔记为 0（826 个请求）。
- 当 L1 被正在运行的请求占满时，超过 4,096 token 的输出会在不占用 L1 空间的情况下继续（不到输出 token 的 3%）。
- 会话数限制作用于新会话。已经放行的会话可以继续增长。

</details>

## 复现结果

```bash
python -m unittest                                       # 测试
python experiments.py run eval orders signal instant     # 生成 out/*.json
python experiments.py compare eval orders signal instant # 与保存的结果逐项比较
python experiments.py table                              # README 中的表格
python figures.py                                        # README 中的图
```

| 文件 | 作用 |
|---|---|
| `kvsim.py` | 模拟器和策略 |
| `experiments.py` | 实验设置、运行、比较、表格 |
| `figures.py` | 图 |
| `extract_turns.py` | 从 [Weka trace](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k)（569 MB）生成 `data/turns.json` |
| `test_kvsim.py` | 手工计算的例子、token 数核对，以及策略是否只看到过去的检查 |

## 相关工作

- [Continuum](https://arxiv.org/abs/2511.02230)：工具运行期间把 KV 留在 GPU 上
- [CONCUR](https://arxiv.org/abs/2601.22705)：调节同时运行的 agent 数量
- [CacheScout](https://arxiv.org/abs/2608.14624)：为 agent 预取 KV，有请求等待时暂停

这里的策略是这些思路的简化版。

## 许可证

[Apache License 2.0](LICENSE)。数据的来源和改动见 [NOTICE](NOTICE)。
