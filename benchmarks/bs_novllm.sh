#!/usr/bin/env bash
# bs_novllm.sh — Run transcriber GPU benchmark for bs=32 and bs=48 without vLLM
set -euo pipefail

LONG_VIDEO="https://www.youtube.com/watch?v=Kbk9BiPhm7o"
BATCH_SIZES=(32 48)
RUN_TS=$(date +%Y%m%d_%H%M%S)
LOG_DIR="benchmarks/logs_novllm_${RUN_TS}"
SUMMARY_FILE="benchmarks/bs_novllm_summary_${RUN_TS}.txt"
mkdir -p "$LOG_DIR"

JOB_TIMEOUT=14400

print_peaks() {
    local logfile="$1"
    local bs="$2"
    python3 - "$logfile" "$bs" <<'PYEOF'
import sys, re

logfile = sys.argv[1]
bs = sys.argv[2]

peaks_total = {}
peaks_proc  = {}

with open(logfile) as f:
    for line in f:
        m = re.search(r'\[GPU_PROFILE\] stage=(\S+) pid=\S+ total_mib=(\S+) proc_mib=(\S+)', line)
        if m:
            stage, total, proc = m.group(1), float(m.group(2)), float(m.group(3))
            if total > peaks_total.get(stage, 0):
                peaks_total[stage] = total
            if proc > peaks_proc.get(stage, 0):
                peaks_proc[stage] = proc

stage_order = ["transcribe_load", "transcribe", "transcribe_release",
               "align_load", "align", "align_release",
               "diarize_load", "diarize", "diarize_release", "group", "idle"]

print(f"\n{'='*65}")
print(f" bs={bs} — GPU memory peaks (MiB, vLLM OFF)")
print(f"{'='*65}")
print(f"{'Stage':<22} {'Peak total MiB':>16} {'Peak proc MiB':>15}")
print(f"{'-'*22} {'-'*16} {'-'*15}")
seen = set()
for s in stage_order:
    if s in peaks_total:
        print(f"{s:<22} {peaks_total[s]:>16.0f} {peaks_proc.get(s, 0):>15.0f}")
        seen.add(s)
for s, v in sorted(peaks_total.items()):
    if s not in seen:
        print(f"{s:<22} {v:>16.0f} {peaks_proc.get(s, 0):>15.0f}")
if not peaks_total:
    print("  (no GPU_PROFILE lines — check for OOM or cache hit)")
PYEOF
}

wait_for_job() {
    local bs="$1"
    local logfile="$2"
    local deadline=$(( $(date +%s) + JOB_TIMEOUT ))
    local last_line=0

    echo "[benchmark] Waiting for bs=$bs job (timeout ${JOB_TIMEOUT}s)..."

    while true; do
        local total_lines
        total_lines=$(wc -l < "$logfile" 2>/dev/null || echo 0)
        if (( total_lines > last_line )); then
            tail -n "+$((last_line + 1))" "$logfile" | head -n $(( total_lines - last_line ))
            last_line=$total_lines
        fi

        if grep -q "Transcription and diarisation completed" "$logfile" 2>/dev/null; then
            echo "[benchmark] bs=$bs — COMPLETED"
            return 0
        fi
        if grep -q "CUDA failed with error out of memory\|out of memory\|CUDA out of memory" "$logfile" 2>/dev/null; then
            echo "[benchmark] bs=$bs — OOM"
            return 1
        fi
        if (( $(date +%s) > deadline )); then
            echo "[benchmark] bs=$bs — TIMEOUT"
            return 2
        fi
        sleep 5
    done
}

echo "======================================================="
echo "  Transcriber batch_size GPU benchmark (vLLM OFF)"
echo "  Long video: $LONG_VIDEO"
echo "  Batch sizes: ${BATCH_SIZES[*]}"
echo "  Logs: $LOG_DIR"
echo "  Start: $(date)"
echo "======================================================="

{ echo "bs=32/48 benchmark — vLLM OFF"; echo "Run: $RUN_TS"; echo ""; } > "$SUMMARY_FILE"

for BS in "${BATCH_SIZES[@]}"; do
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  [bs=$BS] Starting at $(date)"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    LOGFILE="$LOG_DIR/bs${BS}.log"

    export TRANSCRIBER_BATCH_SIZE=$BS
    export TRANSCRIBER_FORCE_REDO=True
    export TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT=True
    docker compose -f compose-dev.yml up -d --force-recreate --no-deps media-transcriber
    echo "[benchmark] Waiting 15s for RabbitMQ registration..."
    sleep 15

    echo "[benchmark] Startup params:"
    docker logs junctura-transcriber 2>&1 | grep "\[TRANSCRIBER\]" | tail -1

    echo "[benchmark] Submitting job..."
    ./run_client.sh "$LONG_VIDEO" &
    CLIENT_PID=$!

    docker logs -f junctura-transcriber 2>&1 >> "$LOGFILE" &
    LOGS_PID=$!

    wait $CLIENT_PID 2>/dev/null || true
    echo "[benchmark] Job submitted."

    set +e
    wait_for_job "$BS" "$LOGFILE"
    JOB_STATUS=$?
    set -e

    kill $LOGS_PID 2>/dev/null || true
    wait $LOGS_PID 2>/dev/null || true

    print_peaks "$LOGFILE" "$BS" | tee -a "$SUMMARY_FILE"

    case $JOB_STATUS in
        0) echo "  Status: OK" | tee -a "$SUMMARY_FILE" ;;
        1) echo "  Status: OOM" | tee -a "$SUMMARY_FILE" ;;
        2) echo "  Status: TIMEOUT" | tee -a "$SUMMARY_FILE" ;;
    esac

    echo "[benchmark] bs=$BS done at $(date)"
done

echo ""
echo "======================================================="
echo "  Done. Summary: $SUMMARY_FILE"
echo "  End: $(date)"
echo "======================================================="
cat "$SUMMARY_FILE"
