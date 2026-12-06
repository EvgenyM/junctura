import time

from langchain_core.prompts import PromptTemplate
from langchain_core.callbacks import BaseCallbackHandler
from langchain.chains.summarize import load_summarize_chain
from .langchain_summarizer import LangChainSummarizer
from .base_summarizer import LANGCHAIN_DEBUG
from queues.metrics import gpu_stage
from .metrics import (
    refine_invoke_duration_seconds,
    refine_invoke_total,
    refine_chunks_per_job,
    refine_output_length_chars,
)


class RefineLoggingCallback(BaseCallbackHandler):
    """
    Structured logging for the refine chain.

    Unlike map-reduce, refine is sequential: on_llm_start and on_llm_end
    fire one at a time, so we can report per-chunk timing.
    """

    def __init__(self, n_chunks: int, debug: bool = False):
        self.n_chunks = n_chunks
        self.debug = debug
        self._chunk_idx = 0
        self._t0 = None

    def on_llm_start(self, serialized, prompts, **kwargs):
        self._chunk_idx += 1
        self._t0 = time.perf_counter()
        prompt = prompts[0]
        token_est = len(prompt.replace("\n", " ").split())
        label = "initial" if self._chunk_idx == 1 else "refine"
        print(f"[refine] Chunk {self._chunk_idx}/{self.n_chunks} ({label}) (~{token_est} tokens)")
        if self.debug:
            print(f"[refine] --- chunk {self._chunk_idx} prompt ---\n{prompt}\n--- end ---")

    def on_llm_end(self, response, **kwargs):
        elapsed = time.perf_counter() - self._t0
        text = response.generations[0][0].text if response.generations else ""
        token_est = len(text.replace("\n", " ").split())
        print(f"[refine] Chunk {self._chunk_idx}/{self.n_chunks} done in {elapsed:.1f}s "
              f"(~{token_est} tokens out)")
        if self.debug:
            print(f"[refine] --- chunk {self._chunk_idx} response ---\n{text}\n--- end ---")

    def on_llm_error(self, error, **kwargs):
        print(f"[refine] error: {error}")


class LangChainRefineSummarizer(LangChainSummarizer):

    summarizer_name = "refine"

    def __init__(self):
        super(LangChainRefineSummarizer, self).__init__()

    def question_prompt_text(self):
        return self._prompts['question']

    def refine_prompt_text(self):
        return self._prompts['refine']

    def llm_chain(self, n_chunks: int):
        llm = self._make_llm(self.model_output_max_token())
        return load_summarize_chain(
            llm=llm,
            chain_type='refine',
            question_prompt=PromptTemplate(
                input_variables=['text'], template=self.question_prompt_text()
            ),
            refine_prompt=PromptTemplate(
                input_variables=['existing_answer', 'text'], template=self.refine_prompt_text()
            ),
            verbose=False,
        )

    def summarize(self, content: []):
        split_content = self.split_content_into_chunks_to_fit_model_context(content)
        documents = self.to_langchain_documents(split_content)
        n = len(documents)
        callback = RefineLoggingCallback(n_chunks=n, debug=LANGCHAIN_DEBUG)
        chain = self.llm_chain(n)

        refine_chunks_per_job.labels(backend=self._backend_label).observe(n)
        print(f"[refine] Starting refine chain: {n} chunks, "
              f"num_predict={self.model_output_max_token()}")

        t0 = time.perf_counter()
        status = "success"
        try:
            result = self._invoke_chain(chain, documents, callback)
            refine_output_length_chars.labels(backend=self._backend_label).observe(len(result))
            print(f"[refine] Complete. Output: {len(result)} chars")
            return result
        except Exception:
            status = "error"
            raise
        finally:
            refine_invoke_duration_seconds.labels(
                backend=self._backend_label, status=status
            ).observe(time.perf_counter() - t0)
            refine_invoke_total.labels(
                backend=self._backend_label, status=status
            ).inc()

    @gpu_stage("refine")
    def _invoke_chain(self, chain, documents, callback):
        return chain.invoke(documents, config={"callbacks": [callback]})['output_text']
