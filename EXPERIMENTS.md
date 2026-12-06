# Junctura Summarization Experiments

Experiments run on an 8h37m Neuralink podcast:
**Video:** `https://www.youtube.com/watch?v=Kbk9BiPhm7o`
**GPU:** NVIDIA GeForce RTX 4090 (24 GB VRAM)
**Pipeline:** WhisperX transcription → map-reduce summarization via Ollama

---

## Pipeline Configuration Changes (this session)

Before benchmarking, the following improvements were made:

| Parameter | Before | After |
|---|---|---|
| `MODEL_CONTEXT_INPUT_ALLOCATION_RATIO` | 0.5 | **0.7** |
| `OLLAMA_MODEL_MAX_CONTEXT_SIZE` (default) | 0 | **32768** |
| `num_predict` control | none | **map_response_max_tokens()** |
| Request timeout | none | **600s** |
| Transcription caching | none | **cache by media hash** |
| Output filename | `{hash}.html` | **`{hash}_{model}_ctx{size}.html`** |

### `map_response_max_tokens()` logic
Caps map output so all responses fit in the combine context window:
```
map_num_predict = max(64, min(model_output_budget, (ctx - combine_prompt_tokens) // n_chunks))
```

---

## Experiment Results

### Exp 1 — qwen3.5:0.8b, ctx=32768

| Metric | Value |
|---|---|
| Chunks | 6 |
| map `num_predict` | 5,430 |
| Map total time | ~104s |
| Combine time | ~5s |
| Combined map text | ~20,922 tokens |
| Peak VRAM | ~13,799 MiB (mostly WhisperX) |
| GPU util | 92% |
| GPU offload | 100% GPU |

**Quality:** Weak. Generic summary, missed speaker names, surface-level topics. Usable only as a fast sanity check.

---

### Exp 2 — qwen3.5:9b, ctx=32768

| Metric | Value |
|---|---|
| Chunks | 6 |
| map `num_predict` | 5,430 |
| Map total time | ~180s |
| Combine time | ~30s |
| Combined map text | ~9,083 tokens |
| Peak VRAM | ~10,192 MiB |
| GPU util | 93–98% |
| GPU offload | 100% GPU |

**Quality:** Decent. Broader topic coverage than 0.8b (caught Optimus robot, neuroscience history, Link app), but lacked precision. Did not name speakers reliably. Not a meaningful quality jump over 0.8b for the time cost (1.7x slower).

---

### Exp 3 — qwen3.5:27b, ctx=32768

| Metric | Value |
|---|---|
| Chunks | 6 |
| map `num_predict` | 5,430 |
| Map total time | ~18 min |
| Combine time | ~50s |
| Combined map text | ~8,683 tokens |
| Peak VRAM | ~22,500 MiB |
| GPU util | 43–99% (variable) |
| GPU offload | **83% GPU / 17% CPU** |
| `ollama ps` total | 25 GB |

**Quality:** Good. Named all speakers (Elon Musk, Noland Arbaugh, Matthew McDougall, Bliss Chapman). Technically precise: "8.5 bits per second", "spike detection vs band power", "ionic currents". Solid conclusions. HTML clean but unstyled.

**Problem:** 17% CPU offload due to 27b Q4_K_M (17 GB) + KV cache at 32k exceeding 24 GB VRAM. Variable GPU util reflects CPU↔GPU data transfers causing stalls. ~6x slower than 9b with only moderate quality gain.

---

### Exp 4 — qwen3.5:27b, ctx=20480

| Metric | Value |
|---|---|
| `ollama ps` total | 23 GB |
| GPU offload | **88% GPU / 12% CPU** |

**Result:** Still partially CPU-offloaded. KV cache reduction insufficient — model weights alone are close to the 24 GB limit. Aborted, no quality assessment.

---

### Exp 5 — qwen3.5:27b, ctx=16384 ✅ Best quality

| Metric | Value |
|---|---|
| Chunks | **11** |
| map `num_predict` | **1,472** |
| Map total time | **~360s (~6 min)** |
| Combine time | **~30s** |
| Combined map text | ~8,264 tokens |
| Peak VRAM | ~23,873 MiB |
| GPU util | **94–96% (steady)** |
| GPU offload | **100% GPU** |
| `ollama ps` total | 23 GB |

