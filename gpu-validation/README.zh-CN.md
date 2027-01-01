# SGLang GPU 实测：请求到达前恢复 KV 的初步验证

[English](README.md)

这是 CPU trace 仿真之后的真实 GPU 功能验证，不是完整的赛题交付，也不是官方 Weka/SSD 性能评测。

- 环境：RTX 3080 10 GiB，Qwen3-0.6B BF16，SGLang 固定 commit `74f837ad3689fcee089470b3113fae33b60730c5`，Mooncake 0.3.14，TP1，8192 slots，page size 64。外部后端为 DRAM，而非物理 SSD。
- P3：通过本地控制消息把已经观测到的 prefix 交给原生 Linker 恢复路径，在独立的真实请求到达前完成 GPU KV 恢复。固定 500ms 间隔，三组配对实验中，逻辑恢复总量均为 2048 tokens；请求到达后恢复量从 2048 降到 0，配对 TTFT 降幅中位数为 111.1ms（97.6–113.4ms）。
- P4：54 次 GPU 运行、18 组匹配对照，比较 JIT、Always 和 Selective。Select 的额外门槛为恢复后预留 1088 slots，并使用此前测得的到达后恢复/重计算代价。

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

与 Always 相比，固定门槛在空间紧张、提示错误时避免了未使用的 2048 tokens，但在相同空间状态、提示正确时，也错过了有用的恢复机会（配对 TTFT 代价中位数为 132.0ms）。请求到达后的恢复/重计算比较不等同于到达前恢复的收益。下一步要基于可观测事件估计实际可隐藏的等待，并计入其他请求受到的资源占用、淘汰和等待代价。

### 复现和限制

目录包含本地 scheduler overlay、实验客户端、运行脚本模板、配对 CSV 和验证脚本。运行 `python verify_csv.py` 可离线重算统计量；在 `p3/` 执行 `python -m unittest -v test_policy` 可运行 9 个状态机测试。GPU 复现实验需要固定版本的 CUDA/PyTorch/SGLang/Mooncake、本地模型路径和独立环境，详见英文 README。原始私有日志及模型权重未公开。

本次发布准备没有重跑 GPU，只重新计算 CSV、执行单元测试和语法检查。逻辑 token 计数不是 SSD 实测字节数，也不能据此宣称官方吞吐、长尾延迟或最终策略优于基线。

