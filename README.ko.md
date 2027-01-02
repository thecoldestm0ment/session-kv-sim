# session-kv-sim

[English](README.md) | 한국어 | [简体中文](README.zh-CN.md)

**LLM agent가 도구를 쓰고 돌아왔을 때, KV cache 정책만 바꿔서 대기 시간을 얼마나 줄일 수 있을까?**

SGLang의 세션 인식 KV cache 편성 문제를 연구하는 저장소입니다. 공개 Claude Code 세션 393개의 CPU 재생 실험과 실제 SGLang Direct Linker / Mooncake GPU 실험을 함께 수행해, 복귀 시점과 자원 경합에 따라 요청 전 KV 복구의 효율이 어떻게 달라지는지 분석합니다.

![GPU 검증: E1 기본 모드 비교, P4 요청 경합 타임라인과 TTFT 대응 차이](gpu-validation/figures/gpu-evidence.ko.svg)

## GPU 실측 근거

- **P3:** 세 대응 실험에서 이미 관측한 prefix를 요청 전에 복구해 요청 도착 후 논리 복구량을 2,048토큰에서 0으로 줄였습니다. 총 복구량은 같았으며, 동일 prefetch 모드의 요청 후 복구 대비 TTFT 감소량 중앙값은 111.1ms였습니다.
- **E1:** 9회를 새로 실행했습니다(3개 대응 삼중 비교). 같은 prefetch 모드 안에서 사전 복구는 TTFT를 대응 차 중앙값 122.6ms만큼 줄였습니다(중앙값 195.7 → 75.7ms). 기본 layer_wise JIT(중앙값 329.8ms)는 이 TCP loopback·0.6B 환경의 참고값이며, 사전 복구와의 차이 248.9ms에는 모드 변경과 힌트가 함께 들어 있습니다. [E1 결과와 검증](gpu-validation/e1/README.md).
- **P4:** 여섯 시나리오에서 54회 비교했습니다. 요청 경합 조건에서 Always는 복귀 요청 A를 JIT보다 118~218ms 늦췄습니다. 읽기 겹침과 실험용 취소 규칙이 함께 작용했습니다. 같은 메모리 압력에서도 올바른 힌트를 수용하면 복귀 TTFT를 줄일 수 있었습니다.

RTX 3080, Qwen3-0.6B, 외부 DRAM 환경에서 통제 실험을 수행했으며, 다음 단계에서는 공식 SSD/Weka 환경에서 검증할 계획입니다. [GPU 실험 방법·결과·코드](gpu-validation/README.md).

## CPU trace 재생

**모의실험 결과:** 다음 요청 2초 전에 신호를 받을 수 있다고 가정할 때 L1 여유 조건에서 평균 TTFT가 9~16% 감소했습니다. L1이 작으면 감소 폭은 2% 미만이고, L1 KV만 보고 처리 순서를 정하면 사전 복구한 세션이 앞으로 이동해 p95가 최대 23% 증가했습니다.

![세션 A의 한 바퀴: 답변이 끝나고 도구를 쓰는 동안 KV가 L1에서 밀려나고, 돌아온 요청은 자리를 기다린 뒤 빠진 KV를 L3에서 읽고 첫 token을 낸다](docs/img/overview.ko.svg)

agent는 답변을 받고, 도구를 실행하고, 다시 요청을 보내는 일을 반복합니다. 도구가 도는 동안 GPU 메모리(L1)에 있던 KV는 다른 세션에 밀려날 수 있고, 그러면 돌아온 요청은 원격 저장소(L3)에서 KV를 다시 읽어야 합니다. SGLang에 세션 단위 KV 관리를 제안하기 전에, 어떤 정책부터 만들어 볼 만한지 가늠하려고 만들었습니다.

<details>
<summary>용어가 낯설다면</summary>

