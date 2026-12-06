# Unit Test Suite — Coverage Plan

**Goal:** Plant a `pytest` test suite that makes CLAUDE.md working
agreement #3 ("all unit tests pass before push") non-vacuous, with first
tests covering the easy pure-Python targets named in `docs/TODO.md`
plus one Django happy-path proof-of-concept.

**Architecture:** `pytest` + `pytest-django` on host (no test container —
see "Why host venv, not a container" below), sqlite-in-memory for the
Django test DB so the suite stays fast (<3s wall) and Docker-free.
Tests live under `tests/` (plural — distinct from the existing `test/`
which is the legacy `pipeline_runner.py` CLI helper). pytest config in
`pytest.ini`.

**Tech stack:** pytest 8.x · pytest-django 4.x · sqlite (test only) ·
existing `requirements/web.txt` for the Django / pika / sentry-sdk /
prometheus-client imports the targets pull in.

---

## Why host venv, not a container

For *unit* tests of pure logic, the industry default is host venv +
CI runner with `actions/setup-python` (or equivalent). Reasons:

- The tests don't need a service environment, so the container's
  reproducibility win has nothing to lock in.
- Container startup overhead (~3–10s per `pytest` invocation) kills
  the iteration loop, which is the killer feature of unit tests.
- A pinned `requirements/test.txt` + pinned Python version gets ~95%
  of the reproducibility win without the cost.
- CI runs on a fresh machine anyway (no host drift risk).

Containers earn their keep when tests need real services (PG, RabbitMQ,
Redis), when matrix-testing across multiple Python versions, or under
strict reproducibility / compliance requirements. None of those apply
here. When integration tests land later (`submit_content_internal`
end-to-end against real PG + RabbitMQ), we'll extend `compose-dev.yml`
patterns rather than build a separate slim test image.

---

## What we test, and why

### In scope (this PR)

**1. `content_id.compute_content_id` — pure hash function**
- *Why:* Identifier shared across Django + workers via `COPY` into
  each image. Misalignment (case, encoding) would silently fork the
  namespace and create duplicate content rows. Pin: 32-char lowercase
  hex, deterministic for same input, different for different inputs,
  matches `md5(url.encode("utf-8"))`, doesn't crash on non-ASCII URLs.
- *Cost:* ~5 assertions, one file.

**2. `path_utils` — pure helpers**
- *Why:* `summarized_result_path()` builds a filename suffix from
  `model_name` / `context_size` / `summarizer_name`. The colon→underscore
  and slash→underscore replacements (for `qwen2.5:9b`-style names) and
  the optional-fragment ordering are easy to break silently. `media_id()`
  is a duplicate of `compute_content_id` — testing it pins the duplicate
  and documents it for a future cleanup.
- *What we cover:* `media_id()`, `summarized_result_path()` (no
  metadata, model-only with `:` and `/`, full suffix), `audio_file_path()`,
  `diarized_result_path()`. The env-dependent functions are tested by
  monkeypatching the module attr (since values are captured at import).
- *Out:* `source_file_path()`, `source_file_exists()` (filesystem-glob;
  tmp_path fixtures, lower marginal value — defer).

**3. `constants` ↔ `web/core/models.JobStage` alignment**
- *Why:* Workers don't import Django; `constants.STAGE_*` are
  hand-maintained in lockstep with `JobStage` values. The comment in
  `constants.py` says so but nothing enforces it — drift produces
  silent routing misses.
- *Cost:* one test, three asserts.

**4. `queues.queue_handler._resolve_content_id` — branching helper**
- *Why:* Worker wire-format compatibility. Three branches (explicit
  `content_id`, `source_url` fallback, legacy `message_media_url`
  fallback) plus a `ValueError` path. Each is a contract with the
  producer.
- *Cost:* 4 tests.

**5. Django happy-path: `GET /api/content/<content_id>` —
   proof-of-concept**
- *Why:* Validates the test infra works end-to-end (pytest-django +
  sqlite + ContentItem ORM + Ninja routing) and gives one concrete
  view smoke for future expansion. Tests: 404 for unknown id; 200
  with expected fields for an inserted ContentItem.
- *Cost:* 2 tests. (The `web/junctura/settings_test.py` they need —
  sqlite override + whitenoise drop — is created up-front in Task 1.)

### Added after the first wave

**6. `Summary.updated_at` — freshness of in-place re-summaries**
  (`tests/test_summary_freshness.py`, `fix/summary-updated-at`)
