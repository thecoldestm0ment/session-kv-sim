#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"; project="$(dirname "$root")";cd "$project"
mode="$1";seed="$2";case="$3";idx="$4";group="$5";[[ "$mode" =~ ^(jit|always|select)$ ]];run="$root/runs/${group}_s${seed}_${case}_${mode}";mkdir "$run";mkdir "$run/control";export POLICY_ARM="$mode"
export SGLANG_ADMIN_API_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(24))')"
export P3_CONTROL_DIR="$run/control" PYTHONPATH="$root/overlay${PYTHONPATH:+:$PYTHONPATH}"
server_port=$((32100+idx));rpc=$((52200+idx*2));mon=$((rpc+1))
free=$(df --output=avail -B1 "${DISK_GUARD_PATH:-$PWD}"|tail -1);test "$free" -gt 11811160064
printf '%s\n' "$free" > "$run/C_free_before.bytes"
export PATH="$PWD/.venv/bin:$PATH"
export LD_LIBRARY_PATH="$PWD/deps/root/usr/lib/x86_64-linux-gnu:$PWD/deps/cuda12/nvidia/cuda_runtime/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export CPLUS_INCLUDE_PATH="$PWD/deps/openssl/root/usr/include:$PWD/deps/openssl/root/usr/include/x86_64-linux-gnu"
export LIBRARY_PATH="$PWD/deps/openssl/root/usr/lib/x86_64-linux-gnu"
export TORCH_EXTENSIONS_DIR="$PWD/evidence/torch-extensions" MAX_JOBS=2 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 CUDA_VISIBLE_DEVICES=0 HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
python - "$server_port" "$rpc" "$mon" <<'PY'
import socket,sys
for p in sys.argv[1:]:
 with socket.socket() as sock:sock.bind(('127.0.0.1',int(p)))
PY
args=(--model-path "${MODEL_PATH:?set MODEL_PATH to local Qwen3-0.6B snapshot}" --host 127.0.0.1 --port "$server_port" --tp-size 1 --page-size 64 --max-total-tokens 8192 --max-running-requests 2 --chunked-prefill-size 2048 --mem-fraction-static 0.75 --disable-decode-cuda-graph --disable-prefill-cuda-graph --attention-backend triton --sampling-backend pytorch --enable-cache-report --enable-metrics)
mpid="";spid=""; guard=""
stop_owned(){ local pid="$1"; if [[ -n "$pid" ]];then kill -- "-$pid" 2>/dev/null || true;for _ in $(seq 1 24);do if ! kill -0 -- "-$pid" 2>/dev/null;then break;fi;sleep .25;done; if kill -0 -- "-$pid" 2>/dev/null;then kill -KILL -- "-$pid" 2>/dev/null || true;fi;wait "$pid" 2>/dev/null||true;fi; }
cleanup(){ if [[ -n "$guard" ]]; then kill "$guard" 2>/dev/null||true;wait "$guard" 2>/dev/null||true;fi; stop_owned "$spid";stop_owned "$mpid"; };trap cleanup EXIT
if true;then
if [[ "$mode" == dfs ]];then
export MOONCAKE_ENABLE_DFS=1 MOONCAKE_DFS_ROOT_DIR="$root/new-dfs-shards" MOONCAKE_DFS_FS_ADAPTER=posix MOONCAKE_DFS_SHARD_COUNT=1 MOONCAKE_DFS_SHARD_CAPACITY=2147483648 MOONCAKE_DFS_ALIGNMENT=4096 MOONCAKE_DFS_SINGLE_TENANT=true MOONCAKE_OFFLOAD_STORAGE_BACKEND_DESCRIPTOR=distributed_storage_backend MOONCAKE_OFFLOAD_FILE_STORAGE_PATH="$root/new-file-storage"
mkdir -p "$MOONCAKE_DFS_ROOT_DIR" "$MOONCAKE_OFFLOAD_FILE_STORAGE_PATH"
fi
cfg=$(python - dram "$rpc" <<'PY'
import json,os,sys
m=sys.argv[1]
assert m in ('dfs','dram','layer')
c=dict(load_mode='layer_wise' if m=='layer' else 'prefetch',prefetch_policy='wait_complete',local_hostname='127.0.0.1',metadata_server='P2PHANDSHAKE',master_server_address='127.0.0.1:'+sys.argv[2],protocol='tcp',global_segment_size='2gb',local_buffer_size=134217728)
if m=='dfs':c.update(global_segment_size=0,local_buffer_size=536870912,replica_num=0,dfs_replica_num=1,check_server=False,enable_ssd_offload=True,ssd_offload_path=os.environ['MOONCAKE_OFFLOAD_FILE_STORAGE_PATH'])
print(json.dumps(c))
PY
)
echo "$cfg" > "$run/config.json"
setsid mooncake_master --rpc_address=127.0.0.1 --rpc_port="$rpc" --metrics_host=127.0.0.1 --metrics_port="$mon" --eviction_high_watermark_ratio=0.95 >"$run/master.log" 2>&1 & mpid=$!
sleep 1;kill -0 "$mpid"
args+=(--enable-unified-cache-external-linker --unified-cache-external-linker-backend mooncake --unified-cache-external-linker-config "$cfg")
fi
nvidia-smi --query-gpu=name,memory.used,utilization.gpu,temperature.gpu --format=csv > "$run/gpu-before.csv"
printf '%q ' python -m sglang.launch_server "${args[@]}" > "$run/launch.txt"
setsid python -m sglang.launch_server "${args[@]}" > "$run/server.log" 2>&1 & spid=$!
# Continuation uses no DFS. Monitor C free while running and terminate only this server/master if approaching the hard floor.
(while sleep 1;do f=$(df --output=avail -B1 "${DISK_GUARD_PATH:-$PWD}"|tail -1);printf '%s %s\n' "$(date -Is)" "$f" >> "$run/C_guard.log"; if ((f < 11381663334)); then echo "C_GUARD_STOP $f" >> "$run/C_guard.log";kill -- "-$spid" 2>/dev/null || true; if [[ -n "$mpid" ]];then kill -- "-$mpid" 2>/dev/null||true;fi;exit 2;fi;done)& guard=$!

for i in $(seq 1 100); do if curl -fsS --max-time 1 "http://127.0.0.1:$server_port/health" >/dev/null 2>&1;then break;fi; if ! kill -0 "$spid" 2>/dev/null;then tail -20 "$run/server.log";exit 3;fi;sleep 1;done
curl -fsS --max-time 3 "http://127.0.0.1:$server_port/health" >/dev/null
if true;then curl -fsS --max-time 5 "http://127.0.0.1:$mon/metrics" > "$run/master-before.prom";fi
python "$root/p4_fixture2.py" "$mode" "$seed" "$case" "$server_port" "$run" | tee "$run/bench.log"
if true;then curl -fsS --max-time 5 "http://127.0.0.1:$mon/metrics" > "$run/master-after.prom";fi
nvidia-smi --query-gpu=name,memory.used,utilization.gpu,temperature.gpu --format=csv > "$run/gpu-after.csv"
df --output=avail -B1 "${DISK_GUARD_PATH:-$PWD}"|tail -1 > "$run/C_free_after.bytes"
