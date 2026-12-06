"""
Submit a URL to the junctura pipeline via the Django API.

Usage:
    python test/pipeline_runner.py <media_url> [--force] [--force-stages extract,transcribe]
"""
import argparse
import os
import sys

import httpx


def main():
    parser = argparse.ArgumentParser(description="Submit a URL to the junctura pipeline")
    parser.add_argument("url", help="Media URL to process")
    parser.add_argument("--force", action="store_true", help="Force reprocessing all stages")
    parser.add_argument(
        "--force-stages", default="",
        help="Comma-separated list of stages to force (e.g. extract,transcribe)",
    )
    args = parser.parse_args()

    api_base = os.environ.get("API_BASE_URL", "http://localhost:8000")
    token = os.environ.get("WORKER_API_TOKEN", "")

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "source_url": args.url,
        "force": args.force,
    }
    if args.force_stages:
        payload["force_stages"] = [s.strip() for s in args.force_stages.split(",")]

    print(f"Submitting: {args.url}")
    print(f"  API: {api_base}/api/content")
    if args.force:
        print("  Force: all stages")
    if args.force_stages:
        print(f"  Force stages: {args.force_stages}")

    resp = httpx.post(
        f"{api_base}/api/content",
        json=payload,
        headers=headers,
        timeout=30.0,
    )
    resp.raise_for_status()
    data = resp.json()

    print(f"\nContent ID: {data['content_id']}")
    if data.get("cached"):
        print("  (cached — no new jobs created)")
    for job in data.get("jobs", []):
        print(f"  Job: {job['stage']} → {job['status']}")


if __name__ == "__main__":
    main()
