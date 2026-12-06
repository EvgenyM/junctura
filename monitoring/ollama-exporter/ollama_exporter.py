"""
ollama_exporter.py
------------------
Lightweight Prometheus exporter for Ollama.
Polls /api/tags and /api/ps and exposes metrics on :9000/metrics.

No dependencies beyond the standard library + prometheus_client.
Install: pip install prometheus-client
"""

import os
import time
import logging
import urllib.request
import urllib.error
import json
from prometheus_client import (
    start_http_server, Gauge, Counter, REGISTRY, PROCESS_COLLECTOR, PLATFORM_COLLECTOR
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ollama-exporter")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
SCRAPE_INTERVAL = int(os.getenv("OLLAMA_EXPORTER_SCRAPE_INTERVAL", "15"))
LISTEN_PORT = int(os.getenv("OLLAMA_EXPORTER_LISTEN_PORT", "9000"))
REQUEST_TIMEOUT = int(os.getenv("OLLAMA_EXPORTER_REQUEST_TIMEOUT", "5"))

# ── Metric definitions ────────────────────────────────────────────────────────

ollama_up = Gauge(
    "ollama_up",
    "1 if the Ollama server is reachable, 0 otherwise",
)

ollama_model_size_bytes = Gauge(
    "ollama_model_size_bytes",
    "Size of each pulled model on disk",
    labelnames=["model", "family", "parameter_size", "quantization"],
)

ollama_models_total = Gauge(
    "ollama_models_total",
    "Total number of models pulled",
)

ollama_running_model_size_bytes = Gauge(
    "ollama_running_model_size_bytes",
    "VRAM size of each currently loaded (running) model",
    labelnames=["model"],
)

ollama_running_models_total = Gauge(
    "ollama_running_models_total",
    "Number of models currently loaded in VRAM",
)

ollama_model_expires_seconds = Gauge(
    "ollama_model_expires_seconds",
    "Unix timestamp when the model will be unloaded from VRAM (keep-alive expiry)",
    labelnames=["model"],
)

ollama_scrape_errors_total = Counter(
    "ollama_scrape_errors_total",
    "Total number of failed Ollama API scrapes",
    labelnames=["endpoint"],
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def fetch(path: str) -> dict | None:
    url = f"{OLLAMA_URL}{path}"
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read())
    except Exception as e:
        log.warning("Failed to fetch %s: %s", url, e)
        ollama_scrape_errors_total.labels(endpoint=path).inc()
        return None


# ── Scrape loop ───────────────────────────────────────────────────────────────

def scrape():
    # ── Liveness — use /api/tags as the health probe (root returns 404) ──────
    tags_check = fetch("/api/tags")
    ollama_up.set(0 if tags_check is None else 1)

    # ── Pulled models (/api/tags) ─────────────────────────────────────────────
    tags_data = tags_check  # reuse the liveness fetch — no second request needed
    if tags_data:
        models = tags_data.get("models", [])
        ollama_models_total.set(len(models))

        # Clear stale label sets before re-setting
        ollama_model_size_bytes.clear()

        for m in models:
            details = m.get("details", {})
            ollama_model_size_bytes.labels(
                model=m["name"],
                family=details.get("family", "unknown"),
                parameter_size=details.get("parameter_size", "unknown"),
                quantization=details.get("quantization_level", "unknown"),
            ).set(m.get("size", 0))

    # ── Running models (/api/ps) ──────────────────────────────────────────────
    ps_data = fetch("/api/ps")
    if ps_data:
        running = ps_data.get("models", [])
        ollama_running_models_total.set(len(running))

        ollama_running_model_size_bytes.clear()
        ollama_model_expires_seconds.clear()

        for m in running:
            name = m.get("name", "unknown")
            ollama_running_model_size_bytes.labels(model=name).set(
                m.get("size_vram", m.get("size", 0))
            )
            # expires_at is an ISO8601 string — convert to unix timestamp
            expires_at = m.get("expires_at")
            if expires_at:
                try:
                    from datetime import datetime
                    dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                    ollama_model_expires_seconds.labels(model=name).set(
                        dt.timestamp()
                    )
                except Exception:
                    pass


def main():
    # Remove default process/platform collectors — we only want Ollama metrics
    REGISTRY.unregister(PROCESS_COLLECTOR)
    REGISTRY.unregister(PLATFORM_COLLECTOR)

    start_http_server(LISTEN_PORT)
    log.info(
        "Ollama exporter listening on :%d, polling %s every %ds",
        LISTEN_PORT, OLLAMA_URL, SCRAPE_INTERVAL,
    )

    while True:
        try:
            scrape()
        except Exception as e:
            log.error("Unexpected error during scrape: %s", e)
        time.sleep(SCRAPE_INTERVAL)


if __name__ == "__main__":
    main()
