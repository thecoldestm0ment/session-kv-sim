# P4: 먼저 가져올까, 요청을 기다릴까

RTX 3080 10 GiB · Qwen3-0.6B BF16 · Mooncake 외부 DRAM → GPU · 측정 54회, 대응 비교 18개

## 결과: 조건마다 유리한 정책이 달랐다

[P3](../p3/REPORT.md)에서 요청 전에 KV를 GPU로 올릴 수 있음을 확인했다. P4는 **어떤 hint를 받아들일지**를 JIT, Always, Selective 세 정책으로 비교했다.

- **여유가 있고 hint가 맞으면 사전 복구가 TTFT를 줄였다.** 여유·적중 2K에서 JIT 189.3ms, Always 86.0ms, Selective 83.4ms였다.
- **여유가 빠듯하면 Selective는 맞는 hint까지 보류했다.** 빠듯·적중 2K에서 Selective는 221.0ms로, Always보다 132.0ms 느렸다(대응 차 중앙값).
- **hint가 틀리면 받아들인 만큼 KV를 헛되이 올렸다.** 여유·오보에서는 Always와 Selective 모두 2,048 tokens를 올렸고, 그 KV는 측정 구간이 끝날 때까지 사용되지 않았다.
- **다른 요청과 겹치면 Always가 가장 느렸다.** 경합 조건에서 복귀 A의 Always−JIT는 +139.9, +118.0, +218.3ms였다.
- **과거 복구 비용 gate는 1K에서 반대로 작동했다.** 여유·적중 1K에서 Selective는 P1 비용표를 근거로 hint를 거절했고, Always보다 57.9ms 느렸다.

같은 동작을 한 비교에서도 TTFT 차이의 절댓값 중앙값은 40.1ms였다. 작은 차이는 이러한 실행 간 편차와 seed별 방향을 함께 고려해 해석한다. 좋은 정책은 메모리 여유, hint의 정확도, 읽기 경합을 함께 본다. 본선 정책은 이 세 가지를 입력으로 삼는다.

## 세 정책

| 정책 | hint를 받으면 |
|---|---|
| JIT | hint 이벤트만 기록한다. 실제 요청이 오면 기본 Linker가 복구한다. |
| Always | 공통 안전 조건을 통과한 hint를 모두 native prefetch에 넘긴다. |
| Selective | Always의 조건에 미리 고정한 gate 두 개를 더한다. 해당 길이에서 P1의 DRAM JIT 복구가 재계산보다 유리하고, 복구 뒤 빈 슬롯이 1,088 이상 남아야 한다. |

세 정책은 같은 Linker, 모델, 안전 장치, 실제 요청, 로컬 hint RPC 비용을 쓴다. 읽는 중에 실제 요청이 오면 취소를 요청하고 drain하며, publish된 KV는 일반 radix 항목이 된다.

1,088은 P2의 1,025-token cold 요청을 64-token page로 올림한 예시 여유량이다. P1 수치(1K −46.8ms, 2K +99.5ms)는 비공개 선행 측정에서 얻은 요청 후 복구와 재계산의 과거 중앙값 차이로, 이번 실험에서 검증할 가정이다. 정책의 입력은 이전 prefix 길이, 측정한 빈 슬롯, 고정한 과거 표뿐이다. 계획 전체는 측정 전에 [PREREG.md](PREREG.md)로 고정했다.

## 실험 설계

- 각 셀은 새 SGLang/Mooncake 프로세스로 시작한다. A를 생성해 재사용을 확인하고, 겹치지 않는 bank로 GPU에서 밀어낸다. 측정 전에 실제 JIT와 같은 입력 shape로 warm-up하고 다시 밀어낸다.
- 여유 조건은 측정 전에 native radix eviction으로 빈 슬롯을 4,096 이상 만든다. 빠듯 조건은 pressure 뒤의 자연 상태를 그대로 쓴다.
- 세 정책은 같은 seed와 초기 상태로 짝짓고, 실행 순서는 셀과 seed마다 돌린다. 한 trial은 하나의 대응 실행이다.
- 대기가 긴 셀은 t0+500ms에 A(적중) 또는 다른 prefix의 C(오보)를 보낸다. 경합 셀은 bank에서 만들어 둔 B(1,024-token 외부 prefix)를 +30ms에, A를 +65ms에 보낸다. 전송 시각은 준비 여부와 관계없이 별도 thread에 미리 정해 둔다.
- 각 요청은 greedy로 출력 1 token을 낸다. 세 정책의 prompt와 출력이 같은 셀만 대응 비교에 넣었다.
- 측정 54회에서 만든 18개 대응 비교가 모두 입력·출력·초기 빈 슬롯 검사를 통과했다. 파일럿 2회와 초기 상태 사전검사에서 멈춘 시도 1회는 주 결과와 따로 기록했다([PREREG.md](PREREG.md)의 fixture 기록).