- *Why:* Summaries upsert on `(content_item, model_name, context_size,
  strategy)`, so a forced re-run rewrites the row and `created_at`
  stays put. That let `/smoke` pass against a stale-looking row and
  sent a debugging session chasing a non-existent cache (see
  `docs/TODO.md`). Pin: re-POST with the same key keeps the row id and
  `created_at` but bumps `updated_at`; the content-detail API exposes
  `updated_at` and lists most-recently-updated first; the
  `/content/<id>/summary/` viewer serves the most recently updated
  summary; migration 0004's backfill copies `created_at` into
  `updated_at`.
- *How:* timestamps are pushed into the past with `QuerySet.update()`
  (bypasses `auto_now`) rather than relying on wall-clock gaps, so the
  tests are deterministic. The backfill is exercised by calling the
  migration's `RunPython` function against the live app registry — no
  migration-test framework needed.
- *Cost:* 4 tests. The viewer test checks the newest summary is on the
  page (and the other isn't) since the page wraps it, see 7.

**7. Summary reading page — `/content/<id>/summary/`**
  (`tests/test_summary_view.py`, `feat/summary-viewer-styles`)
- *Why:* The summarizer emits whole HTML documents; the view now embeds
  only the `<body>` content in its own styled page. Pin: one `<html>` /
  `<body>` per page and the document's own `<head>` dropped; the summary
  served as HTML, not escaped; the page title from the content title,
  else the summary's first `<h1>` as plain text; the source linked only
  for `http(s)` URLs (`javascript:` and internal schemes shown as text);
  a wrapper-only document without `<body>` still yields its content.
- *Cost:* 6 tests (one parametrized over three source URLs).

### Out of scope (deferred to follow-up PRs)

| Area | Why deferred |
|---|---|
| `submit_content_internal` end-to-end | Heavy: needs Source + ContentItem + Job ORM + mocked `_publish` to RabbitMQ. Worth doing as its own focused PR. |
| Worker `process()` methods | Touch external APIs (yt-dlp, WhisperX, Ollama). Pure-logic extraction would help testability — that's a refactoring PR. |
| Routers other than `content` | Same shape as content; once the pattern is proven these are mechanical. |
| `scripts/model_cache.py` | `_normalize_prefix`, `_should_push` are pure and easy. Adding now would pad the PR — small follow-up. |
| Django admin | Decorator-based customizations; needs heavier fixture wiring. |
| `glitchtip_dsn.resolve_glitchtip_dsn` + `scripts/glitchtip_bootstrap.py` | Helper is a 4-line stdlib precedence shim; bootstrap exercises a live GlitchTip API and is best validated end-to-end (the auto-bootstrap PR's `./start.sh` cold-up is the fixture). Pure-logic surface is too thin to justify mock-heavy unit tests. |
| **CI/CD** | Captured separately as a TODO entry; this PR lands the local runner. |

---

## File structure

**New:**
- `pytest.ini`
- `requirements/test.txt`
- `web/junctura/settings_test.py`
- `tests/__init__.py`
- `tests/conftest.py`
- `tests/test_content_id.py`
- `tests/test_path_utils.py`
- `tests/test_constants_alignment.py`
- `tests/test_queue_handler_helpers.py`
- `tests/test_content_router_happy_path.py`

**Modified:**
- `CLAUDE.md` — working agreement #3: drop the "vacuous" disclaimer,
  name the runner (`pytest -q`), add the test command to "Day-to-day
  commands"
- `README.md` — new "Running the tests" subsection with venv setup
- `docs/TODO.md` — mark the unit-test entry as "first wave shipped";
  add a new entry for CI/CD
- `.gitignore` — verify `.pytest_cache/` is ignored

---

## Tasks

All tasks below shipped in PR #21 (`chore/test-suite`); the checklist
is kept as the execution record.

### Task 1: Plant runner + content_id tests

**Files:** `pytest.ini`, `requirements/test.txt`,
`web/junctura/settings_test.py`, `tests/__init__.py`,
`tests/conftest.py`, `tests/test_content_id.py`, `.gitignore`

- [x] Create `pytest.ini`:

```ini
[pytest]
DJANGO_SETTINGS_MODULE = junctura.settings_test
pythonpath = . web
testpaths = tests
python_files = test_*.py
```

- [x] Create `requirements/test.txt`:

```
-r web.txt
# httpx is a worker dep (queues/api_client.py) but not a web dep — add
# it explicitly so tests that touch queues.* can import.
httpx
pytest>=8,<9
pytest-django>=4,<5
```

- [x] Create `web/junctura/settings_test.py`:

```python
"""Test settings — sqlite in-memory, no external services."""
from junctura.settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Drop whitenoise: it warns about a missing staticfiles/ dir in dev
# checkouts where collectstatic hasn't run, and tests don't need static
# serving anyway.
MIDDLEWARE = [m for m in MIDDLEWARE if "WhiteNoise" not in m]  # noqa: F405
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
```

- [x] Create `tests/__init__.py` (empty file).
- [x] Create `tests/conftest.py`:

```python
"""
Test-suite scaffolding.

Workers read several env vars at module import time (notably
`queues.amqp_connection_manager` does `int(os.getenv("BROKER_PORT"))`,
which crashes when the var is unset). We seed safe placeholders here so
test modules can `import queues.queue_handler` without a live broker
config — the values are never actually used because no test connects to
RabbitMQ.

If a future test does need to talk to a real broker, override these
in that test (monkeypatch.setenv + importlib.reload).
"""
import os

os.environ.setdefault("BROKER", "test-broker")
os.environ.setdefault("BROKER_PORT", "5672")
os.environ.setdefault("BROKER_VHOST", "test")
os.environ.setdefault("BROKER_USER", "test")
os.environ.setdefault("BROKER_PW", "test")
os.environ.setdefault("EXCHANGE_NAME", "test_exchange")
```
- [x] Create `tests/test_content_id.py`:

```python
import hashlib

from content_id import compute_content_id


def test_returns_lowercase_hex():
    out = compute_content_id("https://example.com/a")
    assert len(out) == 32
    assert out == out.lower()
    int(out, 16)  # raises if not hex


def test_deterministic_for_same_input():
    url = "https://www.youtube.com/watch?v=abc123"
    assert compute_content_id(url) == compute_content_id(url)


def test_different_for_different_input():
    assert compute_content_id("https://a/") != compute_content_id("https://b/")


def test_matches_md5_utf8():
    url = "https://example.com/x"
    assert compute_content_id(url) == hashlib.md5(url.encode("utf-8")).hexdigest()


def test_handles_non_ascii_url():
    out = compute_content_id("https://example.com/привет")
    assert len(out) == 32
```

- [x] Verify `.pytest_cache/` is in `.gitignore` (already present at
  the time of writing). Add `venv-test/` to `.gitignore` next to the
  other named venvs so the test virtualenv never gets staged.
- [x] Set up a venv and run the suite:

```bash
python3 -m venv venv-test
venv-test/bin/pip install -U pip
venv-test/bin/pip install -r requirements/test.txt
venv-test/bin/pytest -q
```

Expected: `5 passed`.

- [x] Commit (`test: plant pytest runner + content_id tests`).

---

### Task 2: path_utils tests

**File:** `tests/test_path_utils.py`

- [x] Create the test file:

```python
from unittest.mock import patch

import path_utils
from content_id import compute_content_id


def test_media_id_matches_compute_content_id():
    """media_id is a duplicate of compute_content_id; pin behaviour
    so the duplicate is safe to clean up later."""
    url = "https://example.com/foo"
    assert path_utils.media_id(url) == compute_content_id(url)


def test_summarized_result_path_with_no_metadata():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path("xyz") == \
            "/tmp/cm/summaries/xyz.html"


def test_summarized_result_path_sanitises_colons_and_slashes_in_model_name():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path("xyz", model_name="qwen2.5:9b") == \
            "/tmp/cm/summaries/xyz_qwen2.5_9b.html"
        assert path_utils.summarized_result_path("xyz", model_name="ollama/llama3") == \
            "/tmp/cm/summaries/xyz_ollama_llama3.html"


def test_summarized_result_path_includes_context_and_summarizer_name():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path(
            "abc", model_name="m", context_size=4096, summarizer_name="map_reduce",
        ) == "/tmp/cm/summaries/abc_m_ctx4096_map_reduce.html"


def test_audio_file_path_appends_mkv():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "AUDIO_SUBCATALOGUE", "audio"):
        assert path_utils.audio_file_path("123") == "/tmp/cm/audio/123.mkv"


def test_diarized_result_path_appends_json():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "TEXT_SUBCATALOGUE", "diarized"):
        assert path_utils.diarized_result_path("123") == \
            "/tmp/cm/diarized/123.json"
```

- [x] Run: `venv-test/bin/pytest -q tests/test_path_utils.py`. Expected: `6 passed`.
- [x] Commit (`test: cover path_utils suffix composition + media_id`).

---

### Task 3: constants ↔ JobStage alignment

**File:** `tests/test_constants_alignment.py`

- [x] Create the test file:

```python
"""
The comment in constants.py says STAGE_* must match JobStage values
in web/core/models.py. Workers don't import Django, so the alignment
is hand-maintained — this test is the safety net.
"""
import constants
from core.models import JobStage


def test_stage_constants_match_jobstage_values():
    assert constants.STAGE_EXTRACT == JobStage.EXTRACT.value
    assert constants.STAGE_TRANSCRIBE == JobStage.TRANSCRIBE.value
    assert constants.STAGE_SUMMARIZE == JobStage.SUMMARIZE.value
```

- [x] Run: `venv-test/bin/pytest -q tests/test_constants_alignment.py`.
  Expected: `1 passed`.
- [x] Commit (`test: pin constants ↔ JobStage value alignment`).

---

### Task 4: queue_handler helpers

**File:** `tests/test_queue_handler_helpers.py`

- [x] Create the test file:

```python
import pytest

from content_id import compute_content_id
from queues.queue_handler import _resolve_content_id


def test_uses_explicit_content_id_when_present():
    cid = _resolve_content_id({"content_id": "abc", "source_url": "https://x"})
    assert cid == "abc"


def test_falls_back_to_source_url_md5():
    url = "https://example.com/y"
    assert _resolve_content_id({"source_url": url}) == compute_content_id(url)


def test_legacy_message_media_url_fallback():
    url = "https://legacy.example/z"
    assert _resolve_content_id({"message_media_url": url}) == compute_content_id(url)


def test_raises_when_neither_url_nor_content_id_present():
    with pytest.raises(ValueError, match="neither content_id nor source_url"):
        _resolve_content_id({})
```

- [x] Run: `venv-test/bin/pytest -q tests/test_queue_handler_helpers.py`.
  Expected: `4 passed`.
- [x] Commit (`test: pin _resolve_content_id branches`).

---

### Task 5: Django happy-path

**File:** `tests/test_content_router_happy_path.py`

- [x] Create the test file:

```python
import pytest
from django.test import Client


@pytest.fixture
def api_client():
    return Client()


@pytest.mark.django_db
def test_get_unknown_content_returns_404(api_client):
    resp = api_client.get("/api/content/notarealid")
    assert resp.status_code == 404


@pytest.mark.django_db
def test_get_existing_content_returns_detail(api_client):
    from core.models import ContentItem, ContentType, ProcessingStatus

    item = ContentItem.objects.create(
        content_id="abc123",
        content_type=ContentType.VIDEO,
        source_url="https://example.com/v",
        title="Test video",
        processing_status=ProcessingStatus.COMPLETED,
    )
    resp = api_client.get(f"/api/content/{item.content_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["content_id"] == "abc123"
    assert body["title"] == "Test video"
    assert body["processing_status"] == ProcessingStatus.COMPLETED.value
```

- [x] Run: `venv-test/bin/pytest -q tests/test_content_router_happy_path.py`.
  Expected: `2 passed`.
- [x] Commit (`test: Django happy-path for content detail endpoint`).

---

### Task 6: Docs

- [x] **CLAUDE.md** working agreement #3: replace the "Test coverage status"
  paragraph with:

  > **Test coverage status:** unit tests run via `pytest -q` (configured
  > in `pytest.ini`; deps in `requirements/test.txt`). The first wave
  > covers `content_id`, `path_utils`, `constants`/`JobStage` alignment,
  > `_resolve_content_id`, and one Django happy-path view — see
  > `docs/test-suite-plan.md`. Expansion is incremental.

- [x] **CLAUDE.md** Day-to-day commands: add a row:

  ```bash
  venv-test/bin/pytest -q          # run the unit-test suite
  ```

- [x] **README.md**: add a "Running the tests" subsection (under setup),
  3–5 lines covering venv creation, `pip install -r requirements/test.txt`,
  `pytest -q`.
- [x] **docs/TODO.md**: rewrite the "Stand up a unit-test suite" entry as
  "First wave shipped — see `docs/test-suite-plan.md`. Expansion follows
  the deferred-list in that plan." Add a new "CI/CD" entry referencing
  this plan's "Out of scope" CI/CD line.
- [x] Commit (`docs: name the test runner + reference the coverage plan`).

---

### Task 7: Final green run + PR

- [x] `venv-test/bin/pytest -q` from repo root → expect `~17 passed` total
  with no failures or errors.
- [x] Push branch.
- [x] Open PR. Title: `chore(tests): plant pytest unit-test suite`.
  Body: link this plan, summarise what landed, list deferred items.
