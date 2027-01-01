# P3: 실제 요청 도착 전 GPU KV 복구 실험 방법

## 고정 엔진의 실제 호출 경로
- Scheduler._prefetch_kvcache (managers/scheduler.py 4868–4880): queued real Req → linker.prefetch(req). 공개 API에서 별도 진짜 선복구 제어 메시지를 찾지 못했다. prefetch 명칭이 미래 요청 예측을 뜻하는 것이 아니다.
- UnifiedCacheLinkerWrapper.prefetch (mem_cache/unified_cache/unified_cache_linker.py 794–889): Req의 observed IDs, namespace, prefix probe, page hashes, CacheRequestHandle; lookup 및 anchor ref. _admit_prefetch 1122–1181은 eviction까지 수행할 수 있다. _start_prefetch_load 1182–1237은 slot 할당 후 backend Future를 제출한다. _finish_prefetch 1238–1311은 native future 종료 후 success이면 실제 radix KV를 insert하고 load-token counter를 올리며, discard면 ABORT하고 anchor ref를 해제한다. 완료되지 않은 private slots는 재사용할 수 없다 (prefetch_size, _cancel_prefetch, release_request).
- mooncake_direct_linker.py 594–610, 753–789: load queue에는 Future와 실제 transfers가 들어가고, load_all_layers 결과를 Future로 보내는 동작. Future success 이후 radix publish/probe를 확인하는 이유다.
- scheduler tick의 _process_hicache_events 및 cache check_hicache_events가 완료를 drain한다. Layer-wise request-owned load와 backend SSD→DRAM touch/prefetch 역시 VRAM resident-before-arrival와 별개이다. 해당 버전에서 GPU-ready pre-arrival public interface가 완성돼 있다고 주장하지 않는다. 고정 upstream commit과 함수/라인을 위에 명시했다. 별도의 원문 추출 및 코드 감사 로그는 공개하지 않는다.

## 실험 구현 경계
원본 engine checkout은 수정하지 않는다. P3 폴더의 sitecustomize import overlay로 Scheduler class의 세 entry point만 가로챈다. localhost-only, management auth는 매 실행 생성된 일회성 임의 key로 정상 인증하고 외부에는 제공하지 않는다. 기존 set_internal_state 숫자-only RPC는 본 실험에서 private command file로 전달하는 trigger다. 이는 프로덕션 서비스 API가 아니다.

실제 첫 turn의 완료 후 기록한 입력 IDs만 hint descriptor에 담는다. **제어 전용 내부 Req descriptor는 hash, prefix probe, CacheRequestHandle 계약 재사용을 위해 필요할 뿐** 사용자의 /generate 호출, scheduler waiting list 입장, model forward 또는 응답 생성을 하지 않는다. 미래 continuation token, 다음 도착 시각은 hint 메시지에 넣지 않았다. Native scheduler는 TP1에서만 사용했다. real demand는 이후 실제 별도 /generate로 같은 continuation을 보낸다.

한 번에 최대 hint 1개, 최대 2048 tokens; 페이지 64에 대해 free 슬롯이 2112 이상이고 real requests, native lookup/load, pending offload가 없을 때만 입장. 힌트된 prefix가 이미 resident면 skip. Native completion과 radix PROBE를 모두 확인한 뒤 ready. ready prefix는 보통 radix evictable resident이며 별도 GPU PIN이나 장시간 session ownership을 보장하지 않는다. 본실험에서 eviction이 적은 gap을 선택했을 뿐이다.

cancel/expiry/on-demand: loading 시 discard flag, native cancel 요청, native Future 종료 전에는 ticket/slot ownership을 해제하지 않는다. running transfer는 물리적으로 중단할 수 있다는 보장은 없다. 실제 demand는 synthetic 대기열에 들어가지 않고 scheduler 경로를 바로 진행한다. ready 시 TTL 만료 또는 다른 prefix 도착은 **정책 metadata만 release**; 공유 radix를 강제 제거하지 않는다. 따라서 이 TTL은 물리 KV eviction timeout이 아니다. 정상 native prefix key match로 잘못된 KV 사용을 막는다.

