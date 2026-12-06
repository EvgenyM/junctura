# Parked architectural decisions

Refactors and model swaps that were considered, scoped, and explicitly
parked. Each entry records the decision, the reason, and the conditions
under which it would be worth revisiting — so a future contributor doesn't
re-litigate from zero.

---

## Voxtral as a WhisperX replacement

**Parked 2026-04-27.**

Mistral's Voxtral (audio-aware LLM, Apache 2.0, served by vLLM, native
long-context audio ~30–40 min in one shot) could collapse the
WhisperX-distil + Qwen-summarizer two-stage pipeline into one model and
one VRAM footprint.

**Why parked:**

- **No native diarization.** Voxtral does not produce speaker labels;
  pyannote would need to be bolted on. `docs/summarization-experiments.md` shows speaker
  attribution is load-bearing for summary quality (the "name all
  participants" prompt rule was a top-three quality fix). Losing native
  diarization plus adding a separate diarizer container erases most of
  the architectural win.
- **16 GB GPU squeeze.** Only Voxtral Mini (~3B) fits on the current
  mobile A5000; Voxtral Small (24B) does not. Mini's text-quality is
  below Qwen 9B AWQ for dense summarization, so the swap would trade
  good summaries for an architectural simplification — bad trade.
- **Voxtral Small (24B) is the version actually worth running** — needs
  a 24 GB+ card.

**Revisit when:** the GPU upgrade lands so Voxtral Small fits, OR
audio-LLMs catch up on quality at the Mini tier, OR speakerless
transcripts become acceptable. Until then: keep WhisperX-distil-large-v3 +
pyannote + Qwen 9B AWQ.

---

## Fine-tuning / distillation of Qwen for junctura summarization

**Parked 2026-04-27.**

Considered: QLoRA fine-tune of Qwen 9B on the user's transcripts→summaries
(potentially with Claude Opus generating ground-truth references) to
capture the user's preferred output style.

**Why parked:**

- **Already done externally.**
  `Jackrong/Qwen3.5-9B-Claude-4.6-Opus-Reasoning-Distilled-v2-GGUF` is
  exactly this experiment, done with way more data than we have (~13
  transcripts on hand). On the Ollama path it's one config flip away.
- **Data volume too thin.** ~13 transcripts is far below the 200–1000
  examples needed for meaningful style transfer. Synthetic ground-truth
  from Claude is the only path to scale, and that's already what
  Jackrong did.
- **Prompts are still the dominant quality lever.** `docs/summarization-experiments.md`
  shows the biggest historical jumps came from prompt improvements
  (speaker attribution rule, verbatim preservation, HTML
  standardization) — not model swaps. Fine-tuning is premature until
  prompts hit a ceiling.
- **Phase 2/3 will shift the domain.** Text feeds (RSS, newsletters)
  and comms (email, Slack) are coming; a model fine-tuned on
  podcast→Topics+Conclusions HTML won't generalize.

**Revisit when:** 50+ real pipeline runs have accumulated AND a specific
recurrent failure mode is identified that prompts + bigger models can't
fix (e.g. systematic mangling of niche jargon). Until then: prefer prompt
engineering, then prefer Jackrong's distilled GGUF, then maybe consider a
real fine-tune.

---

## In-memory cookie decryption in start.sh

**Parked 2026-05-03.**

Currently `start.sh` decrypts `env/cookies.sops` → writes plaintext to
`$XDG_RUNTIME_DIR/junctura-cookies` (tmpfs, but still a host-side file) →
bind-mounts that path into `junctura-extractor`. Goal: eliminate the
on-disk write entirely.

**Candidate approaches:**

- **Env var passthrough**: base64-encode the decrypted cookie blob,
  export as `YTDLP_COOKIES_CONTENT`; extractor writes it to its own
  `/dev/shm` (container tmpfs) at startup and passes to yt-dlp via
  `--cookies`. No host file needed.
- **Named pipe / FIFO**: create a FIFO in `$XDG_RUNTIME_DIR`, write
  decrypted bytes to it in a background subshell; Docker reads the
  FIFO. Complex timing; probably not worth it.
- **Docker `--mount type=tmpfs`**: mount an in-container tmpfs, populate
  via `docker exec` after container start. Two-step; messier than the
  env var approach.

**Why parked:** `$XDG_RUNTIME_DIR` is already tmpfs (kernel-managed,
never swapped, cleared on logout) — the current approach is not
persisting cookies to a spinning disk. Risk is low. The env var approach
is clean but requires extractor code change to reconstruct the file from
the env var before passing to yt-dlp.

**Current file references:**

- `start.sh` lines ~51–68: decrypt + bind-mount logic
- `compose-dev.yml`: extractor volume mount for `$COOKIES_HOST_PATH`
- `scripts/encrypt_cookies.sh`: re-encryption helper

**Revisit when:** touching the extractor container for another reason.
The env-var approach is the recommended path: `start.sh` exports a
base64 cookie blob; extractor entrypoint or worker code writes it to
`/dev/shm/junctura-cookies` and passes
`--cookies /dev/shm/junctura-cookies` to yt-dlp.

---

## Code-graph / LSP-MCP integration for Claude Code (Serena PoC)

**Parked 2026-05-09.**

Considered: standing up an open-source code-graph or LSP-backed MCP
server (e.g. [Serena](https://github.com/oraios/serena), or a thinner
`mcp-language-server` bridge) so Claude Code can query symbols /
definitions / references on junctura directly, instead of grep+read.
Sourcegraph's commercial pitch ("huge boost in LLM intelligence") is
the same idea, productized.

**Why parked:**

- **Marginal gain on this codebase.** junctura is small and mostly
  Python — the "where is X used" bottleneck barely exists; grep + Read
  cover it in seconds. The bottleneck Claude actually hits is *intent*
  (why was this written this way), which code graphs don't capture.
- **Sourcegraph-class tooling shines on big polyglot repos**, not
  ~10k-LOC single-language ones. The commercial framing is real but
  situational, not universal.
- **Cost-per-query is what matters.** A graph only pays off if Claude
  can query it interactively in-session. That requires MCP plumbing on
  top of the indexer, not just an index file.

**If we revisit:** start with Serena as a one-evening experiment, not
a deep integration. Heuristic for keeping it: after a week of real
work, can we point to 2–3 sessions where the symbol queries clearly
saved meaningful time? If not, rip it out — don't let unused
infrastructure ossify.

**Ranked options when revisiting (effort:value):**

1. **Serena** — OSS MCP server wrapping an LSP. Light install,
   exposes `find_symbol` / `references` / `definition` as tools.
2. **mcp-language-server** — thinner LSP→MCP bridge.
3. **scip-python + custom query layer** — Sourcegraph's OSS indexer
   format; no canned MCP, more plumbing.
4. **Sourcegraph OSS self-hosted** — heavyweight (Postgres + Redis +
   several containers); overkill for a single-laptop dev setup.
5. **CodeQL** — powerful but a different workflow (Datalog-style
   queries); not for daily use.

**Revisit when:** the codebase grows past ~30k LOC OR a refactor
spans many call sites and grep starts producing too much noise OR a
second language (TypeScript front-end, Rust worker, etc.) lands and
cross-language navigation becomes a real pain.
