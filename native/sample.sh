#!/usr/bin/env bash
set -euo pipefail
baseline=
pool=native/hsguru-37.2.2-20261214.tsv
population=
plan=
compress=
duel_turn_ms=
mulligan_only=
while (( $# )); do
    case ${1-} in
        --population)
            population=$(realpath -e -- "${2:?需要公开候选牌表 JSON}")
            shift 2
            ;;
        --plan)
            plan=$(realpath -e -- "${2:?需要排表 JSON}")
            shift 2
            ;;
        --mulligan-only)
            [[ ${2-} == --duel ]] || { echo "换牌专项只用于固定搜索的 --duel" >&2; exit 2; }
            mulligan_only=1
            shift
            ;;
        --turn-budget-ms)
            duel_turn_ms=${2-}
            if [[ ! $duel_turn_ms =~ ^[1-9][0-9]*$ || ${3-} != --duel ]]; then
                echo "回合时限只用于 --duel，须提供正整数毫秒" >&2
                exit 2
            fi
            shift 2
            ;;
        --zstd)
            compress=1
            shift
            ;;
        *)
            break
            ;;
    esac
done
native_dir=$(dirname "$0")
if [[ -n $plan && ${1-} == --duel ]]; then
    echo "--plan 只用于单模型采样；双模型评测请手动运行 autostone-duel" >&2
    exit 2