| 용어 | 뜻 |
|---|---|
| KV cache | 이미 처리한 prompt의 계산 결과. 남아 있으면 이어서 쓰고, 다시 계산하는 시간을 아낀다 |
| L1, L3 | KV를 두는 곳. L1은 GPU 메모리, L3는 네트워크 너머의 저장소 |
| prefill | 첫 token을 내기 전에 새 prompt를 처리하는 단계 |
| TTFT | 요청이 도착한 뒤 첫 token이 나올 때까지 걸린 시간 |
| p95 | 요청의 95%가 이 시간 안에 첫 token을 받는다. 느린 요청이 얼마나 느린지 보여 준다 |
| FCFS | 먼저 온 요청부터 처리 |
| LPM | 캐시에 있는 prefix가 가장 긴 요청부터 처리. 그냥 LPM은 L1의 KV만, LPM(L1+L3)은 둘 다 센다 |
| LRU | 가장 오래 쓰지 않은 세션의 KV부터 내보냄 |
| prefetch | 다음 요청이 오기 전에 KV를 L3에서 L1로 옮겨 둠 |
| oracle | 다음 요청이 언제 올지 미리 아는 가상의 정책. 비교 기준으로 쓴다 |

</details>

## 빠른 시작

Python 3.10 이상이면 됩니다. trace에서 뽑은 데이터도 저장소에 들어 있습니다.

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

`--l1`은 L1 크기(백만 token), `--link`는 L3 속도(GB/s)입니다. `--l1 1.5`로 줄이면 결과가 크게 달라집니다.

## CPU 모의실험 결과

이 절의 시간은 모두 모의실험 값이고, 정책끼리 비교하는 용도입니다. 기준은 L1의 KV만 세는 LPM + LRU입니다. 16개 조건(L1 크기 4가지, L3 속도 2가지, 읽기 방식 2가지) 모두에서 FCFS + LRU보다 평균 TTFT가 짧았습니다.

### 1. L1이 작으면 용량이 먼저다

agent 32개의 prompt를 모두 합치면 평균 약 4.4M token입니다. L1이 1M token이면 L3 읽기에 시간이 거의 안 든다고 가정해도 평균 TTFT는 111초에서 91초로 줄어드는 데 그칩니다. 나머지는 거의 다 L1 자리와 처리 순서를 기다리는 시간입니다.

### 2. 느린 읽기 한 번이 뒤의 요청까지 늦춘다

![요청 A의 KV가 L3에만 있으면 A의 TTFT는 0.24초에서 4.94초로, 뒤에 온 B의 TTFT는 0.48초에서 5.18초로 늘어난다](docs/img/timeline.ko.svg)

A가 KV를 읽는 동안 서버가 묶이므로, 자기 KV가 L1에 다 있는 B도 함께 기다립니다. 전체 실험에서도 마찬가지입니다. L1 3M token, 7 GB/s에서 요청이 자기 읽기로 멈춘 시간은 평균 0.68초인데, L3 읽기를 모두 없애면 평균 TTFT가 2.5초 줄어듭니다.

### 3. 미리 읽기는 L1에 여유가 있을 때 효과가 난다

![처리 순서 세 가지에서 prefetch를 켰을 때 평균 TTFT와 p95 TTFT의 변화. L1이 3M token이면 셋 다 빨라진다. 1M과 1.5M에서는 평균이 거의 그대로이고, L1의 KV만 세는 LPM에서만 p95가 느려진다](docs/img/prefetch.ko.svg)

- **L1이 3M token이면** 다음 요청이 온다는 신호를 2초 전에 받을 때, 처리 순서와 상관없이 평균 TTFT가 9~16% 줄어듭니다. 5초 전에 받으면 20% 줄어듭니다(LPM, 7 GB/s). agent 쪽에서 이런 신호를 보내 준다고 가정한 실험입니다.
- **L1이 1M이나 1.5M token이면** 같은 prefetch를 해도 평균은 2% 미만으로 바뀌고, L3 읽기만 2~25% 늘어납니다. 미리 가져온 KV의 상당 부분이 자기 차례가 오기 전에 다시 밀려나기 때문입니다.

### 4. prefetch가 손해가 되는지는 처리 순서가 정한다

