# P3: 요청이 오기 전에 KV를 GPU로 올릴 수 있을까

RTX 3080 10 GiB · Qwen3-0.6B BF16 · Mooncake 외부 DRAM · SGLang `74f837ad` · 2027-01-01

## 결과: 요청 전에 올린 KV를 실제 요청이 그대로 썼다

고정한 SGLang 버전의 Mooncake Direct Linker로, 이미 관측한 prefix의 KV 2,048 tokens를 실제 요청이 오기 전에 외부 DRAM에서 GPU로 올렸다. 뒤이어 도착한 요청은 이 KV를 GPU에서 바로 재사용했다(device hit 2,048, storage hit 0). 복구는 로컬 scheduler overlay가 native 복구 경로를 호출해 시작하고, hint에는 이전 turn의 입력만 담는다.

요청이 500ms 뒤에 도착하는 3개 대응 실험에서 TTFT는 181–193ms에서 70–86ms로 줄었다(대응 차 중앙값 **111.1ms**, 범위 97.6–113.4ms). 두 조건 모두 같은 2,048 tokens를 읽었고, 사전 복구는 그 읽기를 요청 도착 전으로 옮겼다. hint 뒤 95–174ms에 준비가 끝났고, 실제 요청은 그로부터 323–403ms 뒤에 도착했다.

## 실험 구성

1. A의 첫 turn을 생성해 page에 맞춘 2,048 tokens의 KV를 만든다.
2. 서로 겹치지 않는 pressure bank를 재생해 A의 KV를 GPU에서 밀어낸다. 이 KV는 외부 DRAM(L3)에 남는다.
3. t0에 JIT 조건은 빈 poll을, 사전 복구 조건은 A의 이전 입력을 담은 hint를 보낸다.
4. 준비 여부와 관계없이 t0+500ms에 실제 continuation 요청을 보낸다.

두 조건 모두 Linker ON, 같은 외부 DRAM, `load_mode=prefetch`, `prefetch_policy=wait_complete`를 쓴다. JIT는 요청이 큐에 들어온 뒤 native Linker가 읽고, 사전 복구는 같은 읽기를 hint 시점에 시작한다. 기본 `layer_wise` 모드와의 비교는 [E1](../e1/README.md)에 있다.

seed마다 새 서버와 저장소에서 같은 초기 상태를 만들고, 측정 전에 warm-up을 거친다. `analyze.py`는 두 조건의 입력·출력·초기 빈 슬롯이 같은지, hint lookup부터 실제 POST 직전까지 prefill과 decode가 비어 있는지를 원시 로그로 확인했다.

## 대응 결과

| Seed | JIT TTFT (ms) | 사전 복구 TTFT (ms) | 감소 (ms) | t0→첫 token, JIT / 사전 (ms) | 준비 후 도착까지 (ms) | 총 복구, JIT / 사전 (tokens) | 도착 후 복구, JIT / 사전 (tokens) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 192.7 | 79.2 | 113.4 | 697.4 / 580.2 | 323.1 | 2048 / 2048 | 2048 / 0 |
| 1 | 184.0 | 86.4 | 97.6 | 684.6 / 588.9 | 386.0 | 2048 / 2048 | 2048 / 0 |
| 2 | 180.9 | 69.9 | 111.1 | 683.5 / 570.1 | 403.0 | 2048 / 2048 | 2048 / 0 |

t0부터 첫 token까지의 시간도 대응 차 중앙값 113.4ms만큼 줄었다.

| Seed / 조건 | hint 전 빈 슬롯 | 실제 도착 시각 (t0+ms) | storage 대기 (ms) | device hit | storage hit |
|---|---:|---:|---:|---:|---:|
| 0 / JIT | 2560 | 504.8 | 108.1 | 0 | 2048 |
| 0 / 사전 복구 | 2560 | 500.9 | 0.0 | 2048 | 0 |
| 1 / JIT | 2560 | 500.6 | 99.4 | 0 | 2048 |
| 1 / 사전 복구 | 2560 | 502.5 | 0.0 | 2048 | 0 |
| 2 / JIT | 2560 | 502.6 | 97.1 | 0 | 2048 |
| 2 / 사전 복구 | 2560 | 500.3 | 0.0 | 2048 | 0 |

복구량은 Linker의 논리 token counter 값이다. 모델 KV 형식(114,688 B/token)으로 환산하면 2,048 tokens는 224 MiB다.

## 취소·만료·다른 prefix 검사

실제 native 경로에서 네 가지 경우를 확인했고, 모두 통과했다.

