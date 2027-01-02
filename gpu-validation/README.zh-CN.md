# SGLang GPU 实测：请求到达前恢复 KV 的初步验证

[English](README.md)

这是 CPU trace 仿真之后的真实 GPU 功能验证，不是完整的赛题交付，也不是官方 Weka/SSD 性能评测。

- 环境：RTX 3080 10 GiB，Qwen3-0.6B BF16，SGLang 固定 commit `74f837ad3689fcee089470b3113fae33b60730c5`，Mooncake 0.3.14，TP1，8192 slots，page size 64。外部后端为 DRAM，而非物理 SSD。
- P3：两种方式均使用 Linker `load_mode=prefetch` 和 `prefetch_policy=wait_complete`（P3 未涉及默认 `layer_wise` 模式，见后续 E1）。通过本地控制消息把已经观测到的 prefix 交给原生 Linker 恢复路径，在独立的真实请求到达前完成 GPU KV 恢复。固定 500ms 间隔，三组配对实验中，逻辑恢复总量均为 2048 tokens；请求到达后恢复量从 2048 降到 0，配对 TTFT 降幅中位数为 111.1ms（97.6–113.4ms）。
- P4：54 次 GPU 运行、18 组匹配对照，比较 JIT、Always 和 Selective。Selective 的额外门槛为恢复后预留 1088 slots，并使用此前测得的到达后恢复/重计算代价（这组先导实验的原始日志不在公开目录内）。

![P3 timeline](p3/P3-fixed-timeline.svg)

### P4：预取的收益与代价

| 场景 | JIT (ms) | Always (ms) | Selective (ms) |
|---|---:|---:|---:|
| 空间充足、2K 正确提示 | 189.3 | 86.0 | 83.4 |
| 空间紧张、2K 正确提示 | 189.9 | 89.0 | 221.0 |
| 空间充足、2K 错误提示 | 221.0 | 245.4 | 254.6 |
| 空间紧张、2K 错误提示 | 253.1 | 241.8 | 225.1 |
| 空间紧张、竞争请求 B | 178.6 | 229.2 | 123.4 |
| 空间紧张、返回请求 A | 149.7 | 289.6 | 209.3 |
| 空间充足、1K 正确提示 | 114.9 | 77.1 | 122.5 |

![P4 comparison](p4/P4-three-policy.svg)

在竞争请求场景中，B 计划于提示发出后 30ms 到达，A 于 65ms 到达。Always 发起了 2048 tokens 的提前恢复，但 B 到达后，实验中的 demand 优先规则请求取消；该提示没有发布，A 到达时需要按需恢复。三个匹配种子中 A 的 TTFT 均比 JIT 高 118–218ms（配对中位数 139.9ms）。这反映了原生路径不能保证立即停止已开始的读取，以及实验中取消规则的共同影响；并不能单独量化物理 I/O 竞争或已取消的传输字节数。

与 Always 相比，固定门槛在空间紧张、提示错误时避免了未使用的 2048 tokens，但在相同空间状态、提示正确时，也错过了有用的恢复机会（配对 TTFT 代价中位数为 132.0ms）。请求到达后的恢复/重计算比较不等同于到达前恢复的收益。下一步要基于可观测事件估计实际可隐藏的等待，并计入其他请求受到的资源占用、淘汰和等待代价。

### E1：默认加载模式补充对照（2027-01-02）

9 次新增 GPU 运行，3 组匹配对照。layer_wise JIT、prefetch JIT、提前恢复的 TTFT 中位数分别为 329.8、195.7、75.7ms。配对降幅中位数：相对默认模式 248.9ms（包含模式变化和提示），同一 prefetch 模式下 122.6ms。两个 JIT 组均在请求到达后恢复 2048 个逻辑 token，提前恢复组在到达后为 0。[完整结果与校验](e1/README.zh-CN.md)。

### 复现和限制

目录包含本地 scheduler overlay、实验客户端、运行脚本模板、配对 CSV 和验证脚本。运行 `python verify_csv.py` 可离线重算统计量；在 `p3/` 执行 `python -m unittest -v test_policy` 可运行 9 个状态机测试。GPU 复现实验需要固定版本的 CUDA/PyTorch/SGLang/Mooncake、本地模型路径和独立环境，详见英文 README。根目录 GPU 实测总览图可以通过 `python gpu-validation/summary_figure.py` 从 E1 和 P4 的公开 CSV 重新生成。原始私有日志及模型权重未公开；各阶段的 `analyze.py` 需要原始日志，公开 CSV 可直接通过 `verify_csv.py` 重算。详细阶段报告及 P3 方法说明为韩文，本页和英文 README 提供实验概述。

P3/P4 在发布准备中重算了 CSV、执行了单元测试和语法检查；E1 为后续实测，有单独的离线校验脚本。逻辑 token 计数不是 SSD 实测字节数，也不能据此宣称官方吞吐、长尾延迟或最终策略优于基线。