LPM은 캐시에 있는 prefix가 가장 긴 요청부터 처리합니다. SGLang에서 [무엇을 캐시로 세는지](https://github.com/sgl-project/sglang/blob/74f837ad3689fcee089470b3113fae33b60730c5/python/sglang/srt/managers/schedule_policies/planner.py#L487)는 Linker Mode가 L3를 읽는 방식에 따라 다릅니다. `layer_wise`는 L1과 L3의 KV를 세고, `prefetch`는 GPU 메모리에 이미 들어온 KV만 셉니다.

- **L1의 KV만 세면** 미리 읽어 둔 세션이 앞서고 나머지는 뒤로 밀립니다. L1이 작을 때 p95가 최대 23% 늘어납니다. 1.5M token, 7 GB/s에서는 새 세션의 첫 요청이 평균 144초에서 181초로 늦어집니다.
- **L3의 KV도 세거나 FCFS를 쓰면** prefetch를 해도 순서가 그대로이고, 16개 조건 모두에서 p95 증가가 2% 이내입니다.
- **기다리는 요청이 있을 때 prefetch를 건너뛰어도** p95를 지킬 수 있습니다. 이득은 절반쯤 남습니다(LPM, 3M token, 7 GB/s에서 13% 대신 6%). [CacheScout](https://arxiv.org/abs/2608.14624)도 비슷한 방식을 씁니다.

세션 순서를 12번 바꿔도 방향은 같았습니다. L1이 3M token이면 어떤 처리 순서에서든 12번 모두 평균이 줄었습니다. L1이 1M token이고 L1의 KV만 셀 때는 12번 모두 p95가 늘었고, 증가 폭은 평균 20~25%입니다.

다른 두 정책은 평균에서 이득이 작았습니다. 지난 간격으로 다음 요청을 예측하면 평균 TTFT가 -5.0%에서 +0.6% 사이로 바뀌었습니다. L1에 들어가는 만큼만 세션을 받으면 L1 크기와 L3 속도의 조합 8개 중 1개에서만 기존 최고 설정을 앞섰습니다(3M, 7 GB/s: 5.8 → 5.1초). 25 GB/s에 L1이 2M token 이하이면 이 제한은 평균을 내주고 느린 요청을 줄입니다. p95는 21~44% 줄고 평균은 12~19% 늘었습니다.

<details>
<summary>전체 결과 표</summary>

**L3 읽기를 없애면 얼마나 줄어드나** (LPM + LRU)

| L1 | L3 속도 | 평균 TTFT | 자기 L3 읽기로 멈춘 시간 | L3 읽기가 0초일 때 평균 TTFT |
|---:|---:|---:|---:|---:|
| 1M | 7 GB/s | 110.8 s | 2.23 s | 91.3 s (-18%) |
| 1M | 25 GB/s | 96.9 s | 0.68 s | 91.3 s (-6%) |
| 1.5M | 7 GB/s | 49.7 s | 1.92 s | 35.1 s (-29%) |
| 1.5M | 25 GB/s | 38.8 s | 0.67 s | 35.1 s (-10%) |
| 2M | 7 GB/s | 21.9 s | 1.52 s | 12.1 s (-45%) |
| 2M | 25 GB/s | 14.5 s | 0.55 s | 12.1 s (-17%) |
| 3M | 7 GB/s | 5.8 s | 0.68 s | 3.4 s (-42%) |
| 3M | 25 GB/s | 3.7 s | 0.18 s | 3.4 s (-9%) |

**정책 비교** (평균 TTFT / p95 TTFT(초) / 늦은 L3 읽기 비율, L1 부족 = 1.5M, 여유 = 3M)

| 정책 | L1 부족, 7 GB/s | L1 부족, 25 GB/s | L1 여유, 7 GB/s | L1 여유, 25 GB/s |
|---|---:|---:|---:|---:|
| FCFS + LRU | 92.9 / 139 / 88% | 43.5 / 90 / 95% | 8.9 / 33 / 17% | 4.2 / 20 / 17% |
| FCFS + 2초 전 신호 | 93.3 / 139 / 88% | 43.7 / 89 / 96% | 7.5 / 30 / 13% | 3.8 / 19 / 6% |
| LPM(L1+L3) + LRU | 51.1 / 250 / 53% | 37.7 / 173 / 77% | 7.3 / 28 / 16% | 3.9 / 19 / 17% |
| LPM(L1+L3) + 2초 전 신호 | 50.6 / 249 / 52% | 37.1 / 171 / 73% | 6.2 / 25 / 12% | 3.5 / 18 / 6% |
| LPM(L1+L3) + 2초 전 신호, 기다리는 요청이 없을 때만 | 50.6 / 232 / 53% | 37.6 / 168 / 76% | 6.6 / 27 / 14% | 3.7 / 19 / 10% |
| LPM + LRU | 49.7 / 220 / 43% | 38.8 / 149 / 62% | 5.8 / 23 / 15% | 3.7 / 18 / 16% |
| LPM + 2초 전 신호 | 48.8 / 254 / 43% | 38.4 / 175 / 61% | 5.1 / 21 / 12% | 3.4 / 18 / 5% |
| LPM + 2초 전 신호, 기다리는 요청이 없을 때만 | 49.5 / 223 / 42% | 39.0 / 149 / 62% | 5.5 / 23 / 13% | 3.6 / 18 / 9% |
| LPM + 간격 예측 | 49.1 / 225 / 42% | 38.6 / 155 / 61% | 5.6 / 23 / 14% | 3.7 / 18 / 15% |
| LPM + 세션 수 제한 | 57.9 / 211 / 41% | 45.5 / 97 / 94% | 6.0 / 24 / 15% | 3.8 / 18 / 17% |
| LPM + 다음 도착을 아는 oracle | 47.6 / 274 / 42% | 37.7 / 206 / 58% | 3.8 / 19 / 3% | 3.3 / 18 / 3% |

- 늦은 L3 읽기 비율은 재사용할 token 가운데, 요청이 L1 자리를 받은 순간 L1에 없던 token의 비율입니다.
- FCFS + LRU는 SGLang의 기본 설정을 단순하게 옮긴 것입니다. LPM 두 종류는 SGLang의 longest-prefix-match 스케줄링에서 L3를 세는 경우와 세지 않는 경우입니다. LPM은 평균이 짧은 대신, L1이 작으면 p95가 FCFS보다 깁니다.
- oracle은 다음 도착 시각을 eviction과 prefetch에 모두 씁니다.
- 표와 그림은 forward pass 안에서 L3를 읽는 방식의 결과입니다. 요청이 기다리는 동안 읽으면 2초 전 신호의 효과는 L1 3M token에서 평균 TTFT -5%에서 +2% 사이이고, L1만 세는 LPM에서 p95는 최대 26% 늘어납니다. 이 결과도 `results/eval.json`에 있습니다.

</details>

## 정책 조합해 보기

`try`에는 정책 이름 대신 옵션을 직접 적어도 됩니다.

```bash
python experiments.py try lpm sched=lpm,prefetch=hint5,quiet=true --l1 2
```

| 옵션 | 값 |
|---|---|
| `sched` | `fcfs` 도착한 순서<br>`lpm` L1에 있는 prefix가 긴 순서<br>`lpm-all` L1이나 L3에 있는 prefix가 긴 순서 |
| `evict` | `lru` 오래 쓰지 않은 세션부터<br>`hazard` 곧 돌아올 가능성이 낮은 세션부터<br>`oracle` 가장 늦게 돌아올 세션부터 |
| `prefetch` | `none` 쓰지 않음<br>`jit` 지난 간격으로 예측<br>`hint5` 도착 5초 전 신호<br>`oracle` 도착 시각을 미리 앎 |
| `quiet` | `true` 기다리는 요청이 있으면 prefetch를 건너뜀 |

새 정책은 [`kvsim.py`](kvsim.py)에서 만듭니다. eviction은 `score`, 처리 순서는 `pick`, prefetch 시점은 `plan`이 정합니다.

## 모형

| 부분 | 설정 |
|---|---|
| 부하 | agent 32개가 동시에 실행. 답변이 끝나고 trace에 기록된 간격이 지나면 다음 요청을 보냄 |
| L1 | 1M–3M token을 담는 하나의 공간. token당 256 KiB(Qwen3-32B)로 262–786 GB, GPU 여러 장 분량 |
| L3 | 끝난 요청의 KV를 모두 보관. 읽기 속도는 7 또는 25 GB/s |
| 연산 | prefill은 한 번에 한 요청, 초당 8,000 token. decode는 token당 25 ms |
| 정책이 아는 것 | 지나간 기록만. 다음 도착 시각은 oracle과 사전 신호에만 주어지며, 테스트로 확인함 |

속도는 가정한 값입니다. CPU 메모리(L2), 여러 worker로 세션을 나누는 router, sub-agent 요청, L3 쓰기 비용, prefill과 decode의 간섭은 모형 밖에 있습니다.

<details>
<summary>비교 방법과 세부 가정</summary>

- 모든 정책을 같은 요청 19,820건(세션 266개)으로 비교하고, 세션 순서를 바꾼 세 번의 평균을 냅니다. 나머지 세션 127개는 측정 전에 시스템을 채우고, 측정이 끝날 때까지 부하를 유지합니다.
- 세션 수 제한의 설정과 prefetch를 건너뛰는 규칙은 세션 127개로 골랐습니다. 측정용 세션 266개는 이전 버전을 개발할 때도 사용했습니다.
- prefetch한 KV는 전송이 끝난 뒤부터 L1에 있는 것으로 셉니다.
- 연산 속도를 바꾸거나 간격을 줄인 10개 조건에서 간격 예측의 평균 TTFT는 LPM 대비 -5.8%에서 +0.5% 사이였습니다.
- prompt는 최대 256K token입니다. Qwen3-32B에서는 token당 KV 크기만 가져왔습니다(기본 context 길이는 40,960).
- KV는 세션마다 따로 가집니다. trace의 block id가 세션 안에서만 통하기 때문입니다.
- 간격은 600초에서 자르고(675건), 앞 요청과 겹치는 요청은 간격을 0으로 둡니다(826건).
- L1이 실행 중인 요청으로 가득 차면, 4,096 token을 넘는 출력은 L1 공간 없이 이어집니다(출력 token의 3% 미만).
- 세션 수 제한은 새로 들어오는 세션에 적용됩니다. 이미 들어온 세션은 계속 커질 수 있습니다.

</details>

## 결과 다시 만들기

```bash
python -m unittest                                       # 테스트
python experiments.py run eval orders signal instant     # out/*.json 생성
python experiments.py compare eval orders signal instant # 저장된 결과와 모든 값을 비교
python experiments.py table                              # README의 표
python figures.py                                        # README의 그림
```

| 파일 | 역할 |
|---|---|
| `kvsim.py` | 시뮬레이터와 정책 |
| `experiments.py` | 실험 설정, 실행, 비교, 표 |
| `figures.py` | 그림 |
| `extract_turns.py` | [Weka trace](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k)(569 MB)에서 `data/turns.json` 생성 |
| `test_kvsim.py` | 손으로 계산한 예제, token 수 검사, 정책이 미래를 보는지 검사 |

## 관련 연구

- [Continuum](https://arxiv.org/abs/2511.02230): 도구를 쓰는 동안 KV를 GPU에 유지
- [CONCUR](https://arxiv.org/abs/2601.22705): 동시에 실행하는 agent 수를 조절
- [CacheScout](https://arxiv.org/abs/2608.14624): agent의 KV를 prefetch하고, 기다리는 요청이 있으면 멈춤

여기의 정책은 이런 아이디어를 단순하게 옮긴 것입니다.

## 라이선스

[Apache License 2.0](LICENSE). 데이터의 출처와 변경 내용은 [NOTICE](NOTICE)에 있습니다.
