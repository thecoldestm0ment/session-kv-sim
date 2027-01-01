# ModelScope 3.1 | 사용자 요청 도착 전에 GPU KV를 실제로 올릴 수 있나?

P3 · RTX 3080 · Qwen3-0.6B · 2027-01-01

## 결론

**기능적 가능성 확인.** 고정 SGLang native Direct Linker를 사용하여 외부 DRAM의 KV를 GPU VRAM에 실제로 먼저 복구하고, 이후 별도의 real inference 요청에서 device hit로 재사용했다. 원본을 수정한 것이 아니라 local-only scheduler overlay에서 제어 전용 descriptor를 native restore path에 연결했다. 사용자 도착 시각이나 미래 query token은 hint에 주지 않았다. 이 결과는 공식 AgentX workload에서 policy가 이겼다는 결론은 아니다.

먼저 readiness-gated 양성 대조에서 native completion·radix device probe 2048 tokens를 실제 요청보다 14.3ms 전에 확인, 이후 real request의 Linker load delta는 0이었다. JIT에서는 동일 continuation/출력으로 arrival 뒤 2048 tokens load가 발생했다. 첫 parser가 storage 키 부재를 오류로 판단한 원문은 보존했고, raw SSE/metrics로 0임을 교차 확인했다.

**독립 arrival 검증:** 미리 정한 500ms gap에서 유효 짝 3/3, 같은 warm-state·입력·출력 확인. TTFT 단축량 중앙값 **111.1ms** (범위 97.6~113.4ms). 전체 t0→first token 경과시간의 짝별 중앙값 단축 113.4ms. 이는 읽어야 할 논리적 KV가 줄어들어서가 아니라 **arrival 이전에 동일한 read를 실행한 결과**다. 같은 모델·같은 이미 관측된 prefix가 실제로 다시 쓰이고 idle·free gate가 만족하는 좁은 사례다.

## 1. 실제 어떤 요청이 있었나?

기존 A turn은 정상 생성되어 2048 page-aligned KV가 존재했다. disjoint bank를 재생해 GPU에서 A를 밀어냈다. baseline은 실제 A continuation 도착 후 native Linker prefetch. hint arm은 prior A input만 담은 local management RPC를 호출했다. Native future가 완료되면 캐시는 radix tree에 GPU KV를 publish하고 PROBE로 L1 재사용 가능 길이를 확인한다. 그 다음 t0+500ms에 실제 continuation이 들어온다.

제어 중 native hint rid=__p3hint_1의 lookup 로그에 이어 management RPC와 metrics만 있다. 그 lookup부터 실제 /generate POST 직전까지 prefill/decode 로그가 없다. 양성 확인은 /generate를 보내 KV를 미리 데운 뒤 그것을 선복구로 착각한 결과가 아니다. 독립 검증 analyze.py가 이 구간을 검사했다.

## 2. 두 Linker-on 조건의 실제 짝

| Seed | JIT TTFT ms | 힌트 TTFT ms | 단축 ms | t0→first token JIT / hint ms | 도착 전에 ready였던 시간 ms | 총 loaded tokens JIT / hint | 실제 도착 후 loaded JIT / hint |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 192.7 | 79.2 | 113.4 | 697.4 / 580.2 | 323.1 | 2048.0 / 2048.0 | 2048.0 / 0.0 |
| 1 | 184.0 | 86.4 | 97.6 | 684.6 / 588.9 | 386.0 | 2048.0 / 2048.0 | 2048.0 / 0.0 |
| 2 | 180.9 | 69.9 | 111.1 | 683.5 / 570.1 | 403.0 | 2048.0 / 2048.0 | 2048.0 / 0.0 |

loaded tokens는 logical counter이며 물리 SSD bytes가 아니다. 모드 두 개 모두 Linker ON + 같은 backend. 여기서 기준은 실제 요청을 받아 읽는 native JIT; 완전한 공식 benchmark가 아님.

