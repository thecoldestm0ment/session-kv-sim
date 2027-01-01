# E1 experiment plan

The pinned SGLang native linker.prefetch() exits unless load_mode=prefetch. Compare three arms: layer_wise JIT, prefetch JIT, prefetch with a pre-arrival hint. The same-mode comparison isolates the hint effect; the cross-mode comparison includes both mode and hint changes. Three seeds, rotated order, fixed independent 500 ms request arrival, same fixture and hardware. Verify input/output, initial free slots, logical counters and native GPU residency. The raw-log analyses preserve missing wait metrics as missing, not zero. No physical-storage-byte or production-performance claim.

Execution order: seed 0 layer/JIT, prefetch/JIT, prefetch/hint; seed 1 prefetch/JIT, prefetch/hint, layer/JIT; seed 2 prefetch/hint, layer/JIT, prefetch/JIT.
