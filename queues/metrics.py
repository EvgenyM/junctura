"""
queues/metrics.py
-----------------
Prometheus instrumentation for QueueHandler-based services.
Starts a lightweight HTTP server in a background thread so Prometheus
can scrape /metrics without any changes to the consumer loop.

Usage — call once at startup (already wired into QueueHandler.listen()):

    from queues.metrics import start_metrics_server
    start_metrics_server(port=8000)

The metrics below are populated automatically by the instrumented
process_payload_callback in QueueHandler. No manual calls needed
in subclasses unless you want service-specific metrics.
"""

import os
import time
import threading
import logging
import functools
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    start_http_server,
)

log = logging.getLogger(__name__)

# ── Metric definitions ────────────────────────────────────────────────────────

messages_processed_total = Counter(
    "queue_messages_processed_total",
    "Total messages processed by this service",
    labelnames=["queue", "status"],   # status: success | error
)

message_processing_duration_seconds = Histogram(
    "queue_message_processing_duration_seconds",
    "Time spent processing a single message end-to-end",
    labelnames=["queue"],
    buckets=(0.1, 0.5, 1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

messages_in_flight = Gauge(
    "queue_messages_in_flight",
    "Messages currently being processed (acked or nacked when done)",
    labelnames=["queue"],
)

# ── Optional service-specific metrics (populate from subclasses) ──────────────

media_file_size_bytes = Histogram(
    "media_file_size_bytes",
    "Size of the media file being processed",
    labelnames=["queue", "media_type"],   # media_type: audio | video | image | unknown
    buckets=(
        10_000, 100_000,
        1_000_000, 10_000_000,
        100_000_000, 500_000_000,
        1_000_000_000,
    ),
)

transcription_audio_duration_seconds = Histogram(
    "transcription_audio_duration_seconds",
    "Duration of audio content being transcribed (not wall-clock time)",
    labelnames=["queue", "model"],
    buckets=(10, 30, 60, 120, 300, 600, 1800, 3600),
)

transcription_realtime_factor = Gauge(
    "transcription_realtime_factor",
    "Ratio of audio duration to wall-clock processing time (>1 = faster than realtime)",
    labelnames=["queue", "model"],
)

summarization_input_tokens = Histogram(
    "summarization_input_tokens",
    "Token count sent to the summarization model",
    labelnames=["queue", "model"],
    buckets=(128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768),
)

summarization_output_tokens = Histogram(
    "summarization_output_tokens",
    "Token count of the generated summary",
    labelnames=["queue", "model"],
    buckets=(32, 64, 128, 256, 512, 1024),
)

ollama_call_duration_seconds = Histogram(
    "ollama_call_duration_seconds",
    "Latency of calls from this service to Ollama",
    labelnames=["queue", "model", "status"],   # status: success | error
    buckets=(0.5, 1, 5, 10, 30, 60, 120, 300),
)

# ── Extractor metrics ─────────────────────────────────────────────────────────

download_duration_seconds = Histogram(
    "extractor_download_duration_seconds",
    "Time to download the source video via yt-dlp",
    labelnames=["queue"],
    buckets=(1, 5, 10, 30, 60, 120, 300, 600),
)

audio_extraction_duration_seconds = Histogram(
    "extractor_audio_extraction_duration_seconds",
    "Time to extract audio track via ffmpeg",
    labelnames=["queue"],
    buckets=(0.5, 1, 5, 10, 30, 60, 120),
)

downloads_skipped_total = Counter(
    "extractor_downloads_skipped_total",
    "Source files that already existed and were not re-downloaded",
    labelnames=["queue"],
)

# ── Transcriber metrics ───────────────────────────────────────────────────────

transcription_stage_duration_seconds = Histogram(
    "transcriber_stage_duration_seconds",
    "Wall-clock time for each WhisperX pipeline stage",
    labelnames=["queue", "stage"],   # stage: transcribe | align | diarize | group
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

transcription_segments_total = Counter(
    "transcriber_segments_total",
    "Total transcript segments produced across all jobs",
    labelnames=["queue"],
)

transcription_speakers_detected = Histogram(
    "transcriber_speakers_detected",
    "Number of unique speakers identified per job",
    labelnames=["queue"],
    buckets=(1, 2, 3, 4, 5, 8, 10, 15, 20),
)

transcription_language_total = Counter(
    "transcriber_language_total",
    "Jobs processed per detected language",
    labelnames=["queue", "language"],
)

gpu_memory_allocated_bytes = Gauge(
    "transcriber_gpu_memory_allocated_bytes",
    "CUDA memory allocated by this process after each transcription job",
    labelnames=["queue"],
)

gpu_total_memory_mib = Gauge(
    "transcriber_gpu_total_memory_mib",
    "Total GPU memory in use (MiB, all processes), sampled every 500ms during pipeline execution",
    labelnames=["stage"],
)

gpu_total_memory_peak_mib = Gauge(
    "transcriber_gpu_total_memory_peak_mib",
    "Peak total GPU memory per transcriber pipeline stage (MiB, all processes)",
    labelnames=["stage"],
)

gpu_process_memory_mib = Gauge(
    "transcriber_gpu_process_memory_mib",
    "GPU memory added by the transcriber pipeline (MiB) — per-process via pynvml",
    labelnames=["stage"],
)

gpu_process_memory_peak_mib = Gauge(
    "transcriber_gpu_process_memory_peak_mib",
    "Peak transcriber-added GPU memory per pipeline stage (MiB) — per-process via pynvml",
    labelnames=["stage"],
)

# ── Summarizer queue metrics ──────────────────────────────────────────────────

summarizer_backend = Gauge(
    "summarizer_active_backend",
    "Which summarizer backend is active: 1=simple, 2=langchain, 3=refine, 4=map_refine",
    labelnames=["queue"],
)

summarizer_input_turns = Gauge(
    "summarizer_input_turns",
    "Number of speaker turns in the transcript passed to the summarizer",
    labelnames=["queue"],
)

summarizer_chunks_total = Counter(
    "summarizer_chunks_total",
    "Total transcript chunks created for map-reduce summarization",
    labelnames=["queue"],
)

summarizer_duration_seconds_total = Counter(
    "summarizer_duration_seconds_total",
    "Cumulative wall-clock time spent in summarization (across all jobs)",
    labelnames=["queue"],
)

summarizer_gpu_total_memory_mib = Gauge(
    "summarizer_gpu_total_memory_mib",
    "Total GPU memory in use (MiB, all processes), sampled every 500ms during summarization",
    labelnames=["stage"],
)

summarizer_gpu_total_memory_peak_mib = Gauge(
    "summarizer_gpu_total_memory_peak_mib",
    "Peak total GPU memory per summarization stage (MiB, all processes)",
    labelnames=["stage"],
)

summarizer_gpu_process_memory_mib = Gauge(
    "summarizer_gpu_process_memory_mib",
    "GPU memory used by this summarizer process only (MiB), sampled every 500ms during summarization",
    labelnames=["stage"],
)

summarizer_gpu_process_memory_peak_mib = Gauge(
    "summarizer_gpu_process_memory_peak_mib",
    "Peak GPU memory used by this summarizer process only per summarization stage (MiB)",
    labelnames=["stage"],
)

# ── GPU memory poller ─────────────────────────────────────────────────────────

def _host_pid() -> int:
    """
    Return the host-namespace PID of the current process.

    Inside Docker, os.getpid() returns the container-namespace PID, but
    pynvml.nvmlDeviceGetComputeRunningProcesses() reports host-namespace PIDs.
    /proc/self/status exposes both via NSpid: <container_pid> <host_pid>.
    Falls back to os.getpid() if the file is unavailable (bare-metal runs).
    """
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('NSpid:'):
                    return int(line.split()[-1])
    except Exception:
        pass
    return os.getpid()


class _StageContext:
    """
    Returned by GpuMemoryPoller.stage() / SummarizerGpuPoller.stage().
    Acts as a no-op when poller is None, so callers never need to guard with
    `if poller:` — they always write `with poller.stage("name"):`.
    """
    def __init__(self, poller, name: str):
        self._poller = poller
        self._name = name

    def __enter__(self):
        if self._poller is not None:
            self._poller.set_stage(self._name)
        return self

    def __exit__(self, *_):
        if self._poller is not None:
            self._poller.set_stage("idle")


def _stage(poller, name: str) -> _StageContext:
    """Convenience for callers that may hold a None poller reference."""
    return _StageContext(poller, name)


def gpu_stage(name: str):
    """
    Decorator that labels GPU memory samples with `name` for the duration of the method.
    Reads self._gpu_poller from the instance; gracefully no-ops if absent or None.
    """
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            with _stage(getattr(self, '_gpu_poller', None), name):
                return fn(self, *args, **kwargs)
        return wrapper
    return decorator


class GpuMemoryPoller:
    """
    Background thread that samples per-process GPU memory every `interval_s` seconds
    using pynvml (nvidia-ml-py). Updates Prometheus gauges and emits structured log
    lines consumed by Promtail → Loki for full-resolution analysis.

    Usage:
        poller = GpuMemoryPoller()
        poller.start()
        poller.set_stage("transcribe")
        # ... do transcription ...
        poller.set_stage("align")
        # ... do alignment ...
        poller.stop()
    """

    def __init__(self, interval_s: float = 0.5):
        self._interval = interval_s
        self._stage = "idle"
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._peaks: dict[str, float] = {}

    def set_stage(self, stage: str):
        with self._lock:
            self._stage = stage

    @staticmethod
    def _find_host_pid(handle) -> int:
        """
        Identify this process's host-namespace PID via NVML.

        Docker runs the transcriber in an isolated PID namespace, so os.getpid()
        returns the container PID (e.g. 1) and NSpid in /proc/self/status only shows
        the container-namespace view — neither gives us the host PID that NVML reports.

        Strategy: force a tiny CUDA allocation so this process appears in NVML's
        compute process list, then pick the entry with the lowest memory usage —
        that's us (before any model is loaded), since vLLM always holds ~15 GiB.
        """
        import pynvml as _pynvml
        import torch
        torch.zeros(1, device="cuda")
        torch.cuda.synchronize()
        processes = _pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
        if not processes:
            return os.getpid()
        our = min(processes, key=lambda p: p.usedGpuMemory)
        print(f"[GPU_PROFILE] pid_discovery nvml_pids={[p.pid for p in processes]} "
              f"our_host_pid={our.pid} our_mem_mib={our.usedGpuMemory // 1024**2}", flush=True)
        return our.pid

    def start(self):
        try:
            import pynvml
            pynvml.nvmlInit()
        except Exception as e:
            log.warning("GpuMemoryPoller: pynvml unavailable, profiling disabled: %s", e)
            return
        self._running = True
        self._peaks = {}
        self._proc_peaks: dict[str, float] = {}
        self._thread = threading.Thread(target=self._poll, daemon=True, name="gpu-memory-poller")
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def stage(self, name: str) -> "_StageContext":
        """Context manager: labels samples with `name` for the duration of the block."""
        return _StageContext(self, name)

    def _poll(self):
        import pynvml
        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        host_pid = self._find_host_pid(handle)
        print(f"[GPU_PROFILE] poller started host_pid={host_pid}", flush=True)
        while self._running:
            try:
                processes = pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
                all_pids = [p.pid for p in processes]
                total_mib = sum(p.usedGpuMemory for p in processes) / 1024 ** 2
                matched = False
                for p in processes:
                    if p.pid == host_pid:
                        proc_mib = p.usedGpuMemory / 1024 ** 2
                        with self._lock:
                            stage = self._stage
                        gpu_total_memory_mib.labels(stage=stage).set(total_mib)
                        if total_mib > self._peaks.get(stage, 0.0):
                            self._peaks[stage] = total_mib
                            gpu_total_memory_peak_mib.labels(stage=stage).set(total_mib)
                        gpu_process_memory_mib.labels(stage=stage).set(proc_mib)
                        if proc_mib > self._proc_peaks.get(stage, 0.0):
                            self._proc_peaks[stage] = proc_mib
                            gpu_process_memory_peak_mib.labels(stage=stage).set(proc_mib)
                        print(
                            f"[GPU_PROFILE] stage={stage} pid={host_pid}"
                            f" total_mib={total_mib:.0f} proc_mib={proc_mib:.0f}",
                            flush=True,
                        )
                        matched = True
                        break
                if not matched:
                    print(f"[GPU_PROFILE] pid_mismatch host_pid={host_pid} nvml_pids={all_pids}", flush=True)
            except Exception as e:
                print(f"[GPU_PROFILE] error: {e}", flush=True)
            time.sleep(self._interval)


class SummarizerGpuPoller:
    """
    Same API as GpuMemoryPoller but uses pynvml instead of torch so it works
    in the summarizer container (no CUDA context required). Writes to
    summarizer_gpu_memory_mib / summarizer_gpu_memory_peak_mib gauges.
    """

    def __init__(self, interval_s: float = 0.5):
        self._interval = interval_s
        self._stage = "idle"
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._peaks: dict[str, float] = {}

    def set_stage(self, stage: str):
        with self._lock:
            self._stage = stage

    def start(self):
        try:
            import pynvml
            pynvml.nvmlInit()
        except Exception as e:
            log.warning("SummarizerGpuPoller: pynvml unavailable, profiling disabled: %s", e)
            return
        self._host_pid = _host_pid()
        self._running = True
        self._peaks = {}
        self._proc_peaks: dict[str, float] = {}
        self._thread = threading.Thread(
            target=self._poll, daemon=True, name="summarizer-gpu-poller"
        )
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def stage(self, name: str) -> "_StageContext":
        """Context manager: labels samples with `name` for the duration of the block."""
        return _StageContext(self, name)

    def _poll(self):
        import pynvml
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        host_pid = self._host_pid
        while self._running:
            try:
                info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                total_mib = info.used / 1024 ** 2
                with self._lock:
                    stage = self._stage
                summarizer_gpu_total_memory_mib.labels(stage=stage).set(total_mib)
                if total_mib > self._peaks.get(stage, 0.0):
                    self._peaks[stage] = total_mib
                    summarizer_gpu_total_memory_peak_mib.labels(stage=stage).set(total_mib)

                proc_mib = 0.0
                try:
                    procs = pynvml.nvmlDeviceGetComputeRunningProcesses(handle)
                    for p in procs:
                        if p.pid == host_pid:
                            proc_mib = p.usedGpuMemory / 1024 ** 2
                            break
                except Exception:
                    pass
                summarizer_gpu_process_memory_mib.labels(stage=stage).set(proc_mib)
                if proc_mib > self._proc_peaks.get(stage, 0.0):
                    self._proc_peaks[stage] = proc_mib
                    summarizer_gpu_process_memory_peak_mib.labels(stage=stage).set(proc_mib)

                print(
                    f"[GPU_PROFILE] stage={stage} total_mib={total_mib:.0f} proc_mib={proc_mib:.0f}",
                    flush=True,
                )
            except Exception as e:
                log.debug("SummarizerGpuPoller: sampling error: %s", e)
            time.sleep(self._interval)


# ── HTTP server ───────────────────────────────────────────────────────────────

_server_started = False
_server_lock = threading.Lock()


def start_metrics_server(port: int = 8000):
    """
    Start the Prometheus metrics HTTP server in a daemon thread.
    Safe to call multiple times — only starts once.
    Port can be overridden via the METRICS_PORT environment variable.
    """
    global _server_started
    with _server_lock:
        if _server_started:
            return
        port = int(os.environ.get("METRICS_PORT", port))
        thread = threading.Thread(
            target=start_http_server,
            args=(port,),
            daemon=True,
            name="prometheus-metrics-server",
        )
        thread.start()
        _server_started = True
        log.info("Prometheus metrics server started on :%d", port)


# ── Context manager for Ollama calls ─────────────────────────────────────────

class track_ollama_call:
    """
    Context manager that times a call to Ollama and records the result.

    Example:
        with track_ollama_call(queue_name="summarizer", model="qwen3.5:9b"):
            response = ollama_client.generate(...)
    """
    import time as _time

    def __init__(self, queue: str, model: str):
        self.queue = queue
        self.model = model
        self._start = 0.0
        self._status = "success"

    def __enter__(self):
        import time
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type, *_):
        import time
        if exc_type:
            self._status = "error"
        ollama_call_duration_seconds.labels(
            queue=self.queue,
            model=self.model,
            status=self._status,
        ).observe(time.perf_counter() - self._start)
