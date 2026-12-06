import os
import requests
import time

from abc import abstractmethod

import yaml
from langchain.text_splitter import TokenTextSplitter
from .metrics import (
    summarizer_content_chunks,
    summarizer_input_tokens_estimate,
    summarizer_resource_releases_total,
    summarizer_resource_release_duration_seconds,
    summarizer_invoke_duration_seconds,
    summarizer_invoke_total,
)
from queues.metrics import gpu_stage

OLLAMA_ENDPOINT = os.getenv("OLLAMA_ENDPOINT")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL")
OLLAMA_MODEL_MAX_CONTEXT_SIZE = int(os.getenv("OLLAMA_MODEL_MAX_CONTEXT_SIZE"))
OLLAMA_MODEL_TEMPERATURE = float(os.getenv("OLLAMA_MODEL_TEMPERATURE"))
OLLAMA_STRICT_RESOURCE_MANAGEMENT = (
    os.getenv("OLLAMA_STRICT_RESOURCE_MANAGEMENT", "False") == "True"
)
VLLM_ENDPOINT = os.getenv("VLLM_ENDPOINT")
VLLM_MODEL = os.getenv("VLLM_MODEL")
VLLM_MODEL_MAX_CONTEXT_SIZE = int(os.getenv("VLLM_MODEL_MAX_CONTEXT_SIZE"))
VLLM_MODEL_TEMPERATURE = float(os.getenv("VLLM_MODEL_TEMPERATURE"))
VLLM_API_KEY = os.getenv("VLLM_API_KEY", "empty")
USE_VLLM_BACKEND = os.getenv("USE_VLLM_BACKEND", "False") == "True"
MODEL_CONTEXT_INPUT_ALLOCATION_RATIO = float(os.getenv("MODEL_CONTEXT_INPUT_ALLOCATION_RATIO"))
OLLAMA_SIMPLE_SUMMARIZER_ENABLE_THINKING = (
    os.getenv("OLLAMA_SIMPLE_SUMMARIZER_ENABLE_THINKING", "False") == "True"
)
OLLAMA_REQUEST_TIMEOUT = int(os.getenv("OLLAMA_REQUEST_TIMEOUT", "600"))
LANGCHAIN_DEBUG = os.getenv("LANGCHAIN_DEBUG", "False") == "True"
SUMMARIZER_PROMPT_PROFILE = os.getenv("SUMMARIZER_PROMPT_PROFILE", "conversation")
SUMMARIZER_POSTPROCESSING_ENABLED = os.getenv("SUMMARIZER_POSTPROCESSING_ENABLED", "True") == "True"