## TTFT 결과

TTFT는 클라이언트가 POST를 보내기 시작해 첫 출력 token의 SSE를 읽을 때까지의 시간이다. 표의 값은 seed별 정책 중앙값(ms)이고, Δ는 같은 seed 안에서 뺀 차의 중앙값이다. Δ가 양수면 Selective가 더 빠르다. 두 중앙값은 계산 방식이 달라, 표의 값끼리 뺀 차가 Δ와 조금 다를 수 있다.

| 조건 / 요청 | 짝 수 | JIT | Always | Selective | Δ JIT−Sel | Δ Always−Sel |
|---|---:|---:|---:|---:|---:|---:|
| 여유·적중 2K / A | 3 | 189.3 | 86.0 | 83.4 | 105.8 | -5.5 |
| 빠듯·적중 2K / A | 3 | 189.9 | 89.0 | 221.0 | -37.8 | -132.0 |
| 여유·오보 2K → C / C | 3 | 221.0 | 245.4 | 254.6 | -33.5 | -9.2 |
| 빠듯·오보 2K → C / C | 3 | 253.1 | 241.8 | 225.1 | 33.3 | 21.9 |
| 빠듯·B와 A 경합 / B | 3 | 178.6 | 229.2 | 123.4 | 46.2 | 108.5 |
| 빠듯·B와 A 경합 / A | 3 | 149.7 | 289.6 | 209.3 | -50.7 | 89.2 |
| 여유·적중 1K / A | 3 | 114.9 | 77.1 | 122.5 | -9.2 | -57.9 |

## 복구량: 같은 TTFT라도 옮긴 양이 다르다

각 칸은 JIT / Always / Selective 순서의 중앙값(tokens)이다.

- **총 publish:** native Linker가 publish에 성공한 논리 counter의 차이.
- **demand의 storage hit:** 실제 요청 metadata의 storage hit 합. 요청이 의존한 외부 KV 양을 나타낸다.
- **구간 중 미사용 hint:** publish됐지만 이 실험의 마지막 응답까지 쓰이지 않은 양. 세션이 나중에 돌아오면 쓰일 수 있다.

취소된 전송은 publish counter 밖에 있으므로, 이 표는 publish 기준의 양을 보여 준다.

| 조건 | 총 publish | demand의 storage hit | 구간 중 미사용 hint |
|---|---:|---:|---:|
| 여유·적중 2K | 2048 / 2048 / 2048 | 2048 / 0 / 0 | 0 / 0 / 0 |
| 빠듯·적중 2K | 2048 / 2048 / 2048 | 2048 / 0 / 2048 | 0 / 0 / 0 |
| 여유·오보 2K → C | 0 / 2048 / 2048 | 0 / 0 / 0 | 0 / 2048 / 2048 |
| 빠듯·오보 2K → C | 0 / 2048 / 0 | 0 / 0 / 0 | 0 / 2048 / 0 |
| 빠듯·B와 A 경합 | 3072 / 3072 / 3072 | 3072 / 3072 / 3072 | 0 / 0 / 0 |
| 여유·적중 1K | 1024 / 1024 / 1024 | 1024 / 0 / 1024 | 0 / 0 / 0 |

모델의 KV 형식은 28 layers × 8 KV heads × 128 × K/V 2 × BF16 2B = **114,688 B/token**이다. 논리 2,048 tokens는 224 MiB, 1,024 tokens는 112 MiB에 해당한다(token counter를 모델 형식으로 환산한 값).

