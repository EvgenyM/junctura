import time

from langchain_core.prompts import PromptTemplate
from langchain_core.documents import Document
from .langchain_refine_summarizer import LangChainRefineSummarizer, RefineLoggingCallback
from .base_summarizer import LANGCHAIN_DEBUG
from queues.metrics import gpu_stage
from .metrics import (
    map_refine_map_duration_seconds,
    map_refine_invoke_duration_seconds,
    map_refine_invoke_total,
    map_refine_chunks_per_job,
    map_refine_output_length_chars,
)


class LangChainMapRefineSummarizer(LangChainRefineSummarizer):
    """
    Two-phase summarizer: parallel map over raw chunks, then sequential
    refine over the compressed map summaries.

    Advantage over plain refine: each refine step receives a ~500-token
    map summary instead of an ~8K raw chunk, so the growing running
    summary competes less for context space and early chunks stay visible.
    """

    summarizer_name = "map_refine"

    def __init__(self):
        super(LangChainMapRefineSummarizer, self).__init__()

    def summarize(self, content: []):
        split_content = self.split_content_into_chunks_to_fit_model_context(content)
        n = len(split_content)
        map_num_predict = self.map_response_max_tokens(n)

        map_refine_chunks_per_job.labels(backend=self._backend_label).observe(n)

        # ── Map phase ─────────────────────────────────────────────────────────
        map_llm = self._make_llm(map_num_predict)
        map_prompt = PromptTemplate(
            input_variables=['text'], template=self.map_prompt_text()
        )
        map_chain = map_prompt | map_llm

        print(f"[map] Starting map phase: {n} chunks, num_predict={map_num_predict}")
        t_map = time.perf_counter()
        map_results = self._map_phase(map_chain, split_content)
        map_elapsed = time.perf_counter() - t_map

        map_refine_map_duration_seconds.labels(backend=self._backend_label).observe(map_elapsed)
        print(f"[map] Map phase done in {map_elapsed:.1f}s")
        for i, result in enumerate(map_results, 1):
            token_est = len(result.replace('\n', ' ').split())
            print(f"[map] Chunk {i}/{n}: ~{token_est} tokens out")
            if LANGCHAIN_DEBUG:
                print(f"[map] --- chunk {i} ---\n{result}\n--- end ---")

        # ── Refine phase ──────────────────────────────────────────────────────
        map_documents = [Document(result) for result in map_results]
        refine_chain = self.llm_chain(n)
        callback = RefineLoggingCallback(n_chunks=n, debug=LANGCHAIN_DEBUG)

        print(f"[refine] Starting refine phase: {n} map summaries, "
              f"num_predict={self.model_output_max_token()}")

        t0 = time.perf_counter()
        status = "success"
        try:
            result = self._invoke_chain(refine_chain, map_documents, callback)
            map_refine_output_length_chars.labels(backend=self._backend_label).observe(len(result))
            print(f"[refine] Complete. Output: {len(result)} chars")
            return result
        except Exception:
            status = "error"
            raise
        finally:
            map_refine_invoke_duration_seconds.labels(
                backend=self._backend_label, status=status
            ).observe(time.perf_counter() - t0)
            map_refine_invoke_total.labels(
                backend=self._backend_label, status=status
            ).inc()

    @gpu_stage("map")
    def _map_phase(self, map_chain, split_content: list) -> list:
        return map_chain.batch([{'text': chunk} for chunk in split_content])