fi
plan_mode=
if [[ -n $plan ]]; then
    if (( $# >= 2 && $# <= 4 )); then
        plan_mode=1
        policy=$(realpath -e -- "$1")
        shift
    else
        echo "用法：bash native/sample.sh [--population 公开候选.json] [--zstd] --plan 排表.json POLICY.pt 新目录 [进程数] [每进程并发]" >&2
        exit 2
    fi
elif [[ -z $compress && ${1-} == --duel ]] && (( $# >= 7 && $# <= 10 )); then
    # build/cpp 通常指向某次转译的产物。和两份模型一起解析，保留本次实际目标。
    mapfile -d '' -t duel_paths < <(realpath -e -z -- "$2" "$3" \
        "$native_dir/build/cpp/Experiment" "$native_dir/build/policy_server")
    (( ${#duel_paths[@]} == 4 )) || exit 1
    policy=${duel_paths[0]}
    baseline=${duel_paths[1]}
    if (( $# == 10 )); then pool=$(realpath -e -- "${10}"); fi
    shift 3
elif [[ ${1-} != --duel ]] && (( $# >= 5 && $# <= 7 )); then
    policy=$(realpath -e -- "$1")
    shift
else
    echo "用法：bash native/sample.sh [--population 公开候选.json] [--zstd] POLICY.pt 新目录 TOP 起始种子 种子数 [进程数] [每进程并发]" >&2
    echo "评测：bash native/sample.sh [--population 公开候选.json] [--turn-budget-ms 时限 | --mulligan-only] --duel 候选.pt 基线.pt 新目录 TOP 起始种子 种子数 [进程数] [每进程并发] [评测牌池.tsv]" >&2
    exit 2
fi
run=$(realpath -m -- "$1")
if [[ -n $plan_mode ]]; then
    shards=${2:-8} workers=${3:-6}
    top=
else
    top=$2 first=$3 seeds=$4 shards=${5:-8} workers=${6:-6}
fi
for n in "$shards" "$workers"; do
    [[ $n =~ ^[1-9][0-9]*$ ]] || { echo "进程数和并发数必须为正整数" >&2; exit 2; }
done
cd "$native_dir/.."
bin=$PWD/native/build
engine=${duel_paths[2]:-$bin/cpp/Experiment}
policy_server=${duel_paths[3]:-$bin/policy_server}
checker=$bin/check_matchups
if [[ -n $compress ]]; then
    checker=$bin/check_matchups_zstd
    [[ -x $checker ]] || { echo "请先 make -C native build/check_matchups_zstd" >&2; exit 1; }
fi
if [[ -n $plan_mode ]]; then
    mkdir -- "$run"
    if ! plan_info=$(python3 "$PWD/native/plan_info.py" --copy-to "$run/plan.json" "$plan"); then
        rmdir -- "$run" 2>/dev/null || true
        exit 1
    fi
    if [[ ! $plan_info =~ ^[0-9]+[[:space:]][0-9]+$ ]]; then
        rm -f -- "$run/plan.json"
        rmdir -- "$run" 2>/dev/null || true
        echo "无法读取排表信息" >&2
        exit 1
    fi
    read -r first seeds <<< "$plan_info"
else
    mkdir -- "$run"
fi
population_arg=()
if [[ -n $population ]]; then
    cp -- "$population" "$run/population.json"
    population_arg=("population=$run/population.json")
fi
if [[ -z $plan_mode ]]; then
    "$bin/matchups" "$pool" "$top" "$first" "$seeds" > "$run/plan.json"
fi
first=$((10#$first))
seeds=$((10#$seeds))
if (( shards > seeds )); then shards=$seeds; fi

cleanup() {
    local pid
    for pid in $(jobs -pr); do kill "$pid" 2>/dev/null || true; done
    wait || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
export OMP_NUM_THREADS=1 AUTOSTONE_BENCH_CLIENT_CACHE=1
start_server() {
    local log=$2 server line
    "$policy_server" "$1" > "$log" 2>&1 &
    server=$!
    while ! grep -q '^READY ' "$log" 2>/dev/null; do
        kill -0 "$server" 2>/dev/null || { cat "$log" >&2; exit 1; }
        sleep 0.1
    done
    port=$(awk '/^READY / {print $2; exit}' "$log")
    preparation=off
    [[ -n $baseline && ${HEARTHPILOT_DECK_PREP-} == 1 ]] || return 0
    preparation=unconfirmed
    while IFS= read -r line; do
        case $line in
            'Deck preparation '*) preparation=${line#Deck preparation } ;;
            'No supported deck preparation, using original methods') preparation=unsupported ;;
            'READY '*) break ;;
        esac
    done < "$log"
}

sample() {
    local prefix=$1 i start end cmd pids=()
    shift
    if [[ -n $mulligan_only ]]; then set -- "$@" "mulligan_only=$prefix"; fi
    for ((i=0; i<shards; i++)); do
        # 按种子切片，交换座次的两局始终放在同一个文件。
        start=$((i * seeds / shards))
        end=$(((i + 1) * seeds / shards))
        cmd=("$engine" "$@" "${population_arg[@]+"${population_arg[@]}"}" matchups="$run/plan.json" first="$((first + start))" seeds="$((end - start))" workers="$workers")
        if [[ -n $compress ]]; then
            # 只把轨迹送进压缩管道，标准输出和诊断仍写原日志。
            "${cmd[@]}" out=/dev/fd/3 3>&1 > "$run/$prefix-$i.log" 2>&1 |
                "$checker" --pack > "$run/$prefix-$i.jsonl.zst.tmp" &
        else
            "${cmd[@]}" out="$run/$prefix-$i.jsonl" > "$run/$prefix-$i.log" 2>&1 &
        fi
        pids+=("$!")
    done
    for i in "${!pids[@]}"; do
        wait "${pids[i]}" || { tail "$run/$prefix-$i.log" >&2; return 1; }
        if [[ -n $mulligan_only ]] && ! grep -Fxq "AutoStone mulligan only: $prefix" "$run/$prefix-$i.log"; then
            echo "分片 $prefix-$i 没有确认只在换牌时使用候选" >&2
            return 1
        fi
        if [[ -n $duel_turn_ms ]] && ! grep -Fxq "AutoStone scheduled turn budget: $duel_turn_ms ms" "$run/$prefix-$i.log"; then
            echo "分片 $prefix-$i 没有确认按回合剩余时间调度搜索" >&2
            return 1
        fi
        if [[ -n $population ]] && ! grep -Eq '^Public population installed: [1-9][0-9]*$' "$run/$prefix-$i.log"; then
            echo "分片 $prefix-$i 没有确认使用指定公开牌池，请检查客户端版本" >&2
            return 1
        fi
        if ! grep -Fxq 'AutoStone opponent hand age: masked' "$run/$prefix-$i.log"; then
            echo "分片 $prefix-$i 没有确认屏蔽对手手牌年龄，请重新构建客户端" >&2
            return 1
        fi
    done
}

start_server "$policy" "$run/server.log"
model="gpu:127.0.0.1:$port/0"
if [[ -n $baseline ]]; then
    candidate_port=$port candidate_prep=$preparation
    start_server "$baseline" "$run/baseline.log"
    other="gpu:127.0.0.1:$port/0"
    duel=(autostone-duel search_mode=gumbel rollout_k=16 lethal_k=64 lethal_ms=0 mull_draws=4 plan_reuse=1)
    if [[ -n $duel_turn_ms ]]; then duel+=("duel_turn_ms=$duel_turn_ms"); fi
    # 与分片共用搜索参数。按 TSV 引用值，保留路径中的等号、引号及制表符。
    for field in "candidate=$policy" "baseline=$baseline" "candidate_port=$candidate_port" "baseline_port=$port" \
            "engine=$engine" "policy_server=$policy_server" \
            primary.model=candidate primary.opp_model=baseline opponent.model=baseline opponent.opp_model=candidate \
            "first=$first" "seeds=$seeds" "shards=$shards" "workers=$workers" "mulligan_only=${mulligan_only:-0}" \
            "${duel[@]:1}" "AUTOSTONE_BENCH_CLIENT_CACHE=$AUTOSTONE_BENCH_CLIENT_CACHE" \
            "HEARTHPILOT_DECK_PREP=${HEARTHPILOT_DECK_PREP:-0}" "HEARTHPILOT_DECK_GRAPHS=${HEARTHPILOT_DECK_GRAPHS:-0}" \
            "candidate_preparation=$candidate_prep" "baseline_preparation=$preparation"; do
        value=${field#*=}
        printf '%s\t"%s"\n' "${field%%=*}" "${value//\"/\"\"}"
    done > "$run/duel-run.tsv"
    paired_duel() {
        local run=$1 first=$2 seeds=$3 shards=$4 workers=$5 report
        sample primary "${duel[@]}" model="$model" opp_model="$other"
        sample opponent "${duel[@]}" model="$other" opp_model="$model"
        report=$("$bin/check_matchups" "$run/plan.json" --duel "$run"/primary-*.jsonl --swap "$run"/opponent-*.jsonl)
        printf '%s\n' "$report" | tee "$run/duel.json"
    }
    # 两个服务都要预热。首次 CUDA 录图会占用换牌时限。
    warm=$((first ? first - 1 : seeds))
    mkdir "$run/warm"
    "$bin/matchups" "$pool" "$top" "$warm" 1 > "$run/warm/plan.json"
    paired_duel "$run/warm" "$warm" 1 1 2 > /dev/null
    paired_duel "$run" "$first" "$seeds" "$shards" "$workers"
    exit
fi

rollout=(autostone-rollout model="$model" opp_model=self search_mode=gumbel rollout_k=16
    lethal_k=64 lethal_ms=0 group_k=1 mull_draws=4 plan_reuse=0 include_privileged=1)
"$engine" "${rollout[@]}" decks=exp/standard-decks-v3722.json first=6809998 seeds=1 workers=2 \
    out="$run/warm.jsonl" > "$run/warm.log" 2>&1 || { tail "$run/warm.log" >&2; exit 1; }
TIMEFORMAT=%3R
{ time sample rollout "${rollout[@]}"; } 2> "$run/elapsed" || { cat "$run/elapsed" >&2; exit 1; }
if [[ -n $compress ]]; then
    parts=("$run"/rollout-*.jsonl.zst.tmp)
    report=$("$checker" "$run/plan.json" --training "${parts[@]}")
    for part in "${parts[@]}"; do mv -- "$part" "${part%.tmp}"; done
else
    report=$("$checker" "$run/plan.json" --training "$run"/rollout-*.jsonl)
fi
printf '%s\n' "$report" | tee "$run/checked.json"
echo "采样耗时 $(cat "$run/elapsed") 秒，结果保存在 $run"
