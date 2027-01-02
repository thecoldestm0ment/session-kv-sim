# P3 방법: 요청 도착 전 GPU KV 복구

고정 엔진은 SGLang `74f837ad3689fcee089470b3113fae33b60730c5`와 Mooncake transfer engine 0.3.14다. 실행 환경 전체는 `environment.txt`에 있다.

## 고정 SGLang의 복구 경로

이 버전에서 Linker 복구는 큐에 들어온 실제 `Req`에서 시작한다. 여기서 prefetch는 큐에 있는 요청의 KV를 forward 전에 읽는다는 뜻이다.

- `Scheduler._prefetch_kvcache` (`managers/scheduler.py` 4868–4880): 큐에 들어온 `Req`로 `linker.prefetch(req)`를 부른다.
- `UnifiedCacheLinkerWrapper.prefetch` (`mem_cache/unified_cache/unified_cache_linker.py` 794–889): 요청의 관측된 ID, namespace, prefix probe, page hash로 `CacheRequestHandle`을 만들고 lookup과 anchor ref를 잡는다.
  - `_admit_prefetch` (1122–1181): 필요하면 eviction까지 해서 공간을 확보한다.
  - `_start_prefetch_load` (1182–1237): slot을 할당하고 backend Future를 제출한다.
  - `_finish_prefetch` (1238–1311): Future가 성공하면 KV를 radix에 넣고 load-token counter를 올린다. 버릴 때는 ABORT하고 anchor ref를 푼다. 진행 중인 private slot은 Future가 끝날 때까지 묶여 있다(`prefetch_size`, `_cancel_prefetch`, `release_request`).
- `mooncake_direct_linker.py` (594–610, 753–789): load queue에 Future와 transfer를 넣고, `load_all_layers` 결과를 Future로 돌려준다. 그래서 Future 성공 뒤 radix publish와 probe로 준비를 확인한다.
- scheduler tick의 `_process_hicache_events`와 cache의 `check_hicache_events`가 완료 이벤트를 처리한다.

layer-wise request-owned load와 backend의 SSD→DRAM touch/prefetch는 도착 전 GPU 준비와 다른 경로다. 이 버전의 공개 interface는 큐에 들어온 요청을 복구하므로, P3는 아래 overlay로 도착 전 복구를 연다.

## overlay가 하는 일

SGLang 원본 checkout은 그대로 두고, P3 폴더의 `sitecustomize` import overlay가 `Scheduler`의 세 진입점을 가로챈다.

- 제어 메시지는 localhost에서만 받는다. 관리 endpoint는 실행마다 만든 일회성 key로 인증한다. 기존 `set_internal_state`의 숫자 RPC가 private command file을 읽으라는 trigger 역할을 하는, 실험용 제어 경로다.
- hint는 첫 turn이 끝난 뒤 기록한 입력 ID만 담는다.
- overlay는 hash, prefix probe, `CacheRequestHandle` 계약을 그대로 쓰기 위해 제어 전용 내부 `Req`를 만든다. 이 `Req`는 native 복구 경로에만 전달된다. 실제 요청은 그 뒤 별도의 `/generate`로 같은 continuation을 보낸다.
- native scheduler는 TP1로 실행했다.

## hint 입장 조건과 상태

- 한 번에 hint 1개, 최대 2,048 tokens를 받는다.
- 입장 조건: page 64 기준 빈 슬롯 2,112 이상, 그리고 실제 요청·native lookup/load·pending offload가 모두 비어 있을 때. 이미 GPU에 있는 prefix는 건너뛴다.
- 준비 완료: native 완료와 radix PROBE를 모두 확인한 시점이다.
- 준비된 prefix는 일반 radix 항목(evictable)으로 남는다. 본 실험은 퇴출이 적은 500ms 구간을 택했고, 세션 단위 pin은 본선에서 다룬다.
- 읽는 중에 취소·만료·실제 요청이 생기면 discard flag를 세우고 native cancel을 요청한다. ticket과 slot은 native Future가 끝난 뒤 돌려준다. 시작한 전송은 끝까지 진행된다. 실제 요청은 정책 대기열 대신 scheduler 경로로 바로 간다.
- 준비 뒤 TTL이 끝나거나 다른 prefix가 도착하면 정책 metadata만 정리하고, 공유 radix의 KV는 그대로 둔다. 따라서 TTL은 정책 ticket의 유효기간이다. KV는 정상 native prefix key가 일치할 때만 재사용된다.