class BaseSummarizer:
    def __init__(self):
        profile_path = f"./prompts/{SUMMARIZER_PROMPT_PROFILE}.yaml"
        with open(profile_path) as f:
            self._prompts = yaml.safe_load(f)
        self.ollama_endpoint = OLLAMA_ENDPOINT
        self.ollama_model = OLLAMA_MODEL
        self.ollama_model_max_context_size = OLLAMA_MODEL_MAX_CONTEXT_SIZE
        self.ollama_model_temperature = OLLAMA_MODEL_TEMPERATURE
        self.ollama_strict_resource_management = OLLAMA_STRICT_RESOURCE_MANAGEMENT
        self.vllm_endpoint = VLLM_ENDPOINT
        self.vllm_model = VLLM_MODEL
        self.vllm_model_max_context_size = VLLM_MODEL_MAX_CONTEXT_SIZE
        self.vllm_model_temperature = VLLM_MODEL_TEMPERATURE
        self.vllm_api_key = VLLM_API_KEY
        self.use_vllm_backend = USE_VLLM_BACKEND
        self.model_context_input_allocation_ratio = MODEL_CONTEXT_INPUT_ALLOCATION_RATIO
        self.thinking = OLLAMA_SIMPLE_SUMMARIZER_ENABLE_THINKING
        self.ollama_request_timeout = OLLAMA_REQUEST_TIMEOUT
        self._gpu_poller = None

    def vllm_headers(self) -> dict:
        """
        Bearer auth for the OpenAI-compatible endpoint. The LangChain
        strategies already send VLLM_API_KEY through ChatOpenAI; the raw
        `requests` paths (simple strategy, cleanup pass) must send it too,
        or a server started with an API key rejects them. With the default
        key `empty` this is the same header ChatOpenAI sends, which a
        keyless vLLM ignores.
        """
        return {"Authorization": f"Bearer {self.vllm_api_key}"}

    @gpu_stage("postprocess")
    def postprocess(self, html: str) -> str:
        if not SUMMARIZER_POSTPROCESSING_ENABLED or 'cleanup' not in self._prompts:
            return html
        prompt = self._prompts['cleanup'].replace('{summary}', html)
        num_predict = self.model_output_max_token()
        print(f"[postprocess] Running cleanup pass (num_predict={num_predict})...")
        t0 = time.perf_counter()
        try:
            if self.use_vllm_backend:
                response = requests.post(
                    f"{self.vllm_endpoint}chat/completions",
                    json={
                        "model": self.vllm_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": num_predict,
                        "temperature": self.vllm_model_temperature,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                    headers=self.vllm_headers(),
                    timeout=self.ollama_request_timeout,
                )
                result = response.json()['choices'][0]['message']['content']
            else:
                response = requests.post(
                    f"{self.ollama_endpoint}/api/generate",
                    json={
                        "model": self.ollama_model,
                        "prompt": prompt,
                        "stream": False,
                        "think": False,
                        "options": {
                            "num_ctx": self.ollama_model_max_context_size,
                            "num_predict": num_predict,
                            "temperature": self.ollama_model_temperature,
                        },
                    },
                    timeout=self.ollama_request_timeout,
                )
                result = response.json()['response']
            print(f"[postprocess] Done in {time.perf_counter() - t0:.1f}s")
            return result
        except Exception as e:
            print(f"[postprocess] Failed ({e}), returning original")
            return html

    def release_resources(self):
        if self.use_vllm_backend:
            return
        t0 = time.perf_counter()
        requests.post(f"{self.ollama_endpoint}/api/generate", json={
            "model": self.ollama_model,
            "keep_alive": 0
        }, timeout=self.ollama_request_timeout)
        summarizer_resource_releases_total.inc()
        summarizer_resource_release_duration_seconds.observe(time.perf_counter() - t0)

    def split_content_into_chunks_to_fit_model_context(self, content: []) -> []:
        documents_as_text = []
        for statement in content:
            documents_as_text.append(f"{statement['speaker']}:{statement['text']}\n")

        full_text = "\n".join(documents_as_text)

        # Record rough input token estimate before splitting
        summarizer_input_tokens_estimate.observe(self.rough_token_count(full_text))

        text_splitter = self.get_content_splitter()
        texts = text_splitter.split_text(full_text)

        summarizer_content_chunks.observe(len(texts))

        return texts

    def get_content_splitter(self):
        max_chunk_size = self.determine_content_split_chunk_size()
        return TokenTextSplitter(
            chunk_size=max_chunk_size, chunk_overlap=int(max_chunk_size * 0.03)
        )

    def determine_content_split_chunk_size(self) -> int:
        return int(
            self.model_context_size() * self.model_context_input_allocation_ratio
            - self.rough_token_count(self.map_prompt_text())
        )

    def model_context_size(self):
        return (
            self.vllm_model_max_context_size if self.use_vllm_backend
            else self.ollama_model_max_context_size
        )

    def model_output_max_token(self):
        return int(self.model_context_size() * (1 - self.model_context_input_allocation_ratio))

    def map_response_max_tokens(self, num_chunks: int) -> int:
        """
        Cap map response length so that:
        - it doesn't exceed the natural output budget (ctx × (1-ratio)), and
        - all map responses together fit in the combine context window:
            num_chunks × X + combine_prompt_tokens ≤ ctx
        """
        natural_output = self.model_output_max_token()
        combine_prompt_tokens = self.rough_token_count(self.combine_prompt_text())
        combine_cap = (self.model_context_size() - combine_prompt_tokens) // num_chunks
        return max(64, min(natural_output, combine_cap))

    def rough_token_count(self, string: str) -> int:
        return len(string.replace("\n\n", " ").replace("\n", " ").split(" "))

    def map_prompt_text(self):
        return self._prompts['map']

    def combine_prompt_text(self):
        return self._prompts['combine']

    def summarize_record(self, content: []) -> (str, str):
        strategy = getattr(self, 'summarizer_name', 'unknown')
        status = "success"
        t0 = time.perf_counter()
        try:
            raw = self.summarize(content)
        except Exception:
            status = "error"
            raise
        finally:
            summarizer_invoke_duration_seconds.labels(strategy=strategy, status=status).observe(
                time.perf_counter() - t0
            )
            summarizer_invoke_total.labels(strategy=strategy, status=status).inc()
        cleaned = self.postprocess(raw)
        if self.ollama_strict_resource_management:
            self.release_resources()
        return raw, cleaned

    @abstractmethod
    def summarize(self, content: []):
        pass
