"""
Transcriber worker:
  1. stream audio from MinIO (no local file)
  2. pipe through ffmpeg to 16 kHz mono float32 numpy array
  3. WhisperX transcribe → align → diarize on the same array (single decode)
  4. POST diarized content to Django (Transcription row)
  5. hand off to summarizer queue with {content_id}

Memory upper bound: 3h of 16 kHz float32 is ~700 MB — comfortable on a
32 GB host. Very long inputs (8h+) would push 2 GB; noted in
`docs/pr3-workers-to-pg-minio.md` §12.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Optional

import numpy as np
import torch

# WORKAROUND: whisperx 3.7.9 + pyannote 3.x + torch 2.8 compatibility fix.
#
# Context: pyannote-audio 4.x introduced a ~9.5 GiB GPU memory spike in the
# discrete_diarization step (GitHub pyannote/pyannote-audio#1963, unfixed as of 2026-04).
# Pinning whisperx to 3.7.9 pulls pyannote 3.x which does not have this bug.
#
# Problem: torch 2.8 changed torch.load() default from weights_only=False to
# weights_only=True (since 2.6). pyannote 3.x checkpoints contain omegaconf
# objects that are rejected under weights_only=True. PyTorch Lightning passes
# weights_only=None to torch.load(), which also triggers the strict default.
#
# Fix: patch torch.load() before whisperx/pyannote are imported, treating None
# as False (the pre-2.6 behaviour). Remove once pyannote#1963 is fixed and we
# can upgrade to pyannote 4.x without the memory regression.
_orig_torch_load = torch.load
def _patched_torch_load(f, *args, **kwargs):
    if kwargs.get("weights_only", None) is None:
        kwargs["weights_only"] = False
    return _orig_torch_load(f, *args, **kwargs)
torch.load = _patched_torch_load
# END WORKAROUND

import sentry_sdk
import whisperx
from whisperx.diarize import DiarizationPipeline

from constants import (
    PARAM_SUMMARIZER_QUEUE,
    PARAM_TRANSCRIBER_QUEUE,
    STAGE_TRANSCRIBE,
    TASK_AUDIO_BLOB_KEY,
    TASK_AUDIO_BUCKET,
    TASK_CONTENT_ID,
)
from queue_handler import QueueHandler
from queues.metrics import (
    GpuMemoryPoller,
    gpu_memory_allocated_bytes,
    gpu_stage,
    media_file_size_bytes,
    transcription_audio_duration_seconds,
    transcription_language_total,
    transcription_realtime_factor,
    transcription_segments_total,
    transcription_speakers_detected,
    transcription_stage_duration_seconds,
)
from queues.minio_client import MinioClient

from glitchtip_dsn import resolve_glitchtip_dsn

if dsn := resolve_glitchtip_dsn():
    sentry_sdk.init(dsn=dsn, traces_sample_rate=1.0)


HF_TOKEN = os.getenv("HF_TOKEN")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "distil-large-v3")
TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT = (
    os.getenv("TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT", "False") == "True"
)
TRANSCRIBER_BATCH_SIZE = int(os.getenv("TRANSCRIBER_BATCH_SIZE", "16"))
TRANSCRIBER_COMPUTE_TYPE = os.getenv("TRANSCRIBER_COMPUTE_TYPE", "int8_float16")
MINIO_BUCKET_AUDIO = os.environ.get("MINIO_BUCKET_AUDIO", "junctura-audio")
FFMPEG_TIMEOUT_S = int(os.environ.get("FFMPEG_TIMEOUT_S", "900"))  # 15 min cap
SAMPLE_RATE = 16000


class TranscriberQueueHandler(QueueHandler):

    stage = STAGE_TRANSCRIBE
    next_routing_key = PARAM_SUMMARIZER_QUEUE
    gpu_poller_cls = GpuMemoryPoller
    model_cache_targets = [
        ("transcriber/huggingface", "/root/.cache/huggingface"),
        ("transcriber/torch", "/root/.cache/torch"),
    ]

    def __init__(self):
        super().__init__(
            queue_name=PARAM_TRANSCRIBER_QUEUE,
            routing_key=PARAM_TRANSCRIBER_QUEUE,
        )
        self.minio = MinioClient()
        print(
            f"[TRANSCRIBER] batch_size={TRANSCRIBER_BATCH_SIZE} "
            f"compute_type={TRANSCRIBER_COMPUTE_TYPE} model={WHISPER_MODEL}",
            flush=True,
        )

    def process(self, task_info: dict) -> dict:
        content_id = task_info[TASK_CONTENT_ID]
        audio_bucket = task_info.get(TASK_AUDIO_BUCKET) or MINIO_BUCKET_AUDIO
        audio_key = task_info.get(TASK_AUDIO_BLOB_KEY) or f"{content_id}.mkv"

        audio = self._decode_audio_from_minio(audio_bucket, audio_key)

        try:
            media_file_size_bytes.labels(
                queue=self.queue_name, media_type="audio",
            ).observe(audio.nbytes)
        except Exception:
            pass

        conversation, language = self._transcribe_diarize(audio)

        speakers = {turn["speaker"] for turn in conversation}
        transcription_speakers_detected.labels(queue=self.queue_name).observe(
            len(speakers)
        )
        transcription_segments_total.labels(queue=self.queue_name).inc(
            len(conversation)
        )

        if torch.cuda.is_available():
            gpu_memory_allocated_bytes.labels(queue=self.queue_name).set(
                torch.cuda.memory_allocated()
            )

        duration_seconds = float(len(audio) / SAMPLE_RATE)
        self.api.post_transcription(content_id, {
            "content": conversation,
            "model_name": WHISPER_MODEL,
            "language": language or "",
            "speaker_count": len(speakers),
            "segment_count": len(conversation),
            "duration_seconds": duration_seconds,
        })

        print("Transcription and diarisation completed")
        return {TASK_CONTENT_ID: content_id}

    # ── Streaming decode ──────────────────────────────────────────────────

    def _decode_audio_from_minio(self, bucket: str, key: str) -> np.ndarray:
        """
        Stream the MinIO object through ffmpeg, yielding 16 kHz mono int16
        PCM on stdout. Convert to float32 in [-1, 1] — the shape whisperx
        expects from `load_audio`.

        Uses a feeder thread to write to ffmpeg's stdin while the main thread
        reads stdout via communicate(). This avoids the classic pipe deadlock
        where ffmpeg's stdout buffer fills and blocks, preventing further
        stdin writes.
        """
        import threading

        print(f"[TRANSCRIBER] decoding s3://{bucket}/{key}")
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel", "error",
                "-threads", "0",
                "-i", "pipe:0",
                "-f", "s16le",
                "-ac", "1",
                "-ar", str(SAMPLE_RATE),
                "-",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Can't use proc.communicate(): with input=None it closes stdin
        # immediately, killing the feeder. Drive all three pipes with threads
        # and wait() at the end.
        feed_error = None
        pcm_buf = bytearray()
        err_buf = bytearray()

        def _feed_stdin():
            nonlocal feed_error
            try:
                for chunk in self.minio.stream(bucket, key):
                    if chunk:
                        try:
                            proc.stdin.write(chunk)
                        except (BrokenPipeError, ValueError):
                            return
            except Exception as e:
                feed_error = e
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        def _drain(stream, buf):
            try:
                while True:
                    chunk = stream.read(1 << 20)
                    if not chunk:
                        break
                    buf.extend(chunk)
            except Exception:
                pass

        feeder = threading.Thread(target=_feed_stdin, daemon=True)
        out_reader = threading.Thread(target=_drain, args=(proc.stdout, pcm_buf), daemon=True)
        err_reader = threading.Thread(target=_drain, args=(proc.stderr, err_buf), daemon=True)
        feeder.start(); out_reader.start(); err_reader.start()

        try:
            proc.wait(timeout=FFMPEG_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            feeder.join(timeout=5); out_reader.join(timeout=5); err_reader.join(timeout=5)
            raise RuntimeError(
                f"ffmpeg decode timed out after {FFMPEG_TIMEOUT_S}s: "
                f"{err_buf.decode(errors='replace')}"
            )
        feeder.join(timeout=10); out_reader.join(timeout=10); err_reader.join(timeout=10)
        pcm = bytes(pcm_buf)
        stderr = bytes(err_buf)

        # ffmpeg's exit status is authoritative. If it failed, surface its
        # stderr — that's the root cause. The feeder may have also raised
        # BrokenPipe as a side effect, which is uninformative.
        if proc.returncode != 0:
            stderr_text = stderr.decode(errors='replace') if stderr else ''
            raise RuntimeError(
                f"ffmpeg failed ({proc.returncode}): {stderr_text}"
            )

        # ffmpeg succeeded — but if the feeder hit a non-pipe error (e.g. MinIO
        # connection reset mid-stream), that's genuine and worth reporting.
        if feed_error is not None:
            raise RuntimeError(f"MinIO stream failed: {feed_error}") from feed_error

        return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0

    # ── WhisperX pipeline ─────────────────────────────────────────────────

    def _transcribe_diarize(self, audio: np.ndarray) -> tuple[list, str]:
        device = "cuda"
        transcription = self._run_transcribe(audio, device)
        language = transcription.get("language", "unknown")
        aligned = self._run_align(audio, transcription, device)
        return self._run_diarize(audio, aligned, device), language

    def _run_transcribe(self, audio: np.ndarray, device: str) -> dict:
        print("Performing initial transcription")
        model = self._load_whisper(device, TRANSCRIBER_COMPUTE_TYPE)

        t0 = time.perf_counter()
        result = self._transcribe(model, audio, TRANSCRIBER_BATCH_SIZE)
        wall_time = time.perf_counter() - t0

        transcription_stage_duration_seconds.labels(
            queue=self.queue_name, stage="transcribe",
        ).observe(wall_time)

        audio_seconds = len(audio) / SAMPLE_RATE
        transcription_audio_duration_seconds.labels(
            queue=self.queue_name, model="turbo",
        ).observe(audio_seconds)
        if wall_time > 0:
            transcription_realtime_factor.labels(
                queue=self.queue_name, model="turbo",
            ).set(audio_seconds / wall_time)

        language = result.get("language", "unknown")
        transcription_language_total.labels(
            queue=self.queue_name, language=language,
        ).inc()

        if TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT:
            del model
            self._release_whisper()
        return result

    def _run_align(
        self, audio: np.ndarray, transcribed: dict, device: str,
    ) -> dict:
        print("Performing alignment")
        model_a, metadata = self._load_align_model(transcribed["language"], device)
        t0 = time.perf_counter()
        result = self._align(
            transcribed["segments"], model_a, metadata, audio, device,
        )
        transcription_stage_duration_seconds.labels(
            queue=self.queue_name, stage="align",
        ).observe(time.perf_counter() - t0)

        if TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT:
            del model_a
            self._release_align_model()
        return result

    def _run_diarize(
        self, audio: np.ndarray, aligned: dict, device: str,
    ) -> list:
        print("Performing speaker diarisation")
        diarize_model = self._load_diarize_model(HF_TOKEN, device)

        t0 = time.perf_counter()
        diarized = self._diarize(diarize_model, audio, aligned)
        transcription_stage_duration_seconds.labels(
            queue=self.queue_name, stage="diarize",
        ).observe(time.perf_counter() - t0)

        t0 = time.perf_counter()
        grouped = self._group_speakers(diarized)
        transcription_stage_duration_seconds.labels(
            queue=self.queue_name, stage="group",
        ).observe(time.perf_counter() - t0)

        if TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT:
            del diarize_model
            self._release_diarize_model()
        return grouped

    # ── GPU-stage-instrumented primitives ────────────────────────────────

    def _flush_gpu_cache(self) -> None:
        import gc
        gc.collect()
        torch.cuda.empty_cache()

    @gpu_stage("transcribe_load")
    def _load_whisper(self, device: str, compute_type: str):
        return whisperx.load_model(WHISPER_MODEL, device, compute_type=compute_type)

    @gpu_stage("transcribe")
    def _transcribe(self, model, audio, batch_size: int):
        return model.transcribe(audio, batch_size=batch_size)

    @gpu_stage("transcribe_release")
    def _release_whisper(self) -> None:
        self._flush_gpu_cache()

    @gpu_stage("align_load")
    def _load_align_model(self, language_code: str, device: str):
        return whisperx.load_align_model(language_code=language_code, device=device)

    @gpu_stage("align")
    def _align(self, segments, model_a, metadata, audio, device: str):
        return whisperx.align(
            segments, model_a, metadata, audio, device,
            return_char_alignments=False,
        )

    @gpu_stage("align_release")
    def _release_align_model(self) -> None:
        self._flush_gpu_cache()

    @gpu_stage("diarize_load")
    def _load_diarize_model(self, hf_token: Optional[str], device: str):
        return DiarizationPipeline(use_auth_token=hf_token, device=device)

    @gpu_stage("diarize")
    def _diarize(self, diarize_model, audio, aligned_transcription):
        diarize_segments = diarize_model(audio)
        return whisperx.assign_word_speakers(diarize_segments, aligned_transcription)

    @gpu_stage("diarize_release")
    def _release_diarize_model(self) -> None:
        self._flush_gpu_cache()

    @gpu_stage("group")
    def _group_speakers(self, diarized_result) -> list:
        print("Aggregating diarized results")
        aggregated: list[dict] = []
        for segment in diarized_result["segments"]:
            speaker = segment.get("speaker", "Unknown")
            text = segment["text"]
            if aggregated and aggregated[-1]["speaker"] == speaker:
                aggregated[-1]["text"] += f" {text}"
            else:
                aggregated.append({"speaker": speaker, "text": text})
        return aggregated


if __name__ == "__main__":
    try:
        TranscriberQueueHandler().listen()
    except Exception as err:
        sentry_sdk.capture_exception(err)
        raise
