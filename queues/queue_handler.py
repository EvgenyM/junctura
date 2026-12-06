"""
Base class for pipeline workers (extractor / transcriber / summarizer).

Each worker listens on its own queue, processes one task, and — on success —
publishes a small reference-only message to the next queue in the chain.
Structured content (transcription JSON, summary HTML) lives in PostgreSQL
via the Django API; binary blobs in MinIO. This class owns:

* PATCHing the relevant Job row to running/done/failed via the API
* publishing the downstream message after persistence
* surfacing failures on `results.e` so Django can notify

Subclasses implement `stage`, `next_routing_key`, and `process(task_info)`
which returns the body for the next queue (or None for terminal stages).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import socket
import subprocess
import sys
import time
import traceback
from abc import abstractmethod
from typing import Optional, Type

import sentry_sdk
from pika import spec
from pika.adapters.blocking_connection import BlockingChannel

from constants import (
    PARAM_RESULT_QUEUE,
    TASK_CONTENT_ID,
    TASK_SOURCE_URL,
    WORKER_ERROR_MAX_CHARS,
)
from content_id import compute_content_id
from queues.amqp_connection_manager import AMQPConnectionManager
from queues.api_client import ApiClient
from queues.metrics import (
    message_processing_duration_seconds,
    messages_in_flight,
    messages_processed_total,
    start_metrics_server,
)

GPU_POLLER_INTERVAL_S = float(os.getenv("GPU_POLLER_INTERVAL_S", "0.5"))


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _resolve_content_id(task_info: dict) -> str:
    cid = task_info.get(TASK_CONTENT_ID)
    if cid:
        return cid
    url = task_info.get(TASK_SOURCE_URL) or task_info.get("message_media_url") or ""
    if not url:
        raise ValueError("Message has neither content_id nor source_url")
    return compute_content_id(url)


class QueueHandler:
    # Subclasses override these three class attributes.
    stage: str = ""
    next_routing_key: Optional[str] = None  # None = terminal (publishes `results`)
    # Optional GPU profiling — set to a poller class (GpuMemoryPoller /
    # SummarizerGpuPoller) to enable per-stage GPU memory sampling. The base
    # class owns the poller lifecycle so subclass `process()` stays pipeline-
    # focused; `@gpu_stage(...)` decorators continue to resolve via
    # `self._gpu_poller`.
    gpu_poller_cls: Optional[Type] = None
    # (service-prefix, local-dir) pairs to push to MinIO after each successful
    # job. Empty by default = no-op. See docs/minio-model-registry.md.
    model_cache_targets: list[tuple[str, str]] = []

    def __init__(self, queue_name: str, routing_key: str):
        self.queue_name = queue_name
        self.routing_key = routing_key
        self.ampq_connection_manager = AMQPConnectionManager()
        self.api = ApiClient()
        self.worker_id = os.environ.get("HOSTNAME", "") or socket.gethostname()
        self._gpu_poller = (
            self.gpu_poller_cls(interval_s=GPU_POLLER_INTERVAL_S)
            if self.gpu_poller_cls is not None
            else None
        )
        self._cache_push_proc: Optional[subprocess.Popen] = None

    # ── Run loop ───────────────────────────────────────────────────────────

    def listen(self):
        start_metrics_server()
        cm = self.ampq_connection_manager
        print(
            f"Connecting to broker: {cm.broker}:{cm.broker_port}"
            f" to {cm.broker_vhost} as {cm.broker_user}"
        )

        channel = cm.get_channel()
        channel.exchange_declare(exchange=cm.exchange_name, exchange_type="topic")
        channel.queue_declare(queue=self.queue_name, exclusive=False, auto_delete=True)
        channel.queue_bind(
            exchange=cm.exchange_name,
            queue=self.queue_name,
            routing_key=self.routing_key,
        )
        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(
            queue=self.queue_name,
            auto_ack=False,
            on_message_callback=self.process_payload_callback,
        )
        print(" [*] Waiting for messages.")
        channel.start_consuming()

    # ── Per-message lifecycle ──────────────────────────────────────────────

    # noinspection PyUnusedLocal
    def process_payload_callback(
        self,
        channel: BlockingChannel,
        method: spec.Basic.Deliver,
        properties: spec.BasicProperties,
        body: bytes,
    ):
        task_info = json.loads(body.decode("utf-8"))
        print(
            f" [x] Received a task, routing_key: {method.routing_key} "
            f"content_id: {task_info.get('content_id', '?')}"
        )

        messages_in_flight.labels(queue=self.queue_name).inc()
        start = time.perf_counter()
        content_id = None

        try:
            content_id = _resolve_content_id(task_info)
            task_info.setdefault(TASK_CONTENT_ID, content_id)

            self.api.patch_job(
                content_id=content_id,
                stage=self.stage,
                status="running",
                worker_id=self.worker_id,
                started_at=_now(),
            )

            if self._gpu_poller is not None:
                self._gpu_poller.start()
            try:
                next_body = self.process(task_info)
            finally:
                if self._gpu_poller is not None:
                    self._gpu_poller.stop()

            self.api.patch_job(
                content_id=content_id,
                stage=self.stage,
                status="done",
                finished_at=_now(),
            )
            self._publish_next(next_body, content_id)
            messages_processed_total.labels(
                queue=self.queue_name, status="success",
            ).inc()
            self._post_job_hook()
        except Exception as err:
            sentry_sdk.capture_exception(err)
            err_text = traceback.format_exc()
            print(f"An error occurred: {err}, routing_key: {method.routing_key}")
            self._report_failure(content_id, err_text)
            messages_processed_total.labels(
                queue=self.queue_name, status="error",
            ).inc()
        finally:
            message_processing_duration_seconds.labels(queue=self.queue_name).observe(
                time.perf_counter() - start
            )
            messages_in_flight.labels(queue=self.queue_name).dec()
            channel.basic_ack(delivery_tag=method.delivery_tag)

        print(f"Completed task, routing_key={method.routing_key}")

    # ── Downstream dispatch ────────────────────────────────────────────────

    def _publish_next(self, next_body: Optional[dict], content_id: str) -> None:
        if self.next_routing_key is None:
            # Terminal stage — let Django's results consumer drive the
            # notification side-effects.
            payload = next_body or {TASK_CONTENT_ID: content_id}
            payload.setdefault(TASK_CONTENT_ID, content_id)
            self.ampq_connection_manager.publish_to_queue(
                routing_key=PARAM_RESULT_QUEUE,
                message=json.dumps(payload),
            )
            return
        if next_body is None:
            next_body = {TASK_CONTENT_ID: content_id}
        next_body.setdefault(TASK_CONTENT_ID, content_id)
        self.ampq_connection_manager.publish_to_queue(
            routing_key=self.next_routing_key,
            message=json.dumps(next_body),
        )

    def _report_failure(self, content_id: Optional[str], error_text: str) -> None:
        # Best-effort PATCH — don't let a failed PATCH mask the original error.
        truncated = error_text[-WORKER_ERROR_MAX_CHARS:]
        if content_id:
            try:
                self.api.patch_job(
                    content_id=content_id,
                    stage=self.stage,
                    status="failed",
                    error=truncated,
                    finished_at=_now(),
                )
            except Exception:
                sentry_sdk.capture_exception()

        self.ampq_connection_manager.publish_to_queue(
            routing_key=f"{PARAM_RESULT_QUEUE}.e",
            message=json.dumps({
                TASK_CONTENT_ID: content_id or "",
                "stage": self.stage,
                "error": truncated,
            }),
        )

    # ── Model-cache push hook ──────────────────────────────────────────────

    def _post_job_hook(self) -> None:
        """Spawn a non-blocking `model_cache.py push` per target. If the
        previous push is still running we skip — pushes are idempotent and
        delta-only, so missing one is harmless."""
        if not self.model_cache_targets:
            return
        if self._cache_push_proc is not None and self._cache_push_proc.poll() is None:
            return
        last_proc: Optional[subprocess.Popen] = None
        for service, local_dir in self.model_cache_targets:
            try:
                last_proc = subprocess.Popen(
                    [sys.executable, "scripts/model_cache.py", "push", service, local_dir],
                    env={**os.environ, "PYTHONPATH": "."},
                    stdout=sys.stdout,
                    stderr=sys.stderr,
                )
            except Exception as e:
                print(
                    f"[queue_handler] _post_job_hook: spawn failed for {service} ({e})",
                    flush=True,
                )
        self._cache_push_proc = last_proc

    # ── Subclass contract ──────────────────────────────────────────────────

    @abstractmethod
    def process(self, task_info: dict) -> Optional[dict]:
        """
        Do the stage's work. Return the message body to publish on the
        next queue, or None to fall back to {"content_id": ...}.
        """
        raise NotImplementedError
