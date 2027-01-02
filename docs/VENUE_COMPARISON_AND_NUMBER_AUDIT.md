# Venue comparison (ICCICSS 2027 vs CICTS 2027) and number audit

Prepared 22 Dec 2026 on branch `arena/c02ceb77-second-brain-major-project`.
Nothing has been submitted. No acceptance is guaranteed, and no conference is to be
paid for acceptance. Registration fees apply only after a paper is accepted.

## 1. Venue comparison

Sources: official pages (https://www.iccicss.org/call-for-papers,
https://www.iccicss.org/author-toolkit/registration-details, https://www.cicts.in/)
and the vTools IEEE listing (https://events.vtools.ieee.org/m/574963) for ICCICSS.

| Item | ICCICSS 2027 (NMIMS Hyderabad) | CICTS 2027 (BVRIT Hyderabad) |
|---|---|---|
| Dates / venue | 23–24 Jul 2027, SVKM's NMIMS Jadcherla campus | 9–10 Jun 2027, BVRIT Hyderabad |
| Technical sponsor | IEEE Hyderabad Section (IEEE Xplore inclusion subject to Section approval) | IEEE Hyderabad Section |
| Full-paper deadline | **25 Jan 2027** (both sources agree) | **10 Jan 2027** (hard deadline) |
| Notification | 10 Mar 2027 | 30 Mar 2027 |
| Camera-ready | **Conflict:** 25 Mar 2027 (home page) vs 31 May 2027 (vTools agenda) | 26 Apr 2027 |
| Registration | 2 Apr 2027 (both) | camera-ready and registration 26 Apr 2027 |
| Page limit | **6 pages maximum**, IEEE two-column. The page does not say whether references count; assume they do | **5 pages**; up to 8 pages at ₹1,000 per extra page |
| Template | IEEE two-column template linked from the call | IEEE template (Word or LaTeX) |
| Review | **Double-blind** (names, affiliations, acknowledgements, and identifying project names removed) | **Double-blind** |
| Similarity limit | **Below 10%** (plagiarism/similarity index) | Below 30% including references; any single source at 5% or more means no review; 60% or more is rejected |
| AI-generated content | **Below 20%** (stated on the call). Author must upload an AI Content Report | Not stated on the page read |
| Extra uploads | Manuscript, plagiarism report, AI content report | Anonymised PDF under 20 MB, no page numbers, no security settings, IEEE copyright form at camera-ready |
| Submission | Microsoft CMT only; email rejected | Microsoft CMT only; all authors must register on CMT before submitting |
| IEEE Xplore | Accepted, presented papers "may be submitted", subject to IEEE review and Hyderabad Section approval | "Planned", subject to IEEE Xplore quality checks. Not guaranteed |
| Registration fees (Indian rates, after acceptance) | IEEE member ₹5,900; non-IEEE ₹7,000; IEEE student ₹4,500; non-IEEE student ₹5,500 | IEEE member ₹7,500; non-IEEE ₹9,000; IEEE student ₹6,800; non-IEEE student ₹8,000 |
| Foreign rates | USD 150 (delegate) | USD 150–250 by category |
| Track fit for this paper | **Track 1** lists "Natural Language Processing", "Generative AI and Foundation Models", "Knowledge Discovery in Databases" and "Data Governance and Data Engineering". Good fit | No retrieval, memory or knowledge track. Tracks are computational intelligence for networks, power, embedded and sustainability. **Weak fit** |
| Paper length vs our draft | Current draft is 6 pages, so it fits with no cut | Current draft is 6 pages, so one page costs ₹1,000 above the 5-page base |

**Assessment.** ICCICSS is the better fit on track, later deadline, lower fees, and a page
limit that matches the draft. Its similarity limit (10%) and AI-content limit (20%) are
stricter, and the draft must be checked against both before submission. CICTS is the
weaker option on fit and has the earlier deadline. Neither venue can guarantee Xplore
inclusion, and both require double-blind review.

## 2. Status of what is committed

- Branch `arena/c02ceb77-second-brain-major-project`, HEAD `77f330e` ("README: results
  tables generated from the benchmark artefacts"). Its only commit beyond `main` (1edfcd2).
- Working tree is clean, apart from this new document.
- The head-to-head script (`backend/scripts/run_head_to_head.py`), its results JSON
  (`backend/personal_graph_head_to_head_results.json`), the `latest_wins` policy in
  `consolidate.py`, and the ICAD draft files were all merged into `main` through PR #14
  (commit 1edfcd2). They are not new commits on this branch.
- The output-path changes made earlier were reverted. They were never committed.
- **Mem0 step 2: not found.** No file, commit or message in the repository or its full
  git history mentions Mem0 (`git log --all -S Mem0` returns nothing). I cannot confirm
  what it was. The only "step 2" in the research plan was the head-to-head comparison,
  which is done and committed to `main`.

## 3. Head-to-head comparison: what it used and what it shows

Command: `python backend/scripts/run_head_to_head.py --out <path>`. Reproduced in this
sandbox. The output file was byte-identical (parsed JSON equal) to the committed file.

- **Inputs:** 70 self-authored personal-memory questions: 41 in the development split
  (37 cases) and 29 in the held-out split (26 cases). Same extracted claims and distractor
  notes for every system.
- **Extraction:** rule-based. spaCy (`en_core_web_sm`) was **not installed**, so the
  graph's extractor was the rule path. No LLM is used anywhere, and answers are read from
  graph evidence.
- **Systems:** flat similarity; `latest_wins` (newest value per slot, no volatility,
  hedging or conflict states; a **stand-in**, not a published system); consolidation
  without the conflict model; full policy.
- **Statistics:** exact two-sided McNemar on discordant questions; 10,000-sample paired
  bootstrap, seed 0.
- **Results:** pooled 70 questions: flat 0.471, newest-wins 0.871, consolidation 0.914,
  full 1.000. Full minus newest-wins +0.129, CI [0.057, 0.214], 9 vs 0 discordant,
  McNemar p = 0.0039.
- **What it does not show:** accuracy on real users, the same author wrote the cases and
  the policy, and no published system (Zep, MemStrata, CogMem, MemoryLACE, TAPE, T-GRAG)
  was run.

## 4. Number audit: draft (`docs/ICAD2027_Second_Brain.typ`, 6 pages)

Status key: **Reproduced** = recomputed here, matches. **Matches artefact** = equals the
stored JSON, but the run needs spaCy, which is not installed here, so it was not rerun.
**Fix** = wrong or unsupported in the draft. **Unverified** = no artefact supports it.

| Draft location | Claim | Status |
|---|---|---|
| Abstract, Table II | Core: Hit@5 1.000; MRR 0.833 / 0.944 / 0.944 / 1.000; stale@1 0.364 / 0.182 / 0.182 / 0.000; leak and dup 0.022 → 0.000 | Matches artefact (`benchmark_results.json`, `stats_results.json`, `ablation_results.json`). Stored extractor is spaCy. **Not reproducible here** |
| §VI-A | MRR relative gain 5.9% over hybrid and 20.0% over vanilla | Recomputed from 0.944 and 0.833: correct |
| §VI-A, Table III | Per-category MRR; "1–3 questions each" | Matches per-question data (checked in an earlier session). Descriptive only |
| §VI-A | Latency 29 / 23 / 76 / 51 ms; 1.26×, 3.30×, 2.22× | Matches stored values. Machine-dependent |
| Abstract, Table IV | Multi-user: MRR 0.880 / 0.940 / 0.940 / 0.960; stale 0.333 / 0.233 / 0.067; leak 0.062 / 0.045 / 0.000; p 0.0047 and 0.025 | **Reproduced** (earlier session). p-values match `benchmark_multi_user_results.json` |
| §VI-B | Persona cluster-bootstrap: stale vs vanilla [−0.32, −0.15]; vs hybrid [−0.28, −0.13]; MRR vs hybrid 0.02 [0.00, 0.06] | Matches `stats_results.json` (`personas.cluster_bootstrap`) |
| Abstract | "interval for the reduction against hybrid excludes zero" | True for the persona-level bootstrap only. The **core** bootstrap for stale vs hybrid is [−0.45, 0.00], which touches zero. The claim must name the persona level |
| §VI-B | Adaptive leaked in 0 of 30 queries | Matches (leak_rate 0.0) |
| Table V | Ablation rows 0.944 → 1.000; stale 0.182 → 0.091 → 0.000; dup falls only at consolidation; leak 0.022 → 0.043 → 0.046 → 0.000 | **Reproduced** (earlier session). Row labels read "1. temporal" and so on; they should read "+temporal" etc. **Fix** |
| §VI-C | "on two of eleven queries it slightly raises leakage" | **Unverified.** The ablation artefact has no per-query leak. Rephrase or drop |
| §VI-C | "of ten annotated conflicts it missed five value-change pairs … and raised two false positives" | **Fix, unsupported.** Stored dev run: 10 of 10 positives detected, 0 false positives. Stored holdout: 6 of 6 detected, 1 false positive. Neither file records misses of five. Remove or replace with the stored numbers |
| §IV-C | Dev P 1.000 R 1.000 (21 pairs, 10 positives); held-out P 0.857 R 1.000 (12 pairs, 6 positives) | Matches stored artefacts. The stored run does not record whether the ONNX NLI model loaded (the draft says so). Earlier session: a rule-only rerun gave dev recall 0.9. **Not reproduced here** |
| §IV-C | Severity s = P(contradiction); decision when P ≥ 0.55 | **Fix.** Code decides on the **minimum** of both premise orders ≥ 0.55 and reports the maximum as severity (`neural_nli.py`, `contradictions.py`). Fallback (no ONNX model) uses severity 0.55 + 0.45 × Jaccard, which the draft does not mention. The ONNX model file is not in the repository or sandbox, so the NLI path was **not exercised** |
| §IV-C, §VI-A | Damping 1 − 0.7s, bounded [0.3, 1.0] | Matches code (`contradictions.py` line ~661) |
| §IV-A | Weights v1 (0.30, 0.08, 0.22, 0.15, 0.15, 0.10, 0.18, 0.25); half-life 45 days | Checked w1, w3 and half-life in code; others not individually checked |
| §IV-D | Reworded duplicates ≈ 0.82; unrelated < 0.30; 0.90 "missed every reworded duplicate"; chose 0.78 | Matches a code comment (`consolidation.py`), which calls the 0.82 and 0.30 values "calibrated". **No stored artefact holds this distribution.** Label it as a development observation or give the data |
| §IV-D | "Sorting on importance alone proved actively harmful during development" | **Unverified anecdote.** No artefact. Remove or mark as informal |
| §V-A | 15 memories, 240-day window, 11 questions (9 answerable), 2 conflicts | Matches `benchmark_results.json` (corpus) and `app/research/bench.py` (`days_ago(240)`) |
| §V-D | "Sentence-BERT-style embeddings" in the architecture | Not used in any reported evaluation (dense backend is TF-IDF). Say so |
| §VI-D | 70 questions; Table VI: flat 0.488 / 0.448 / 0.471; newest-wins 0.854 / 0.897 / 0.871; consolidation 0.902 / 0.931 / 0.914; full 1.000 | **Reproduced** (head-to-head, above) |
| §VI-D | Full minus newest-wins +0.129, CI [0.057, 0.214], McNemar p = 0.004, 9 vs 0 | **Reproduced** |
| §VI-D | Full minus flat +0.529, CI [0.414, 0.643], p < 0.001 | **Reproduced** (McNemar p = 0 shown, exact value about 1e-11) |
| §VIII | LongMemEval: 419 questions; recall@5 0.895 "with or without" the graph | 419 matches. **Fix:** 0.895 is the **session-level** flat figure. Turn-level recall@5 is 0.8735. Recall is unchanged across systems, but the graph changed top-5 ordering on 15 questions, so "unchanged" must say "recall unchanged" |
| §VII | Benchmark runner "reproduces Tables II–III"; latency figures | Needs spaCy. **Not reproduced here** |
| §VIII | LongMemEval QA accuracy | Not run (retrieval only). The draft says so |

### Cannot reproduce in this sandbox

1. Core benchmark (Tables II, III, V core rows) and its latencies: spaCy extractor required.
2. Conflict detector numbers (§IV-C): the stored run's NLI state is not recorded, and the
   ONNX model is absent.
3. Any LLM answer accuracy: no LLM is available.
4. Any comparison to Zep, MemStrata, CogMem, MemoryLACE, TAPE or T-GRAG: not run.
5. LongMemEval answer accuracy (QA): not run. Retrieval only, 419 questions.
6. LoCoMo numbers are CC BY-NC 4.0 and are not in the draft's tables.

### Reproduced here

- Head-to-head (Table VI): identical to the committed JSON.
- Multi-user (Table IV) and ablation (Table V): matched stored values in an earlier session.
- Persona bootstrap intervals: match `stats_results.json`.

## 5. Required before any submission

1. Apply the fixes above to the draft. Do not apply them until the venue is chosen, because
   the IEEEtran port rewrites the text.
2. Port to the IEEEtran conference template for the chosen venue. The current draft is a
   Typst imitation of IEEE style, and both venues say non-template papers may be rejected.
   The sandbox cannot download IEEE's template from the IEEE site. I can try the
   IEEEtran class from GitHub, or you can compile in Overleaf.
3. Check similarity and AI-content figures with the venue's own tools. Limits:
   ICCICSS below 10% similarity and below 20% AI content; CICTS below 30% similarity.
4. Confirm the ICCICSS camera-ready date (25 Mar vs 31 May) with the organisers at
   iccicss.stmehyd@nmims.edu.
5. Confirm the author declaration on human authorship. That is a fact only the authors can
   state.