**Quality: Best of all runs.**
- Named all participants correctly
- Comprehensive topic coverage: N1 implant specs, R1 surgical robot, BCI calibration, AI alignment, engineering philosophy (first-principles), Memphis compute cluster, Optimus robot, digital immortality, societal/political views
- Precise quantitative details: "8.5+ bits per second", "1,000 to 16,000+ channels"
- 8 topics, 6 distinct conclusions — none redundant
- 3x faster than ctx=32768 run despite 11 vs 6 chunks, due to full GPU utilization

**Verdict:** ctx=16384 is the sweet spot for qwen3.5:27b on RTX 4090. Smaller chunks with tight `num_predict` (1,472) compress efficiently; the combine phase receives clean, dense material.

---

### Exp 6 — qwen3.5:27b, ctx=18000 ✅ Best quality

| Metric | Value |
|---|---|
| Chunks | **10** |
| map `num_predict` | **1,781** |
| Map total time | **~480s (~8 min)** |
| Combine time | ~40s |
| Combined map text | **~9,953 tokens** |
| Peak VRAM | ~23,725 MiB |
| GPU util | **95–100%** |
| GPU offload | **100% GPU** |
| `ollama ps` total | 23 GB |

**Quality: Best of all runs.**
- Named all speakers upfront in the short summary
- Caught new details missed by ctx=16384: "imagined movement" vs "attempted movement" distinction, infrared/UV vision, Alzheimer's/depression treatment, "truth as safety mechanism" as a distinct topic
- Richer combined map text (9,953 vs 8,264 tokens) — more material for the combine phase
- 6 sharper conclusions, none redundant — "Truth is the Primary Safety Mechanism" notably precise
- Still 100% GPU — the sweet spot between 16384 (fits) and 20480 (doesn't)

**Verdict:** ctx=18000 is the optimal context size for qwen3.5:27b on RTX 4090. Better quality than ctx=16384, 100% GPU unlike ctx=20480+, and 2.3x faster than ctx=32768.

---

### Exp 7 — qwen3.5:9b, ctx=16384 ✅ Best speed/quality ratio

| Metric | Value |
|---|---|
| Chunks | 11 |
| map `num_predict` | 1,472 |
| Map total time | **~150s (~2.5 min)** |
| Combine time | ~20s |
| Combined map text | ~8,012 tokens |
| Peak VRAM | ~9,330 MiB |
| GPU util | 91–96% |
| GPU offload | 100% GPU |

**Quality:** Surprisingly strong — nearly on par with 27b at same context. Named all speakers correctly (Elon Musk, DJ Sa, Matthew McDougall, Nolan Arbaugh). Caught specific technical details: "64 threads, 1,024 electrodes", "R1 robot", "B1 software", WebGrid, open-loop vs closed-loop. Good HTML styling (colored sidebars, conclusion boxes). 6 topics, 6 distinct conclusions.

**Where 27b still wins:** More precise quantitative details ("8.5+ bits per second", "Memphis compute cluster"), sharper analytical conclusions. But the gap vs 9b is much smaller at ctx=16384 than at ctx=32768.

**Verdict:** At ctx=16384 the 9b model punches well above its weight. 2.4x faster than 27b at the same context with only a modest quality drop. Strong choice when speed matters.

---

## Summarizer Comparison: Simple vs LangChain

Three configurations tested with both `USE_SIMPLE_SUMMARIZER=True` (SimpleSummarizer) and `False` (LangChainSummarizer). Same model, context, and prompts in both cases.

### qwen3.5:27b, ctx=18000

| | Simple | LangChain |
|---|---|---|
| Output size | ~4.7K chars | ~4.4K chars |
| Topics | 6 | 7 |
| Conclusions | 6 | 6 |
| Map time | ~480s | ~437s |
| Combine time | ~40s | ~32s |

Both produce excellent output. Minor differences:
- **Simple:** richer short summary (names all 4 participants upfront), explicitly names R1 robot and flexible polymer threads in topics; catches "imagined movement" vs "attempted movement" distinction and infrared/UV vision restoration
- **LangChain:** adds "Signal Processing & Decoding" as a dedicated topic; separate conclusion on "Restoration of Dignity"
- **Verdict:** tie — quality essentially equal at this tier

---

### qwen3.5:9b, ctx=16384

| | Simple | LangChain |
|---|---|---|
| Output size | ~4.6K chars | ~4.4K chars |
| Topics | 6 | 6 |
| Conclusions | 6 | 7 |
| Map time | ~150s | ~150s |
| Combine time | ~20s | ~20s |

Both strong. Differences:
- **Simple:** catches "B1 software", "64 threads, 1,024 electrodes", WebGrid benchmarking; emphasizes UX as a distinct conclusion; better HTML styling (colored sidebars, conclusion boxes)
- **LangChain:** adds "Regulatory & Safety Standards" and "Performance Potential (BPS world records)" conclusions; "Human Nature" conclusion noting primate drive parallels
- **Verdict:** tie — minor complementary content differences, neither clearly better

---

### qwen3.5:0.8b, ctx=32768

| | Simple | LangChain |
|---|---|---|
| Output size | ~3.5K chars | ~3.2K chars |
| Topics | 5 | 4 |
| Conclusions | 4 | 3 |
| Map time | ~104s | ~100s |
| Combine time | ~5s | ~5s |

Simple wins clearly:
- **Simple:** correct "N1 chip, 1,024 electrodes", 5 topics with dedicated Hardware and Medical/Non-Medical sections, 4 distinct conclusions
- **LangChain:** incorrect "400+ electrodes", fewer topics and conclusions, less specific on specs, misses B1/R1 distinctions
- **Verdict:** Simple is preferred at 0.8b — map-reduce information compression causes factual degradation when per-chunk model capacity is tight

---

### Summarizer Comparison Summary

| Model | ctx | Winner | Notes |
|---|---|---|---|
| qwen3.5:27b | 18000 | Tie | Near-identical quality; minor content differences |
| qwen3.5:9b | 16384 | Tie | Near-identical quality; minor content differences |
| qwen3.5:0.8b | 32768 | **Simple** | LangChain introduces factual errors at low capacity |

**Conclusion:** At 9b and 27b, both summarizers produce equivalent quality with no meaningful timing difference. For 0.8b models, SimpleSummarizer is preferred — the map-reduce approach loses more information per chunk when per-chunk capacity is limited. LangChain does not provide quality benefits at any tested tier on this hardware.

---

## Refine Chain Comparison

Three configurations tested with `SUMMARIZER_TYPE=refine` (LangChainRefineSummarizer). Refine processes chunks sequentially, carrying a running HTML summary forward into each subsequent chunk.

### qwen3.5:27b, ctx=18000

| Metric | Value |
|---|---|
| Output size | **18,690 chars** |
| Topics | 9 (nested sub-bullets) |
| Conclusions | 9 |
| Total time | ~960s (~16 min) |
| Chunks | 10 × ~96s average |

**vs map-reduce (simple/langchain ~4.5K chars):** 4× larger. Covers the full podcast arc coherently:
- Captures Musk's AI safety / Trump endorsement / DOGE section that map-reduce often compresses away
- Noland's personal narrative is intact end-to-end (accident → surgery prank → aha moment → thread retraction recovery → record attempts → wanting to hug his mother)
- Nested sub-bullet structure — each topic broken into 4–5 specific named points
- Specific facts preserved: "HAL 9000 paradox", South Korea 0.8 fertility rate, DOGE $2–3T cut target, "spike band power" firmware fix, WebGrid 8.5 BPS

**Tradeoff:** 2× slower than map-reduce (16 min vs ~8.5 min). No parallelism.

---

### qwen3.5:9b, ctx=16384

| Metric | Value |
|---|---|
| Output size | **18,516 chars** |
| Topics | 25 (flat list, very granular) |
| Conclusions | 12 |
| Total time | ~310s (~5 min) |
| Chunks | 11 × ~28s average |

**vs map-reduce (~4.5K chars):** 4× larger. Strong coverage of the BCI/surgery/Nolan side:
- Catches granular UX details: "Quick Scroll", "Magnetic Targets", open-loop vs closed-loop calibration, dwell cursor 0.3s pause
- Tracks Nolan's arc: accident → faith → surgery → thread retraction → comeback
- Catches Aldous Huxley *Doors of Perception* reading at the end of the podcast — missed by map-reduce entirely
- Missing: early Musk AI safety / politics section largely absent from topics (map-reduce caught it better)

**Tradeoff:** 2× slower than map-reduce (~5 min vs ~2.5 min). Comparable total time to 27b map-reduce.

---

### qwen3.5:0.8b, ctx=32768

| Metric | Value |
|---|---|
| Output size | **5,990 chars** |
| Topics | 4 |
| Conclusions | 4 |
| Total time | ~45s |
| Chunks | 6 × ~7.5s average |

**vs map-reduce (simple ~3.5K, langchain ~3.2K):** larger output but quality gain is modest:
- Contains a disclaimer artifact: *"The transcript provided is the first portion"* — leaked from the question_prompt into the output
- Factual error: describes "ultrasound for power and data transmission" (hallucination not present in map-reduce outputs)
- Topics are vague and partially wrong; misses R1 robot, BPS metrics, thread retraction
- **Verdict:** No improvement over simple map-reduce at 0.8b; hallucinations increase

---

### qwen3.5:27b, ctx=18000, refine (new prompts)

| Metric | Value |
|---|---|
| Output size | **15,064 chars** |
| Total time | ~17 min |
| Chunks | 10 × ~96s average |

**vs old refine (18.7K chars):** smaller but cleaner.
- Every bullet attributed to the correct speaker (SPEAKER_XX) throughout
- Specific numbers verbatim: "271 pages of notes in March", "4–5 updates/day", "17 BPS eating peanut butter at midnight", "20–40 BPS theoretical limit", "15 min underwater"
- No CSS class artifacts, no `<span class="new-info">` pollution
- Huxley quote correctly attributed at close

**Still missing:** early Musk section (AI safety, Trump, DOGE, demographics) absent — same root cause as before. The question_prompt's initial summary of chunk 1 framed the document around BCI/Nolan content, and the retention rule couldn't retroactively add what was never captured.

**Verdict:** new prompts improve refine quality meaningfully (attribution, precision, no artifacts) but do not solve early content loss. Simple with new prompts has better full-podcast coverage at half the time.

---

### Refine vs Map-Reduce Summary

| Model | ctx | Map-reduce size | Refine size | Refine time | Winner |
|---|---|---|---|---|---|
| qwen3.5:27b | 18000 | ~4.5K chars | **18.7K chars** | ~16 min | **Refine** |
| qwen3.5:9b | 16384 | ~4.5K chars | **18.5K chars** | ~5 min | **Refine** |
| qwen3.5:0.8b | 32768 | ~3.5K chars | ~6K chars | ~45s | **Simple map-reduce** |

**Conclusion:** Refine is the clear winner at 9b and 27b — 4× more content, coherent cross-episode arcs, and granular detail that map-reduce compresses away in the combine step. At 0.8b, refine introduces hallucinations and prompt artifacts; simple map-reduce remains the best option for small models.

**Recommended strategy:**
- **Best quality, time not critical:** qwen3.5:27b ctx=18000, refine (~16 min, ~19K chars)
- **Best quality/speed:** qwen3.5:9b ctx=16384, refine (~5 min, ~19K chars) — near-27b depth at 3× the speed
- **Fast sanity check:** qwen3.5:0.8b ctx=32768, simple map-reduce (~2 min, ~3.5K chars)

---

## Prompt Improvements

All sessions above used the original generic prompts. The following improvements were applied and tested (qwen3.5:9b ctx=16384, simple):

**map_prompt:** added speaker attribution rule (preserve speaker ID on every line) and verbatim preservation of numbers, technical terms, and product names.

**combine_prompt:** require Short Summary to name all participants; forbid omitting speakers/topics/facts from input; fixed typo "Preciously" → "Previously".

**refine question_prompt:** removed "first portion / will be refined" framing that caused 0.8b disclaimer artifact; added instruction to capture everything in this section carefully; restricted to standard HTML tags (prevented unsolicited CSS class generation).

**refine refine_prompt:** added hard retention rule (do not shorten/merge/remove existing bullets — only add or expand); added no-op rule for chunks with no new info; restricted to standard HTML tags.

**Prompts externalized** to `prompts/conversation.yaml`, selected via `SUMMARIZER_PROMPT_PROFILE` env var. Adding a new content type (emails, Slack, documents) requires only a new YAML file.

### Result: qwen3.5:9b, ctx=16384, simple (new prompts)

| Metric | Value |
|---|---|
| Output size | ~4.7K chars |
| Time | ~2.5 min |
| Participants named | ✅ All 6 (Elon Musk, DJ Sa, Matthew McDougall, Blaise Chapman, Noland Arbaugh, Bliss Chapman) |
| Technical specs | ✅ Verbatim (64 threads × 16 electrodes = 1,024, 16µm→84µm taper, 100µm detection limit, 17 BPS) |
| Early Musk content | ✅ Present (HAL 9000, AGI definition, Durant, population decline) |
| Unsolicited sections | Model added "Key Quotes" and "Action Items" sections |

**vs old simple (same config):** same speed and size, but now names all participants, preserves all technical specs verbatim, and retains early content that was previously compressed away.

**Key insight:** The map prompt improvements — speaker attribution and verbatim fact preservation — drive most of the quality gain without any architectural change. The combine prompt's "name all participants" rule ensures the output is coherent even when map summaries use speaker IDs (SPEAKER_XX).

---

## Map-Refine Experiment

`SUMMARIZER_TYPE=map_refine` (LangChainMapRefineSummarizer): parallel map over raw chunks followed by sequential refine over the compressed map summaries.

**Motivation:** plain refine fed ~8K raw transcript chunks into each step, causing the growing summary to crowd out early content. Map-refine feeds ~500-token compressed summaries instead, reducing context pressure.

### qwen3.5:9b, ctx=16384, map_refine

| Metric | Value |
|---|---|
| Output size | 21,229 chars |
| Total time | ~8 min (map ~150s + refine ~330s) |
| Refine context per step | ~1.7K → ~3.9K tokens (vs ~8K–12K in plain refine) |

**Result:** early content retained (Musk, Trump, DOGE, HAL 9000 all present). However, the "retain all content" rule in the refine prompt caused the model to accumulate map summaries verbatim rather than synthesizing them — output is a detailed attributed log rather than a structured Topics+Conclusions summary. Last chunk was truncated at `num_predict` limit.

**Verdict:** map-refine solves early content retention but the retention rule conflicts with synthesis. The plain map + combine (simple/langchain) with improved prompts achieves the same content coverage more cleanly at 3× the speed.

---

## Summary Comparison

> **Note:** rows marked (old prompts) used the original generic prompts. Rows marked (new prompts) used the improved prompts with speaker attribution and verbatim fact rules.

| Model | ctx | Summarizer | Prompts | Time | Output | Quality |
|---|---|---|---|---|---|---|
| qwen3.5:0.8b | 32768 | simple | old | ~2 min | ~3.5K | ★★☆☆☆ |
| qwen3.5:9b | 32768 | simple | old | ~3.5 min | ~4.6K | ★★★☆☆ |
| qwen3.5:27b | 32768 | simple | old | ~18 min | ~4.7K | ★★★★☆ |
| qwen3.5:27b | 16384 | simple | old | ~6 min | ~4.7K | ★★★★★ |
| qwen3.5:27b | 18000 | simple | old | ~8.5 min | ~4.7K | ★★★★★ |
| qwen3.5:9b | 16384 | simple | old | ~2.5 min | ~4.6K | ★★★★☆ |
| qwen3.5:9b | 16384 | refine | old | ~5 min | ~18.5K | ★★★★★ |
| qwen3.5:27b | 18000 | refine | old | ~16 min | ~18.7K | ★★★★★+ |
| qwen3.5:9b | 16384 | **simple** | **new** | **~2.5 min** | **~4.7K** | **★★★★★** |
| qwen3.5:27b | 18000 | **simple** | **new** | **~8.5 min** | **~5.3K** | **★★★★★+** |
| qwen3.5:27b | 18000 | **refine** | **new** | **~17 min** | **~15K** | **★★★★★** |

## Recommendations

**Best quality:** qwen3.5:27b ctx=18000, simple (new prompts)
- All participants named with speaker ID mapping, extreme technical precision (sub-component specs, algorithm names, historical figures), full podcast coverage including early Musk section — ~8.5 min

**Best detail/granularity:** qwen3.5:27b ctx=18000, refine (new prompts)
- Full speaker attribution per bullet, granular UX details (Quick Scroll mechanics, Magnetic Targets, WebGrid rituals), Nolan's personal arc intact — ~17 min
- Trade-off: misses early Musk content; 2× slower than simple

**Best speed/quality:** qwen3.5:9b ctx=16384, simple (new prompts)
- Nearly equivalent to 27b simple, all specs verbatim, full content coverage — ~2.5 min (3.4× faster than 27b)

**Fast sanity check:** qwen3.5:0.8b ctx=32768, simple
- ~2 min, usable overview

See `gpu_profiles.yaml` for machine-readable parameter sets.

---

## WhisperX Transcriber GPU Memory Benchmark

Peak GPU memory (MiB) per pipeline stage at different `batch_size` values.
Fresh container per bs run; `TRANSCRIBER_STRICT_RESOURCE_MANAGEMENT=True` throughout.

**Setup:**
- Model: `distil-large-v3`, whisperx==3.7.9, pyannote 3.4.0, torch 2.8, `compute_type=int8_float16`
- GPU: RTX 4090 (24,073 MiB total)
- Long video: https://www.youtube.com/watch?v=Kbk9BiPhm7o (~8h37m, Neuralink)
- Short video: https://www.youtube.com/shorts/sXPONXB8WCo (~60s, Lex+Andrew YT Short)

---

### Run 1 — no vLLM (baseline ~510 MiB)

Profiler: `torch.cuda.mem_get_info()` at 500ms — total GPU across all processes.

#### Short video (~60s)

| Stage           | bs=4  | bs=8  | bs=12 | bs=16 | bs=32 | bs=48 |
|-----------------|-------|-------|-------|-------|-------|-------|
| transcribe_load | 1,656 | 1,564 | 1,656 | 1,564 | 1,564 | 1,656 |
| transcribe      | 3,056 | 3,888 | 3,888 | 3,888 | 3,888 | 2,800 |
| align           | 2,066 | 2,066 | 2,066 | 2,066 | 2,066 | 2,066 |
| diarize         | 2,702 | 2,702 | 2,702 | 2,702 | 2,702 | 2,702 |

For a 60s video, batch_size has no consistent effect — audio fits in too few batches regardless. Variation is CTranslate2 allocator noise.

#### Long video (~8h37m)

| Stage           | bs=4  | bs=8  | bs=12 | bs=16 | bs=32  | bs=48  |
|-----------------|-------|-------|-------|-------|--------|--------|
| transcribe_load | 1,656 | 1,656 | 1,656 | 1,656 |  1,656 |  1,656 |
| transcribe      | 3,056 | 3,952 | 4,912 | 5,840 |  9,520 | 13,200 |
| align           | 2,000 | 2,000 | 2,000 | 2,000 |  2,000 |  2,000 |
| diarize         | 2,702 | 2,702 | 2,702 | 2,702 |  2,702 |  2,702 |

---

### Run 2 — 2026-04-05, pynvml profiler

Profiler upgraded to pynvml: reports `proc_mib` (transcriber process only) and `total_mib` (full GPU). Since no other large processes ran in the no-vLLM condition, `proc_mib ≈ total_mib` for those rows.

#### Long video — no vLLM (baseline ~450 MiB)

bs=32 and bs=48 only (bs=4–16 consistent with Run 1).

| Stage           | bs=32  | bs=48  |
|-----------------|--------|--------|
| transcribe_load |  1,438 |  1,438 |
| transcribe      |  9,302 | 12,982 |
| align           |  1,782 |  1,782 |
| diarize         |  2,884 |  2,884 |

Both complete successfully without vLLM.

#### Long video — vLLM running (TurboQuant, baseline ~16,398 MiB)

`total_mib` = full GPU (vLLM + transcriber). `proc_mib` = transcriber only.

| Stage           | bs=4 total | bs=4 proc | bs=8 total | bs=8 proc | bs=16 total | bs=16 proc | bs=32 | bs=48 |
|-----------------|-----------|-----------|-----------|-----------|------------|------------|-------|-------|
| transcribe_load |    17,836 |     1,438 |    17,836 |     1,438 |     17,836 |      1,438 | 17,836 | 17,836 |
| transcribe      |    19,236 |     2,838 |    20,132 |     3,734 |     22,020 |      5,622 | OOM    | OOM    |
| align           |    18,180 |     1,782 |    18,180 |     1,782 |     18,180 |      1,782 | —      | —      |
| diarize         |    19,282 |     2,884 |    19,282 |     2,884 |     19,282 |      2,884 | —      | —      |

bs=32 and bs=48 OOM during transcription; PyTorch attempts the batch buffer allocation atomically — the spike is not captured by the 500ms poller before the kernel rejects it.

---

### Conclusions

1. **Transcription peak scales linearly with batch_size × audio length.** Long video: ~896 MiB per +8 batch step (bs=4→8→16), widening to ~3,680 MiB per +16 step (bs=16→32→48). Short video: no meaningful effect — too few batches at any bs.
2. **Align and diarize are batch-size independent.** Fixed cost regardless of bs or video length.
3. **With vLLM running (~16,398 MiB actual baseline)**, confirmed headroom on the long video:
   - bs=4:  19,236 MiB total → **4,837 MiB headroom** ✓
   - bs=8:  20,132 MiB total → **3,941 MiB headroom** ✓
   - bs=16: 22,020 MiB total → **2,053 MiB headroom** ✓ (tight)
   - bs=32: OOM — estimated ~25,700 MiB required
   - bs=48: OOM — estimated ~29,380 MiB required
4. **bs=32 and bs=48 are safe without vLLM** (9,302 and 12,982 MiB respectively).
5. **bs=16 is the optimal batch size for production** (vLLM running): best transcription throughput at a confirmed 2,053 MiB safety margin.