## 조건별 해석

- **빠듯 + 오보:** Always는 2,048 tokens를 올렸고, 다른 prefix를 가진 C는 해당 측정 구간에서 그 KV를 사용하지 않았다. Selective의 0은 같은 빈 슬롯 상태의 hint를 모두 보류한 결과다.
- **같은 빠듯 + 적중:** Always−Selective가 −132.0ms다. 빈 슬롯 gate가 맞는 hint도 보류했다.
- **여유 + 오보:** Selective도 2,048 tokens를 올려 두었다. 빈 슬롯이 넉넉해도 hint의 정확도는 따로 판단해야 한다.
- **1K 비용 gate:** P1에서 요청 후 복구가 재계산보다 비쌌던 1K hint를 거절했고, 실제 적중에서 Always−Selective는 −57.9ms였다. 사전 복구의 가치는 요청 후 복구 비용과 다른 기준으로 재야 한다.
- **경합:** 9회 모두 두 실제 요청이 첫 token 전에 시간상 겹쳤고, Always의 native 읽기 도중 취소가 3회 있었다. Always는 hint 2,048 tokens를 발행했지만 publish는 0이었고, A는 도착한 뒤 다시 읽었다. 실험 overlay의 실제 요청 우선 취소 규칙과, 시작한 native 읽기가 끝까지 진행되는 구조가 함께 작용했다. 이 실험은 두 요청의 시간상 겹침과 외부 캐시 사용을 확인했고, 저장장치 대역폭 경쟁과 취소된 읽기의 물리 바이트는 본선에서 별도 계측으로 나눈다.

## 잡음 확인

- **같은 동작끼리의 차이:** 두 정책이 같은 일을 한 요청(둘 다 보류하거나 둘 다 publish하고, 발행·복구·demand 양이 같음)에서도 대응 TTFT 차의 절댓값 중앙값은 40.1ms, 범위 0.8–74.7ms였다(요청 21개, 같은 셀의 요청이 함께 들어 있음). 단일 GPU의 실행 간 편차와 제어 오버헤드의 크기를 보여 주는 값이다. `action-equivalent.csv`
- **도착 시각 오차:** 실행별 최대 송신 오차의 중앙값은 0.7ms, 최댓값은 56.7ms였다. 설정 시각보다 25ms 이상 늦은 요청이 한 정책에라도 있었던 셀은 4개(seed 0 wide_hit, seed 1 wide_smallhit, seed 2 wide_hit, seed 2 wide_wrong)이고, 이 셀들도 주 분석에 포함했다. `schedule-diagnostic.csv`
- **초기 빈 슬롯:** 2,560–5,376. 요청별·seed별 값은 공개 CSV에 있다.

## 범위와 다음 단계

GPU 1개, 소형 모델 1개, 짧은 생성, 통제한 도구 간격, seed 3개로 측정했다. 평균·꼬리 성능, 물리 SSD bytes, 최적 gate, 실제 workload에서의 발생 빈도는 본선에서 공식 AgentX Weka와 SSD 환경으로 잰다. 실제 요청을 우선하는 방식과 읽기 예약·취소의 설계가 다음 과제다.

## 재현과 파일

- `PREREG.md`: 측정 전에 고정한 계획과, 경합 셀의 fixture 변경 기록
- `run_matrix.py`, `resume.py`, `run.sh`, `run_fixture2.sh`: 실행 행렬과 runner. 경합 셀은 `run_fixture2.sh`를 쓴다.
- `p4.py`, `p4_fixture2.py`: 요청 생성과 측정
- `overlay/`: 실험 gate와 제어 경로
- `analyze.py`: 원시 로그로 CSV를 만드는 코드. 원시 로그 검사 결과는 `ANALYSIS_VERIFICATION.txt`에 있다(54회 모두 통과).
- `runs.csv`, `individual.csv`, `triples.csv`, `summary.csv`, `action-equivalent.csv`, `schedule-diagnostic.csv`: 기록한 결과. 상위 폴더의 `verify_csv.py`가 공개 CSV로 통계를 다시 계산한다.
- `inherited-env.txt`: P3에서 이어받은 실행 환경
