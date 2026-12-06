import time
import requests

from .base_summarizer import BaseSummarizer
from queues.metrics import gpu_stage
from .metrics import (
    simple_ollama_call_duration_seconds,
    simple_ollama_calls_total,
    simple_chunks_per_job,
    simple_response_length_chars,
)


class SimpleSummarizer(BaseSummarizer):

    summarizer_name = "simple"

    def __init__(self):
        super(SimpleSummarizer, self).__init__()

    def summarize(self, content: []) -> str:
        documents = self.split_content_into_chunks_to_fit_model_context(content)
        n = len(documents)
        simple_chunks_per_job.observe(n)

        map_num_predict = self.map_response_max_tokens(n)
        print(f"[map] Starting map phase: {n} chunks, map num_predict={map_num_predict}")

        map_responses = self._map_phase(documents, map_num_predict)

        combined_text = "\n".join(map_responses)
        combined_rough = self.rough_token_count(combined_text)
        combine_prompt_rough = self.rough_token_count(self.combine_prompt_text())
        budget = self.model_context_size() - combine_prompt_rough
        if combined_rough > budget:
            print(f"[combine] WARNING: combined map responses (~{combined_rough} tokens) exceed "
                  f"combine budget (~{budget} tokens). rough_token_count is word-based and may "
                  f"underestimate subword tokenisation — actual overflow may be worse.")
        print(f"[combine] Map phase done. Combined text ~{combined_rough} tokens")
        return self._combine_phase(combined_text)

    @gpu_stage("map")
    def _map_phase(self, documents: list, map_num_predict: int) -> list:
        map_responses = []
        for i, document in enumerate(documents, 1):
            print(f"[map] Processing chunk {i}/{len(documents)}")
            populated_map_prompt = self.map_prompt_text().format(text=document)
            map_responses.append(self.query_ollama_endpoint(
                prompt=populated_map_prompt,
                temperature=self.ollama_model_temperature,
                context_size=self.model_context_size(),
                num_predict=map_num_predict,
                thinking=self.thinking,
                _phase="map",
            ))
        return map_responses

    @gpu_stage("combine")
    def _combine_phase(self, combined_text: str) -> str:
        populated_combine_prompt = self.combine_prompt_text().format(text=combined_text)
        return self.query_ollama_endpoint(
            prompt=populated_combine_prompt,
            temperature=self.ollama_model_temperature,
            context_size=self.model_context_size(),
            num_predict=self.model_output_max_token(),
            thinking=self.thinking,
            _phase="combine",
        )

    def query_ollama_endpoint(self, prompt: str, temperature, context_size: int,
                              num_predict: int, thinking: bool, _phase: str = "map") -> str:
        """
        Internal: _phase is passed by the instrumented callers below
        to distinguish map vs combine calls in metrics.
        """
        t0 = time.perf_counter()
        status = "success"
        prompt_tokens = self.rough_token_count(prompt)
        backend = "vLLM" if self.use_vllm_backend else "Ollama"
        print(f"[{_phase}] Sending prompt to {backend} (~{prompt_tokens} tokens, ctx={context_size}, "
              f"num_predict={num_predict})")
        try:
            if self.use_vllm_backend:
                response = requests.post(
                    f"{self.vllm_endpoint}chat/completions",
                    json={
                        "model": self.vllm_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": num_predict,
                        "temperature": temperature,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                    headers=self.vllm_headers(),
                    timeout=self.ollama_request_timeout,
                )
                if response.status_code == 200:
                    text = response.json()["choices"][0]["message"]["content"]
                else:
                    status = "error"
                    print(f"Error {response.status_code}: {response.text}")
                    return ""
            else:
                response = requests.post(f"{self.ollama_endpoint}/api/generate", json={
                    "model": self.ollama_model,
                    "prompt": prompt,
                    "options": {
                        "temperature": temperature,
                        "num_ctx": context_size,
                        "num_predict": num_predict,
                    },
                    "stream": False,
                    "think": thinking
                }, timeout=self.ollama_request_timeout)
                if response.status_code == 200:
                    text = response.json()["response"]
                else:
                    status = "error"
                    print(f"Error {response.status_code}: {response.text}")
                    return ""
            simple_response_length_chars.labels(phase=_phase).observe(len(text))
            return text
        except Exception:
            status = "error"
            raise
        finally:
            simple_ollama_call_duration_seconds.labels(phase=_phase, status=status).observe(
                time.perf_counter() - t0
            )
            simple_ollama_calls_total.labels(phase=_phase, status=status).inc()



