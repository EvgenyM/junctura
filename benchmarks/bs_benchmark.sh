#!/usr/bin/env bash
# bs_benchmark.sh — Run transcriber GPU memory profiler across batch sizes
#
# Usage: ./benchmarks/bs_benchmark.sh
#
# Restarts the transcriber for each batch size, submits the long video,
# streams logs to per-run files, and prints peak GPU memory per stage.
set -euo pipefail

LONG_VIDEO="https://www.youtube.com/watch?v=Kbk9BiPhm7o"
BATCH_SIZES=(4 8 16 32 48)
RUN_TS=$(date +%Y%m%d_%H%M%S)
LOG_DIR="benchmarks/logs_${RUN_TS}"
SUMMARY_FILE="benchmarks/bs_summary_${RUN_TS}.txt"
mkdir -p "$LOG_DIR"

# Max seconds to wait for a single job (4h per run)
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
print(f" bs={bs} — GPU memory peaks (MiB, all processes incl. vLLM)")
print(f"{'='*65}")
print(f"{'Stage':<22} {'Peak total MiB':>16} {'Peak proc MiB':>15}")
print(f"{'-'*22} {'-'*16} {'-'*15}")
# Print in stage order, then any extra stages found
seen = set()
for s in stage_order:
    if s in peaks_total:
        print(f"{s:<22} {peaks_total[s]:>16.0f} {peaks_proc.get(s, 0):>15.0f}")
        seen.add(s)
for s, v in sorted(peaks_total.items()):
    if s not in seen:
        print(f"{s:<22} {v:>16.0f} {peaks_proc.get(s, 0):>15.0f}")
print()

if not peaks_total:
    print("  (no GPU_PROFILE lines found — check for OOM or cache hit)")
PYEOF
}

wait_for_job() {
    local bs="$1"
    local logfile="$2"
    local deadline=$(( $(date +%s) + JOB_TIMEOUT ))
    local last_line=0

    echo "[benchmark] Waiting for bs=$bs job to complete (timeout ${JOB_TIMEOUT}s)..."

    while true; do
        # Stream new lines from the log
        local total_lines
        total_lines=$(wc -l < "$logfile" 2>/dev/null || echo 0)
        if (( total_lines > last_line )); then
            tail -n "+$((last_line + 1))" "$logfile" | head -n $(( total_lines - last_line ))
            last_line=$total_lines
        fi

        # Check for completion markers
        if grep -q "Transcription and diarisation completed" "$logfile" 2>/dev/null; then
            echo "[benchmark] bs=$bs — COMPLETED"
            return 0
        fi
        if grep -q "CUDA failed with error out of memory\|out of memory\|CUDA out of memory" "$logfile" 2>/dev/null; then
            echo "[benchmark] bs=$bs — OOM (CUDA out of memory)"
            return 1
        fi

        # Timeout check
        if (( $(date +%s) > deadline )); then
            echo "[benchmark] bs=$bs — TIMEOUT after ${JOB_TIMEOUT}s"
            return 2
        fi

        sleep 5
    done
}

echo "======================================================="
echo "  Transcriber batch_size GPU benchmark"
echo "  vLLM running: YES (results include vLLM memory)"
echo "  Long video: $LONG_VIDEO"
echo "  Batch sizes: ${BATCH_SIZES[*]}"
echo "  Logs: $LOG_DIR"
echo "  Summary: $SUMMARY_FILE"
echo "  Start: $(date)"
echo "======================================================="

{
echo "Transcriber batch_size GPU benchmark"
echo "Run: $RUN_TS"
echo "Video: $LONG_VIDEO"
echo "vLLM: running"
echo ""
} > "$SUMMARY_FILE"

for BS in "${BATCH_SIZES[@]}"; do
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  [bs=$BS] Starting at $(date)"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    LOGFILE="$LOG_DIR/bs${BS}.log"

    # Restart transcriber with new batch size
    echo "[benchmark] Restarting transcriber with bs=$BS..."
    export TRANSCRIBER_BATCH_SIZE=$BS
    export TRANSCRIBER_FORCE_REDO=True
    export TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT=True
    docker compose -f compose-dev.yml up -d --force-recreate --no-deps media-transcriber
    echo "[benchmark] Container restarted. Waiting 15s for it to register with RabbitMQ..."
    sleep 15

    # Verify startup params from logs
    echo "[benchmark] Startup params:"
    docker logs junctura-transcriber 2>&1 | grep "\[TRANSCRIBER\]" | tail -1

    # Submit job
    echo "[benchmark] Submitting job: $LONG_VIDEO"
    ./run_client.sh "$LONG_VIDEO" &
    CLIENT_PID=$!

    # Follow logs into file
    docker logs -f junctura-transcriber 2>&1 >> "$LOGFILE" &
    LOGS_PID=$!

    # Wait for the client to return (extractor submission is quick)
    wait $CLIENT_PID 2>/dev/null || true
    echo "[benchmark] Job submitted."

    # Wait for job completion
    set +e
    wait_for_job "$BS" "$LOGFILE"
    JOB_STATUS=$?
    set -e

    # Stop the log follower
    kill $LOGS_PID 2>/dev/null || true
    wait $LOGS_PID 2>/dev/null || true

    # Print and save peaks
    print_peaks "$LOGFILE" "$BS" | tee -a "$SUMMARY_FILE"

    if [[ $JOB_STATUS -eq 1 ]]; then
        echo "  Status: OOM — bs=$BS is not safe with vLLM running" | tee -a "$SUMMARY_FILE"
    elif [[ $JOB_STATUS -eq 2 ]]; then
        echo "  Status: TIMEOUT" | tee -a "$SUMMARY_FILE"
    else
        echo "  Status: OK" | tee -a "$SUMMARY_FILE"
    fi

    echo "[benchmark] bs=$BS done at $(date). Log: $LOGFILE"
done

echo ""
echo "======================================================="
echo "  All batch sizes complete. Summary: $SUMMARY_FILE"
echo "  End: $(date)"
echo "======================================================="
echo ""
cat "$SUMMARY_FILE"
