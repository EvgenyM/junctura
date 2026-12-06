from prometheus_client import Counter, Histogram

# ── Unified per-job invoke metric (all backends) ──────────────────────────────

summarizer_invoke_duration_seconds = Histogram(
    "summarizer_invoke_duration_seconds",
    "Wall-clock time for a complete summarization job (summarize + postprocess excluded)",
    labelnames=["strategy", "status"],  # strategy: simple | langchain | refine | map_refine
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

summarizer_invoke_total = Counter(
    "summarizer_invoke_total",
    "Total summarization jobs",
    labelnames=["strategy", "status"],
)

# ── BaseSummarizer metrics ────────────────────────────────────────────────────

summarizer_content_chunks = Histogram(
    "summarizer_content_chunks",
    "Number of chunks the transcript was split into before summarization",
    buckets=(1, 2, 3, 5, 8, 10, 15, 20, 30),
)

summarizer_input_tokens_estimate = Histogram(
    "summarizer_input_tokens_estimate",
    "Rough token count of the full transcript before splitting",
    buckets=(512, 1024, 2048, 4096, 8192, 16384, 32768, 65536),
)

summarizer_resource_releases_total = Counter(
    "summarizer_resource_releases_total",
    "Times Ollama was asked to unload the model (strict resource management)",
)

summarizer_resource_release_duration_seconds = Histogram(
    "summarizer_resource_release_duration_seconds",
    "Time for Ollama to acknowledge a model unload request",
    buckets=(0.1, 0.5, 1, 5, 10, 30),
)

# ── SimpleSummarizer metrics ──────────────────────────────────────────────────

simple_ollama_call_duration_seconds = Histogram(
    "summarizer_simple_ollama_call_duration_seconds",
    "Latency of individual Ollama /api/generate calls",
    labelnames=["phase", "status"],   # phase: map | combine  status: success | error
    buckets=(1, 5, 10, 30, 60, 120, 300, 600),
)

simple_ollama_calls_total = Counter(
    "summarizer_simple_ollama_calls_total",
    "Total Ollama calls made by SimpleSummarizer",
    labelnames=["phase", "status"],
)

simple_chunks_per_job = Histogram(
    "summarizer_simple_chunks_per_job",
    "Number of map chunks per summarization job",
    buckets=(1, 2, 3, 5, 8, 10, 15, 20, 30),
)

simple_response_length_chars = Histogram(
    "summarizer_simple_response_length_chars",
    "Character length of Ollama responses",
    labelnames=["phase"],
    buckets=(100, 500, 1000, 2000, 5000, 10000, 20000),
)

# ── LangChainSummarizer (map-reduce) metrics ──────────────────────────────────

langchain_invoke_duration_seconds = Histogram(
    "summarizer_langchain_invoke_duration_seconds",
    "Wall-clock time for the full LangChain map-reduce chain invocation",
    labelnames=["backend", "status"],   # backend: ollama | vllm
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

langchain_invoke_total = Counter(
    "summarizer_langchain_invoke_total",
    "Total LangChain chain invocations",
    labelnames=["backend", "status"],
)

langchain_chunks_per_job = Histogram(
    "summarizer_langchain_chunks_per_job",
    "Number of documents (chunks) passed to the map-reduce chain",
    labelnames=["backend"],
    buckets=(1, 2, 3, 5, 8, 10, 15, 20, 30),
)

langchain_output_length_chars = Histogram(
    "summarizer_langchain_output_length_chars",
    "Character length of the final summarization output",
    labelnames=["backend"],
    buckets=(100, 500, 1000, 2000, 5000, 10000, 20000),
)

# ── LangChainRefineSummarizer metrics ─────────────────────────────────────────

refine_invoke_duration_seconds = Histogram(
    "summarizer_refine_invoke_duration_seconds",
    "Wall-clock time for the full LangChain refine chain invocation",
    labelnames=["backend", "status"],
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

refine_invoke_total = Counter(
    "summarizer_refine_invoke_total",
    "Total LangChain refine chain invocations",
    labelnames=["backend", "status"],
)

refine_chunks_per_job = Histogram(
    "summarizer_refine_chunks_per_job",
    "Number of chunks passed to the refine chain",
    labelnames=["backend"],
    buckets=(1, 2, 3, 5, 8, 10, 15, 20, 30),
)

refine_output_length_chars = Histogram(
    "summarizer_refine_output_length_chars",
    "Character length of the final refine summarization output",
    labelnames=["backend"],
    buckets=(100, 500, 1000, 2000, 5000, 10000, 20000),
)

# ── LangChainMapRefineSummarizer metrics ──────────────────────────────────────

map_refine_map_duration_seconds = Histogram(
    "summarizer_map_refine_map_duration_seconds",
    "Wall-clock time for the map phase of the map-refine chain",
    labelnames=["backend"],
    buckets=(1, 5, 10, 30, 60, 120, 300, 600),
)

map_refine_invoke_duration_seconds = Histogram(
    "summarizer_map_refine_invoke_duration_seconds",
    "Wall-clock time for the full map-refine chain invocation",
    labelnames=["backend", "status"],
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1800),
)

map_refine_invoke_total = Counter(
    "summarizer_map_refine_invoke_total",
    "Total map-refine chain invocations",
    labelnames=["backend", "status"],
)

map_refine_chunks_per_job = Histogram(
    "summarizer_map_refine_chunks_per_job",
    "Number of chunks processed in a map-refine job",
    labelnames=["backend"],
    buckets=(1, 2, 3, 5, 8, 10, 15, 20, 30),
)

map_refine_output_length_chars = Histogram(
    "summarizer_map_refine_output_length_chars",
    "Character length of the final map-refine summarization output",
    labelnames=["backend"],
    buckets=(100, 500, 1000, 2000, 5000, 10000, 20000),
)
