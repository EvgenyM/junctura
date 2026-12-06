import time
import langchain

from langchain_ollama.llms import OllamaLLM
from langchain_core.prompts import PromptTemplate
from langchain_core.documents import Document
from langchain.chains.summarize import load_summarize_chain
from langchain_core.callbacks import BaseCallbackHandler
from langchain_openai import ChatOpenAI
from .base_summarizer import BaseSummarizer, LANGCHAIN_DEBUG
from queues.metrics import gpu_stage
from .metrics import (
    langchain_invoke_duration_seconds,
    langchain_invoke_total,
    langchain_chunks_per_job,
    langchain_output_length_chars,
)

langchain.debug = False  # always off — we use our own callback for logging


class MapReduceLoggingCallback(BaseCallbackHandler):
    """
    Structured logging for the map-reduce chain.

    LangChain fires on_llm_start for each chunk individually before any
    LLM processing begins, then fires on_llm_end for each after all are done.
    So all starts fire first (~0s apart), then ~N*chunk_time later all ends fire.

    We track:
      - per-start: log chunk info (and debug: prompt dump)
      - on first end: record t0 so elapsed is wall-time of the full map batch
      - on last map end: log total map timing
      - combine start/end: normal timing (sequential, single call)
    """

    def __init__(self, n_chunks: int, debug: bool = False):
        self.n_chunks = n_chunks
        self.debug = debug
        self._start_count = 0
        self._end_count = 0
        self._map_t0 = None
        self._combine_t0 = None

    def on_llm_start(self, serialized, prompts, **kwargs):
        self._start_count += 1
        prompt = prompts[0]
        token_est = len(prompt.replace("\n", " ").split())
        if self._start_count <= self.n_chunks:
            if self._map_t0 is None:
                self._map_t0 = time.perf_counter()
            print(f"[map] Chunk {self._start_count}/{self.n_chunks} queued (~{token_est} tokens)")
            if self.debug:
                print(f"[map] --- chunk {self._start_count} prompt ---\n{prompt}\n--- end ---")
        else:
            self._combine_t0 = time.perf_counter()
            print(f"[combine] Running combine phase (~{token_est} tokens input)")
            if self.debug:
                print(f"[combine] --- prompt ---\n{prompt}\n--- end ---")

    def on_llm_end(self, response, **kwargs):
        self._end_count += 1
        text = response.generations[0][0].text if response.generations else ""
        token_est = len(text.replace("\n", " ").split())
        if self._end_count <= self.n_chunks:
            if self.debug:
                print(f"[map] --- chunk {self._end_count} response (~{token_est} tokens) ---"
                      f"\n{text}\n--- end ---")
            if self._end_count == self.n_chunks:
                elapsed = time.perf_counter() - self._map_t0
                print(f"[map] All {self.n_chunks} chunks done in {elapsed:.1f}s")
        else:
            elapsed = time.perf_counter() - self._combine_t0
            print(f"[combine] Done in {elapsed:.1f}s (~{token_est} tokens out)")
            if self.debug:
                print(f"[combine] --- response ---\n{text}\n--- end ---")

    def on_llm_error(self, error, **kwargs):
        print(f"[llm] error: {error}")


class LangChainSummarizer(BaseSummarizer):

    summarizer_name = "map_reduce"

    def __init__(self):
        super(LangChainSummarizer, self).__init__()

    @property
    def _backend_label(self) -> str:
        return "vllm" if self.use_vllm_backend else "ollama"

    def summarize(self, content: []):
        split_content = self.split_content_into_chunks_to_fit_model_context(content)
        documents = self.to_langchain_documents(split_content)
        n = len(documents)
        callback = MapReduceLoggingCallback(n_chunks=n, debug=LANGCHAIN_DEBUG)
        summary_chain = self.llm_chain(n)

        langchain_chunks_per_job.labels(backend=self._backend_label).observe(n)
        print(f"[map] Starting map phase: {n} chunks, "
              f"map num_predict={self.map_response_max_tokens(n)}")

        t0 = time.perf_counter()
        status = "success"
        try:
            result = self._invoke_chain(summary_chain, documents, callback)
            langchain_output_length_chars.labels(backend=self._backend_label).observe(len(result))
            print(f"[combine] Map-reduce complete. Output: {len(result)} chars")
            return result
        except Exception:
            status = "error"
            raise
        finally:
            langchain_invoke_duration_seconds.labels(
                backend=self._backend_label, status=status
            ).observe(time.perf_counter() - t0)
            langchain_invoke_total.labels(
                backend=self._backend_label, status=status
            ).inc()

    @gpu_stage("map_reduce")
    def _invoke_chain(self, chain, documents, callback):
        return chain.invoke(documents, config={"callbacks": [callback]})['output_text']

    def to_langchain_documents(self, split_content: []):
        return [Document(statement) for statement in split_content]

    def prepare_map_prompt(self) -> PromptTemplate:
        return PromptTemplate(input_variables=['text'], template=self.map_prompt_text())

    def prepare_combine_prompt(self) -> PromptTemplate:
        return PromptTemplate(input_variables=['text'], template=self.combine_prompt_text())

    def vllm_llm_backend(self, num_predict: int) -> ChatOpenAI:
        return ChatOpenAI(
            openai_api_base=self.vllm_endpoint,
            openai_api_key=self.vllm_api_key,
            model_name=self.vllm_model,
            temperature=self.vllm_model_temperature,
            max_tokens=num_predict,
        )

    def ollama_llm_backend(self, num_predict: int) -> OllamaLLM:
        return OllamaLLM(
            model=self.ollama_model,
            num_ctx=self.model_context_size(),
            temperature=self.ollama_model_temperature,
            base_url=self.ollama_endpoint,
            num_predict=num_predict,
            client_kwargs={"timeout": self.ollama_request_timeout},
            reasoning=self.thinking,
        )

    def _make_llm(self, num_predict: int):
        if self.use_vllm_backend:
            return self.vllm_llm_backend(num_predict)
        return self.ollama_llm_backend(num_predict)

    def llm_chain(self, n_chunks: int):
        map_llm = self._make_llm(self.map_response_max_tokens(n_chunks))
        combine_llm = self._make_llm(self.model_output_max_token())
        return load_summarize_chain(
            llm=map_llm,
            reduce_llm=combine_llm,
            chain_type='map_reduce',
            map_prompt=self.prepare_map_prompt(),
            combine_prompt=self.prepare_combine_prompt(),
            token_max=self.model_context_size(),
            verbose=False
        )
