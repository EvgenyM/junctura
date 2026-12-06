#!/usr/bin/env python3
"""
Local summarize smoke for the CPU-only stack (scripts/local.sh).

Drives summarizer -> host LLM -> Django API -> results consumer twice on a
fixed synthetic transcript and checks that the second, in-place re-summary
keeps the row and its created_at but bumps updated_at.

NOT a substitute for /smoke: extract and transcribe are bypassed (the
transcript is posted through the worker API). It proves the summarize path
and the Summary.updated_at contract on a box without an NVIDIA GPU.

Usage:
    python3 scripts/local_smoke_summarize.py [--timeout SECONDS]

Stdlib only. Reads env/config.env + env/local.env for credentials, talks to
the API on 127.0.0.1:8000 and the RabbitMQ management API on 127.0.0.1:15672.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "http://127.0.0.1:8000"
RABBIT_API = "http://127.0.0.1:15672"
SMOKE_URL = "local-smoke://summarize/v1"
POLL_S = 3

TRANSCRIPT = [
    ("SPEAKER_00", "Thanks for making time. The bakery has been sold out by ten every Saturday "
                   "for two months, and we are still throwing away bread on Tuesdays."),
    ("SPEAKER_01", "That pattern usually means production is planned on gut feeling rather than "
                   "on demand. How do you decide how many loaves to bake each morning?"),
    ("SPEAKER_00", "Honestly, my head baker looks at last week and adds a bit. We have no "
                   "pre-orders and no record of what sold out at what time."),
    ("SPEAKER_01", "Then the cheapest first step is a sell-out log. Every time an item runs out, "
                   "write down the time. After three weeks you will know your real demand curve."),
    ("SPEAKER_00", "We can do that. What about pre-orders? Customers keep asking for them, "
                   "especially for sourdough and the cardamom buns."),
    ("SPEAKER_01", "Pre-orders help in two ways: guaranteed revenue and a demand signal before "
                   "you start the dough. I would open them for Saturday only, closing Thursday at noon."),
    ("SPEAKER_00", "Thursday noon works for the sourdough schedule, it needs a long cold proof. "
                   "Should we take payment upfront?"),
    ("SPEAKER_01", "Yes. Unpaid pre-orders have a no-show rate of fifteen to twenty percent in "
                   "small food businesses. Paid ones are usually under three percent."),
    ("SPEAKER_00", "And Tuesdays? That is where the waste is, around thirty loaves a week."),
    ("SPEAKER_01", "Cut Tuesday production by a third for a month, and partner with the food bank "
                   "for whatever is left at closing. Then compare the sell-out log against the waste."),
    ("SPEAKER_00", "My worry is regulars who come late on Saturday and find nothing left."),
    ("SPEAKER_01", "Keep a fixed walk-in allocation, say forty percent of Saturday output, that "
                   "pre-orders can never consume. Regulars keep their routine; pre-orders absorb growth."),
    ("SPEAKER_00", "So the plan is: sell-out log starting this week, Saturday pre-orders with "
                   "payment closing Thursday noon, a walk-in allocation, and a smaller Tuesday bake."),
    ("SPEAKER_01", "Exactly, and we review the numbers together in four weeks before touching "
                   "the rest of the week. One change at a time, otherwise you cannot tell what worked."),
]


def fail(msg: str) -> None:
    sys.stdout.flush()  # keep progress lines ahead of the verdict when piped
    print(f"LOCAL SMOKE [summarize]: FAIL\n  {msg}", file=sys.stderr)
    sys.exit(1)


def load_env(*paths: Path) -> dict:
    env: dict = {}
    for path in paths:
        if not path.exists():
            fail(f"{path.relative_to(ROOT)} not found — run ./scripts/local.sh up first")
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip("'\"")
    return env


def http(method: str, url: str, body=None, headers=None, basic=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if basic:
        token = base64.b64encode(f"{basic[0]}:{basic[1]}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers
    except urllib.error.URLError as e:
        fail(f"{method} {url}: {e.reason} — is the stack up? ./scripts/local.sh ps")


def ts(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def detail(cid: str) -> dict:
    status, body, _ = http("GET", f"{API}/api/content/{cid}")
    if status != 200:
        fail(f"GET /api/content/{cid} -> {status}: {body[:300]!r}")
    return json.loads(body)


def summarize_job(d: dict) -> dict:
    return next(j for j in d["jobs"] if j["stage"] == "summarize")


def publish_summarize(env: dict, cid: str) -> None:
    vhost = urllib.parse.quote(env["BROKER_VHOST"], safe="")
    exchange = urllib.parse.quote(env["EXCHANGE_NAME"], safe="")
    status, body, _ = http(
        "POST", f"{RABBIT_API}/api/exchanges/{vhost}/{exchange}/publish",
        body={
            "properties": {},
            "routing_key": "summarizer",
            "payload": json.dumps({"content_id": cid}),
            "payload_encoding": "string",
        },
        basic=(env["BROKER_USER"], env["BROKER_PW"]),
    )
    if status != 200:
        fail(f"RabbitMQ publish -> {status}: {body[:300]!r}")
    if not json.loads(body).get("routed"):
        fail("summarize message was not routed — the summarizer isn't consuming. "
             "Check: ./scripts/local.sh logs media-summarizer")


def run_once(env: dict, cid: str, label: str, timeout: float) -> tuple[dict, float]:
    before = detail(cid)
    prev = before["summaries"][0] if before["summaries"] else None
    prev_updated = ts(prev["updated_at"]) if prev else None
    prev_finished = summarize_job(before)["finished_at"]

    t0 = time.monotonic()
    publish_summarize(env, cid)
    last_status = None
    while time.monotonic() - t0 < timeout:
        d = detail(cid)
        job = summarize_job(d)
        if job["status"] != last_status:
            print(f"  [{label}] summarize: {job['status']} ({time.monotonic() - t0:.0f}s)")
            last_status = job["status"]
        if job["status"] == "failed" and job["finished_at"] != prev_finished:
            fail(f"[{label}] summarize job failed:\n{(job.get('error') or '')[-1500:]}")
        s = d["summaries"][0] if d["summaries"] else None
        if s and (prev_updated is None or ts(s["updated_at"]) > prev_updated):
            return s, time.monotonic() - t0
        time.sleep(POLL_S)
    fail(f"[{label}] no fresh summary within {timeout:.0f}s "
         f"(last job status: {last_status}). Check: ./scripts/local.sh logs media-summarizer")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--timeout", type=float, default=600, help="per-run timeout, seconds")
    args = ap.parse_args()

    env = load_env(ROOT / "env/config.env", ROOT / "env/local.env")
    worker = {"Authorization": f"Bearer {env['WORKER_API_TOKEN']}"}

    status, body, _ = http("GET", f"{API}/api/health")
    if status != 200:
        fail(f"API health -> {status}: {body[:200]!r} — ./scripts/local.sh ps")

    status, body, _ = http("POST", f"{API}/api/content",
                           body={"source_url": SMOKE_URL, "title": "Local summarize smoke"})
    if status != 200:
        fail(f"POST /api/content -> {status}: {body[:300]!r}")
    cid = json.loads(body)["content_id"]
    print(f"content_id: {cid}")

    if not detail(cid)["transcriptions"]:
        status, body, _ = http(
            "POST", f"{API}/api/content/{cid}/transcriptions", headers=worker,
            body={
                "content": [
                    {"speaker": spk, "text": text, "start": i * 12.0, "end": i * 12.0 + 11.0}
                    for i, (spk, text) in enumerate(TRANSCRIPT)
                ],
                "model_name": "synthetic",
                "language": "en",
                "speaker_count": 2,
                "segment_count": len(TRANSCRIPT),
                "duration_seconds": len(TRANSCRIPT) * 12.0,
            },
        )
        if status != 200:
            fail(f"POST transcription -> {status}: {body[:300]!r} (WORKER_API_TOKEN mismatch?)")
        print("seeded synthetic transcript")

    first, t_first = run_once(env, cid, "run 1", args.timeout)
    second, t_second = run_once(env, cid, "run 2", args.timeout)

    def text_of(s: dict) -> str:
        return s["cleaned_content"] or s["raw_content"]

    checks = {
        "run 1 summary > 100 chars": len(text_of(first)) > 100,
        "run 2 summary > 100 chars": len(text_of(second)) > 100,
        "run 2 rewrote the same row": second["id"] == first["id"],
        "created_at unchanged": second["created_at"] == first["created_at"],
        "updated_at bumped": ts(second["updated_at"]) > ts(first["updated_at"]),
        f"model is {env['LOCAL_LLM_MODEL']}": second["model_name"] == env["LOCAL_LLM_MODEL"],
    }

    deadline = time.monotonic() + 30
    while detail(cid)["processing_status"] != "completed" and time.monotonic() < deadline:
        time.sleep(1)
    checks["processing_status completed"] = detail(cid)["processing_status"] == "completed"

    status, body, headers = http("GET", f"{API}/content/{cid}/summary/")
    checks["/content/<id>/summary/ serves HTML"] = (
        status == 200 and headers.get("Content-Type", "").startswith("text/html")
    )

    for name, ok in checks.items():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not all(checks.values()):
        fail("see failed checks above")

    print(
        f"LOCAL SMOKE [summarize]: PASS\n"
        f"  content_id: {cid}\n"
        f"  model:      {second['model_name']} (ctx {second['context_size']}, {second['strategy']})\n"
        f"  run 1:      {t_first:.0f}s, {len(text_of(first))} chars\n"
        f"  run 2:      {t_second:.0f}s, {len(text_of(second))} chars\n"
        f"  created_at: {second['created_at']}\n"
        f"  updated_at: {first['updated_at']} -> {second['updated_at']}\n"
        f"  view:       {API}/content/{cid}/summary/"
    )


if __name__ == "__main__":
    main()