## 두 단계의 실제 GPU 실험
1. readiness-gated 기능 검증(attempt2): 원래 A를 실제 생성하고 pressure를 가해 external로 밀어낸 후 Linker-on native JIT baseline과 힌트를 비교. hint의 native publication 및 probe를 확인하고 나서 돌아오는 요청을 보냈다. 이 단계는 오직 실제 pre-arrival residency와 중복 load 부재를 증명한다. attempt1의 403은 원래 admin endpoint 보호 기능이 정상 작동한 것이다. attempt2 첫 script는 metadata의 생략된 storage=0 필드 때문에 verdict false로 출력했으나, raw Prometheus delta, GPU device hit 및 동일 output으로 독립 재검산한다.
2. fixed 500ms 비교: seed마다 새 서버+master에서 같은 초기 A, GPU hot, 3개의 pressure bank, 워밍 demand restoration, 같은 pressure를 재생한다. baseline/hint 모두 Linker-on DRAM, `load_mode=prefetch`, `prefetch_policy=wait_complete`. 기본 `layer_wise` 모드와 직접 비교하지 않았다. t0에 no-op poll 또는 hint. t0+400ms poll/metrics를 둘 다 수행. real continuation은 **ready 여부와 무관하게 t0+500ms**에 송신. A의 알려진 prior 2049-token input에서 정확히 2048 page-aligned KV; future request는 prior와 관측된 output 및 새로운 테스트 token으로 구성. 사전에 알고 있는 cache key만 hint하고 실제 도착은 독립적 실험 조건이다. baseline과 hint의 pre-arrival counter, 실제 arrival 뒤 counter, device hit, 동일 prompt/출력, pre-arrival timestamp, 실제 client offset, 동일 pre-hint allocator free 비교.
3. 작은 failure-mode 검증: duplicate, cancel/drain, short TTL, mismatch, demand overlap. 정책 unit tests와 실제 GPU control test를 명확히 구분한다.

## 한계
RTX 3080 GDDR6X / Qwen3-0.6B / 8192 GPU L1 / localhost Mooncake DRAM / single host TP1. SSD가 없다는 뜻은 아니지만 이 실험은 DFS와 물리 SSD 전송, 네트워크, official Weka throughput, 미래 사용자 도착/재사용 예측의 정확성 및 정책 경쟁 우위를 검증하지 않았다. Native GPU-ready load 2048 logical tokens은 물리 전송 bytes가 아니다. GPU 리소스를 idle 상태에서 선점하거나 실제 demand와 경쟁하는 경우에 이득을 보장하지 않는다. 같은 prefix에서 hint가 일찍 도착하는 이상적 기능 feasibility/microbenchmark다.

## 최신 upstream과 겹치는 부분 (2027-01-01 확인)
- [SGLang #54180](https://github.com/sgl-project/sglang/pull/54180): 현재 PR 개요는 도구 호출 중 외부 backend의 KV를 SSD→DRAM으로 올리는 기능이다. 초기 GPU PIN/scheduler 변경은 현재 설명상 빠졌고, GPU allocation/scheduling은 원래 경로를 유지한다. RFC의 과거/최신 댓글과 PR의 실제 수정 범위를 혼동하지 않는다.
- [SGLang #45189](https://github.com/sgl-project/sglang/issues/45189): session-aware orchestrator의 RFC와 제안된 테스트 결과/PR 링크. RFC만으로 현재 고정 commit의 기능이라고 판단하지 않는다.
- [SGLang #56242](https://github.com/sgl-project/sglang/pull/56242): owned load는 이미 도착해 대기 중인 request의 device slots를 예약하고 forward 전 restore를 시도하는 더 강한 실제 설계 후보다. 사용자 요청 전 hint와 다르지만 향후 공정한 baseline으로 비교해야 한다. 이 PR이 고정 commit에 포함된 것으로 보지 않는다.
- [Dynamo #17755](https://github.com/ai-dynamo/dynamo/issues/17755): 미래 inference를 위해 worker radix를 미리 데우는 RFC가 있으므로 GPU warmup이라는 아이디어 자체의 독창성은 주장하지 않는다. 이 실험은 실제 SGLang pinned code에서 받는 hint, 슬롯 안전 및 응답 read 제거의 가능성을 국소 확인한 것이다.