| 검사 | 상황 | 결과 |
|---|---|---|
| `duplicate_cancel` | 같은 prefix의 hint를 두 번 보내고, 읽는 중에 취소 | 두 번째 hint는 duplicate로 처리. 취소 뒤 publish 0, 빈 슬롯은 처음 값으로 돌아옴. 이후 요청이 2,048 tokens를 직접 읽음 |
| `expiry_loading` | 읽는 중에 TTL(0.01초)이 끝남 | 만료 취소, publish 0, 빈 슬롯은 처음 값으로 돌아옴. 이후 요청이 2,048 tokens를 직접 읽음 |
| `ready_mismatch` | 준비가 끝난 뒤 다른 prefix의 요청이 도착 | 준비된 2,048 tokens는 그대로 있고, 다른 요청은 cached 0으로 처음부터 계산 |
| `demand_priority_loading` | hint를 읽는 중에 다른 cold 요청이 도착 | hint를 취소해 publish 0. 이후 A가 돌아와 2,048 tokens를 직접 읽음 |

정책 상태 머신 unit test 9개(`test_policy.py`)도 통과한다: capacity, demand busy, duplicate, cancel drain, expiry drain, ready match, mismatch, demand loading, expired ready. unit test는 정책 로직을, 위 네 검사는 실제 GPU 경로를 확인한다.

취소는 큐에서 기다리는 Future에 적용되고, 이미 시작한 읽기는 끝난 뒤 slot을 돌려받는다. 준비된 KV는 일반 radix 항목으로 남아 정상 prefix 일치로만 재사용되며, TTL이 끝나면 정책 ticket만 정리된다. 세션 단위 pin과 여러 세션의 동시 hint는 본선 설계에서 다룬다.

## 관련 구현과의 관계

- [SGLang #54180](https://github.com/sgl-project/sglang/pull/54180): 도구 호출 중 외부 backend의 KV를 SSD에서 DRAM으로 올리는 hint다. P3는 그다음 단계인 DRAM→GPU 준비를 다룬다.
- [SGLang #56242](https://github.com/sgl-project/sglang/pull/56242): owned load는 이미 도착해 큐에 있는 요청의 읽기를 전용 slot으로 받는다. 요청 전 hint와 함께 놓고 비교할 강한 기준선이다.
- [Dynamo #17755](https://github.com/ai-dynamo/dynamo/issues/17755): worker의 radix를 미리 데우는 RFC다. GPU warmup이라는 아이디어는 여기에도 있고, P3가 보여 준 것은 고정 SGLang 코드에서 hint를 받아 slot 안전을 지키며 요청 경로의 읽기를 없애는 구체적인 경로다.

고정 코드의 호출 경로와 관련 구현의 범위는 [METHOD.md](METHOD.md)에 정리했다.

## 범위와 다음 단계

RTX 3080, Qwen3-0.6B, 외부 DRAM, TP1에서, 같은 prefix가 다시 쓰이고 서버가 한가하며 빈 슬롯이 넉넉한 조건으로 측정했다. 다음 단계는 요청 경합([P4](../p4/REPORT.md)), 기본 모드 비교([E1](../e1/README.md)), 사용 전 퇴출, request-owned 방식과의 비교, 공식 SSD/AgentX Weka 환경이다.

## 파일

- `METHOD.md`, `environment.txt`: 고정 엔진의 호출 경로, 실험 방법, 실행 환경
- `fixed-individual.csv`, `fixed-pairs.csv`: 측정한 대응 결과
- `fixed.py`, `controls.py`, `run_fixed.sh`, `fixed_all.sh`, `run_controls.sh`, `overlay/`: 실험 코드
- `analyze.py`: 원시 로그로 CSV를 만드는 검사 코드. 공개 CSV의 통계는 상위 폴더의 `verify_csv.py`로 다시 계산한다.
- `test_policy.py`: 정책 unit test (`python -m unittest -v test_policy`)

<details>
<summary>실행 기록</summary>

- 본 실험 전에, 준비 완료를 확인한 뒤 요청을 보내는 기능 확인(attempt2)을 했다. native 완료와 radix probe로 2,048 tokens를 요청 14.3ms 전에 확인했고, 이후 요청의 Linker 복구량은 0이었다. 같은 조건의 JIT는 도착 뒤 2,048 tokens를 읽었다.
- attempt1은 관리 endpoint의 인증 보호로 403을 받았다. 이후 실행마다 만든 일회성 key로 인증해 진행했다.
- attempt2의 첫 판정 script는 metadata에서 생략된 `storage=0` 필드를 오류로 읽어 false를 냈다. 원시 SSE와 Prometheus delta, device hit, 동일 출력으로 다시 확인했고, 첫 출력은 그대로 보존했다.

</details>
