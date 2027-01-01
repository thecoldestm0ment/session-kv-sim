# E1：与默认 layer_wise 加载模式对比（2027-01-02）

[English](README.md)

在固定 SGLang commit `74f837ad3689fcee089470b3113fae33b60730c5` 中，原生 prefetch() 在非 prefetch 模式下直接返回。因此采用三种对照：默认 layer_wise 按需恢复、prefetch 模式按需恢复、prefetch 模式提前恢复。这样可以区分加载模式变化与提前恢复本身的效果。

RTX 3080 10 GiB、Qwen3-0.6B BF16、Mooncake 外部 DRAM（TCP 本地回环）、TP1、8192 slots、page size 64。复用 2048 个 KV token，实际请求按照独立的 500ms 目标时间到达。每次运行均重新启动服务器和存储，三个 seed 轮换执行顺序。

| Seed | layer_wise JIT (ms) | prefetch JIT (ms) | prefetch + 提示 (ms) |
|---:|---:|---:|---:|
| 0 | 508.9 | 195.7 | 73.1 |
| 1 | 329.8 | 184.3 | 80.9 |
| 2 | 320.7 | 236.4 | 75.7 |
| 中位数 | 329.8 | 195.7 | 75.7 |

9 次运行、3 组匹配对照全部通过输入、输出、初始空闲 slot、SSE、逻辑计数及 GPU ready 检查。按配对差值计算，与默认 layer_wise JIT 相比，提前恢复的 TTFT 缩短中位数为 **248.9ms**（245.0–435.7ms）；与同一 prefetch 模式下的 JIT 相比，缩短中位数为 **122.6ms**（103.4–160.7ms）。前者包含模式变化和提前恢复的共同作用，后者才是同模式提示效果。两种按需恢复均在请求到达后恢复 2048 个逻辑 token；提前恢复在请求到达之前恢复 2048 个，到达后为 0。总逻辑恢复量相同。

layer_wise 的 forward 等待读取计数增量为 444.3、256.7、258.9ms；prefetch JIT 的请求 storage-prefetch 等待为 114.2、94.2、115.6ms。二者记录的时间区间不同，不等同于物理 SSD 延迟。

执行 `python verify_e1.py` 可重算公开 CSV 的统计结果。GPU 复现需要与父目录 README 一致的固定软件和设备环境；脚本及参数详见英文 README。原始私有日志未公开。结果仅说明该受控 DRAM 场景，不是官方 SSD/AgentX Weka 性能评测，不能外推为默认加载模式普遍较慢或最终编排策略全面优越。
