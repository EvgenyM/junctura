"""
Summarizer worker:
  1. GET transcription content from Django API
  2. run the configured summarizer backend (simple / map_reduce / refine / map_refine)
  3. POST summary (raw + cleaned) to Django
  4. terminal stage — publishes to `results` queue via base class
"""
from __future__ import annotations

import os
import time

import sentry_sdk

from constants import (
    PARAM_SUMMARIZER_QUEUE,
    STAGE_SUMMARIZE,
    SUMMARIZER_TYPE_SIMPLE, SUMMARIZER_TYPE_MAP_REDUCE,
    SUMMARIZER_TYPE_REFINE, SUMMARIZER_TYPE_MAP_REFINE,
    TASK_CONTENT_ID,
)
from queue_handler import QueueHandler
from queues.metrics import (
    summarizer_backend,
    summarizer_input_turns,
    summarizer_chunks_total,
    summarizer_duration_seconds_total,
    SummarizerGpuPoller,
)
from summarizers.langchain_summarizer import LangChainSummarizer
from summarizers.langchain_refine_summarizer import LangChainRefineSummarizer
from summarizers.langchain_map_refine_summarizer import LangChainMapRefineSummarizer
from summarizers.simple_summarizer import SimpleSummarizer

from glitchtip_dsn import resolve_glitchtip_dsn

if dsn := resolve_glitchtip_dsn():
    sentry_sdk.init(dsn=dsn, traces_sample_rate=1.0)

SUMMARIZER_TYPE = os.getenv("SUMMARIZER_TYPE", SUMMARIZER_TYPE_SIMPLE)


class SummarizerQueueHandler(QueueHandler):

    stage = STAGE_SUMMARIZE
    next_routing_key = None  # terminal — base class publishes to results
    gpu_poller_cls = SummarizerGpuPoller
    model_cache_targets = [
        ("summarizer/huggingface", "/root/.cache/huggingface"),
        ("summarizer/tiktoken", "/root/.cache/tiktoken"),
    ]

    def __init__(self):
        super().__init__(
            queue_name=PARAM_SUMMARIZER_QUEUE,
            routing_key=PARAM_SUMMARIZER_QUEUE,
        )
        if SUMMARIZER_TYPE == SUMMARIZER_TYPE_SIMPLE:
            self.summarizer = SimpleSummarizer()
            _backend_id = 1
        elif SUMMARIZER_TYPE == SUMMARIZER_TYPE_REFINE:
            self.summarizer = LangChainRefineSummarizer()
            _backend_id = 3
        elif SUMMARIZER_TYPE == SUMMARIZER_TYPE_MAP_REFINE:
            self.summarizer = LangChainMapRefineSummarizer()
            _backend_id = 4
        else:
            self.summarizer = LangChainSummarizer()
            _backend_id = 2
        summarizer_backend.labels(queue=self.queue_name).set(_backend_id)
        self.summarizer._gpu_poller = self._gpu_poller

    def process(self, task_info: dict) -> dict:
        content_id = task_info[TASK_CONTENT_ID]

        # Fetch diarized transcription from the Django API
        content_data = self.api.get_content(content_id)
        transcriptions = content_data.get("transcriptions", [])
        if not transcriptions:
            raise RuntimeError(
                f"No transcription found for {content_id} — "
                f"cannot summarize without transcription content"
            )
        raw_record = transcriptions[0]["content"]

        summarizer_input_turns.labels(queue=self.queue_name).set(len(raw_record))

        t0 = time.perf_counter()
        raw_result, cleaned_result = self.summarizer.summarize_record(raw_record)
        summarizer_duration_seconds_total.labels(queue=self.queue_name).inc(
            time.perf_counter() - t0
        )

        if getattr(self.summarizer, 'use_vllm_backend', False):
            model_name = getattr(self.summarizer, 'vllm_model', '')
            context_size = getattr(self.summarizer, 'vllm_model_max_context_size', 0)
        else:
            model_name = getattr(self.summarizer, 'ollama_model', '')
            context_size = getattr(self.summarizer, 'ollama_model_max_context_size', 0)
        strategy = getattr(self.summarizer, 'summarizer_name', '')

        self.api.post_summary(content_id, {
            "model_name": model_name,
            "context_size": context_size,
            "strategy": strategy,
            "raw_content": raw_result,
            "cleaned_content": cleaned_result,
        })

        print("Summarization completed")
        return {TASK_CONTENT_ID: content_id}


if __name__ == "__main__":
    try:
        SummarizerQueueHandler().listen()
    except Exception as err:
        sentry_sdk.capture_exception(err)
        raise