## 실험 절차

1. **기능 확인(attempt2).** A를 생성하고 pressure로 외부에 밀어낸 뒤, Linker ON native JIT와 hint를 비교했다. hint의 native publish와 probe를 확인한 다음 돌아오는 요청을 보내, 도착 전 GPU 상주와 중복 복구 0을 확인했다.
2. **고정 500ms 비교.** seed마다 새 서버와 master에서 같은 초기 A, GPU hot 상태, pressure bank 3개, warm-up 복구, 같은 pressure를 재생한다. 두 조건 모두 Linker ON DRAM, `load_mode=prefetch`, `prefetch_policy=wait_complete`를 쓴다(기본 `layer_wise`와의 비교는 [E1](../e1/README.md)). t0에 no-op poll 또는 hint를 보내고, t0+400ms에 두 조건 모두 poll과 metrics를 기록한다. 실제 continuation은 준비 여부와 관계없이 t0+500ms에 보낸다. 복구 대상은 A의 이전 입력 2,049 tokens 중 page에 맞춘 2,048 tokens다. 다음 요청은 이전 입력, 관측한 출력, 새 테스트 token으로 만든다. 두 조건의 도착 전·후 counter, device hit, prompt와 출력, 도착 전 timestamp, client offset, hint 전 빈 슬롯을 비교한다.
3. **실패 경우 검사.** 중복, 취소와 drain, 짧은 TTL, prefix 불일치, demand 겹침을 실제 GPU 제어 경로에서 확인하고, 정책 unit test는 따로 실행한다.

## 범위

RTX 3080 GDDR6X, Qwen3-0.6B, GPU L1 8,192 slots, localhost Mooncake DRAM, 단일 host TP1에서, 같은 prefix의 hint가 일찍 오는 이상적인 조건으로 기능과 지연을 잰 microbenchmark다. 복구량 2,048은 논리 token 수다. 물리 SSD와 분산 저장소 전송, 네트워크, 공식 Weka 처리량, 도착과 재사용 예측의 정확도, 실제 요청과 경쟁할 때의 손익은 [P4](../p4/REPORT.md)와 본선에서 다룬다.

## 관련 구현 (2027-01-01 확인)

- [SGLang #54180](https://github.com/sgl-project/sglang/pull/54180): 현재 PR 설명은 도구 호출 중 외부 backend의 KV를 SSD→DRAM으로 올리는 기능이다. 초기의 GPU PIN과 scheduler 변경은 현재 설명에서 빠졌고, GPU 할당과 스케줄링은 원래 경로를 따른다. RFC 댓글과 PR의 실제 수정 범위를 구분해 읽었다.
- [SGLang #45189](https://github.com/sgl-project/sglang/issues/45189): session-aware orchestrator의 RFC와 관련 테스트, PR 링크가 있다. 고정 commit의 기능은 코드로 확인했다.
- [SGLang #56242](https://github.com/sgl-project/sglang/pull/56242): owned load는 이미 도착해 대기 중인 요청의 device slot을 예약하고 forward 전에 복구한다. 요청 전 hint와는 시작 시점이 다르고, 본선에서 공정하게 비교할 기준선이다. 확인한 날 기준으로 open 상태인 PR이다.
- [Dynamo #17755](https://github.com/ai-dynamo/dynamo/issues/17755): 미래 inference를 위해 worker의 radix를 미리 데우는 RFC다. P3는 고정 SGLang 코드에서 hint 수신, slot 안전, 요청 경로의 읽기 제거를 직접 확인한 실험이다.