| Seed / 모드 | pre-hint free slots | 실제 독립 도착 offset ms | storage wait ms | device hit | storage hit |
|---|---:|---:|---:|---:|---:|
| 0 / baseline | 2560 | 504.8 | 108.1 | 0 | 2048 |
| 0 / hint | 2560 | 500.9 | 0.0 | 2048 | 0 |
| 1 / baseline | 2560 | 500.6 | 99.4 | 0 | 2048 |
| 1 / hint | 2560 | 502.5 | 0.0 | 2048 | 0 |
| 2 / baseline | 2560 | 502.6 | 97.1 | 0 | 2048 |
| 2 / hint | 2560 | 500.3 | 0.0 | 2048 | 0 |

## 3. 실패·경합·소유권 검증

정책 상태 머신 unit tests 9개: capacity reserve, demand busy, duplicate, loading cancel drain, expiry drain, ready match, ready mismatch, demand loading, ready expiry. 실제 native 실행과 모의 상태 테스트는 별개다. 아래는 실제 native control 경로 결과.

- duplicate_cancel: **pass**. delta_cancel=0.0, delta_return=2048.0
- expiry_loading: **pass**. delta_cancel=0.0, delta_return=2048.0
- ready_mismatch: **pass**. delta_load=2048.0, delta_wrong_request=0.0
- demand_priority_loading: **pass**. delta_before_A=0.0, delta_A=2048.0

cancel은 running DMA를 중단시킨다는 뜻이 아니다. Future가 quiesce된 뒤 native slot을 돌려주는 계약을 이용한다. READY 후 정책 ticket을 해제하더라도 정상 radix의 resident KV를 강제 지우지는 않는다. 이대로 여러 session에서 지속적 소유권·TTL pinning·대규모 지원을 주장할 수 없다.

## 4. 선행 구현 대비

- 고정 code에서 queued request 기반 native JIT와 실제 GPU radix publish를 식별했다. [SGLang #54180](https://github.com/sgl-project/sglang/pull/54180)의 현재 제안은 SSD→backend DRAM의 힌트이며 GPU-ready는 별개다. [#56242](https://github.com/sgl-project/sglang/pull/56242)의 owned는 이미 도착한 queued real request의 read를 private slot으로 받는 강한 후속 baseline이다. [Dynamo #17755](https://github.com/ai-dynamo/dynamo/issues/17755)도 worker warmup RFC라 일반적인 pre-arrival GPU warmup 자체가 새롭다는 주장은 피한다. METHOD.md와 code-audit.txt에 근거를 보존했다.

## 5. 초기제안에 활용하는 법

“실제 SGLang의 native Linker에서 이미 관찰된 세션 prefix로 GPU 복구를 시작해 real resumed request 도착 전에 radix L1 hit를 확인했다. 같은 Linker-on 기준으로 total logical storage-load는 동일하지만 arrival 이후 load는 2048→0 tokens였다. 다음 연구는 이 경로를 실제 session event와 연결하고, 메모리와 외부 read의 여유·수요 요청을 함께 고려하여 언제 선복구를 하지 않는 것이 이득인지 검증하겠다.”

**다음 검증 우선순위:** ① 실제 서버가 관측하는 tool/event의 causal hint schema 및 재사용/도착 uncertainty, ② 같은 Linker-on에서 두 세션 demand와 speculative read 간 queue contention, ③ expiry/late arrival/use-before-evict/bytes wasted, ④ request-owned 강한 대조 및 수요 우선의 native scheduler integration, ⑤ 팀 환경의 실제 SSD/AgentX Weka 및 official throughput.

GPU 모델은 GDDR6X RTX3080이다. 이번 실행에서는 물리 DFS/SSD를 추가하지 않았다. hold-out trace의 hit rate, p95/throughput, multi-rank ownership, networking, 미래 입력 예측 및 생산 안정성을 검증하지 않았다.

## 증거와 재현

- METHOD.md, code-audit.txt, environment.txt: 핀된 엔진과 설계.
- fixed-individual.csv / fixed-pairs.csv: 원래 측정한 짝.
- runs/: SSE·Prometheus snapshots·control events·native server logs. attempt1(403) 및 attempt2(metadata parser) 포함.
- overlay/ / fixed.py / controls.py / runner / analyze.py / test_policy.py: 실험 및 검증 코드. Original source checkout은 그대로 유지.
