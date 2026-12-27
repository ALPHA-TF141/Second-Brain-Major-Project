# ICAD 2027: submission checklist and cross-checks

Prepared 22 Dec 2026. Paper: `docs/ICAD2027_Second_Brain.typ` (compiled to
`docs/ICAD2027_Second_Brain.pdf`). Source of every number: the artefacts in `backend/`,
as listed in `docs/PAPER_AUDIT.md`.

## What cannot be promised

- **No acceptance can be guaranteed.** No checklist, edit or service makes a paper
  "100% safe". Review is by human reviewers, and ICAD states it uses 100% human
  reviewers. This checklist reduces avoidable rejection causes (format, scope, claims,
  references). It does not decide the outcome.
- **Do not pay for acceptance.** Legitimate IEEE conferences do not sell acceptance.
  Fees are charged for registration after a paper is accepted, and ICAD's registration
  is required before a paper goes to IEEE Xplore. Any offer of "guaranteed acceptance"
  for a fee is a warning sign of a predatory venue. Decline it.
- **Check the fee on the official site before paying.** I did not find ICAD's
  registration fee on the pages I could read.

## Conferences considered

| Conference | Fit | Deadline | Status |
|---|---|---|---|
| **IEEE ICAD 2027** (Medford/Boston, MA, 29–30 Jun 2027) | Track 1 topic 4, "Retrieval-Augmented AI, Knowledge Grounding & Memory" | **15 Jan 2027** | **Recommended.** IEEE Xplore inclusion for accepted and registered papers |
| IEEE SANKALP 2027 (Gwalior, India, 9–11 Apr 2027) | NLP, knowledge graphs, information retrieval | Sources disagree: 30 Nov 2026 (one listing), 31 Dec 2026 (the organiser's page) | Backup, only if the deadline is confirmed as 31 Dec. Foreign fees listed as US$120–250 |
| IEEE Cloud Summit 2027 (Washington DC, 24–25 Jun 2027) | RAG architectures, weaker fit | 16 Feb 2027 | Backup. Systems focus |
| NATP 2027, DASFAA 2027, ICNLP 2027 | Topic fit | Passed or not IEEE | Not chosen. NATP and DASFAA publish outside IEEE; DASFAA's deadline has passed |

Two ICAD sources conflict, and you must resolve this before submitting:

- `ieee-icad.org` (IEEE): 6–8 pages, dual-column, no page numbers, PDF, fonts embedded.
- `icad2027.org` (a different organiser page): Springer "Lecture Notes in Networks and
  Systems", **8–12 pages**, double-blind, its own template. This is not the IEEE rule set.

The `ieee-icad.org` FAQ also gives a conference date of 10–11 June 2027, while the call
says 29–30 June. Ask the programme chairs (Cristina Maier, cristina.maier@bc.edu; Surbhi
Kanthed, skanthed@redhat.com, from the call) or use the contact page to confirm which
submission rules apply.

## Rules for ICAD (IEEE) and how the draft meets them

| Rule (source: ieee-icad.org call) | Draft | Status |
|---|---|---|
| Oral session: full paper, 6–8 pages including figures, tables and references | 6 pages | **Pass**, at the lower bound. Adding text will push it up |
| IEEE dual-column format | Typst two-column layout that imitates IEEE style | **Action required.** Not verified against IEEE's template. Port to the official IEEEtran conference template (see below) |
| US Letter or A4 | A4 (595 × 842 pt) | Pass |
| PDF, all fonts embedded | 6 embedded fonts, none unembedded | Pass |
| Maximum 10.0 MB | 0.20 MB | Pass |
| No page numbers | Footer removed; no page-number text | Pass |
| No security settings | None applied by the generator | Pass |
| Submit through Microsoft CMT | Not yet done | **Action**: https://cmt3.research.microsoft.com/ICAD2027/ |
| Deadline 15 Jan 2027 | Today 22 Dec 2026, 24 days | Time-limited. Plan the rest of the work against this date |
| 100% human authorship (AI policy) | Not yet declared | **Action**: confirm how writing and tools were used, and follow IEEE's AI guidelines |
| Registration needed for IEEE Xplore | Not applicable until acceptance | Check the fee on the official site |

**Anonymity.** The ICAD IEEE page does not say whether review is double-blind. The
Springer-series page says it is. Until this is confirmed, the draft keeps author names.
If the review is double-blind, remove names and affiliations, and remove self-citations
that reveal authorship.

## IEEEtran template: the main open risk

The draft is not in IEEE's own template. `docs/latex/main.tex` and `paper/main.tex` use
`\documentclass[conference]{IEEEtran}`. This sandbox has no LaTeX installation and cannot
download IEEEtran, so I could not compile a LaTeX version of the revised paper. Next steps:

1. Open `docs/latex/main.tex` (or a fresh Overleaf project with the IEEEtran *conference*
   template).
2. Paste the revised text from `ICAD2027_Second_Brain.typ`, section by section, and check
   that the layout is still 6–8 pages.
3. Recompile, then rerun the checks in this document.

## Claim and number cross-checks (done)

| Check | Result |
|---|---|
| Every number in the revised draft against the artefacts | Checked by text extraction from the PDF. Fixed: stale@1 2/30 (not 1/30), multi-user p-values (0.0047 and 0.025), latency (29/23/76/51 ms), detector figures (dev 1.0/1.0; held-out 0.857/1.0), and the stale-at-1 range (0.0%–6.7%) in the conclusion |
| Multi-user and ablation artefacts re-run | Matched their stored values exactly |
| Core and conflict artefacts | Not re-run. They need the spaCy English model, which is not available here. The draft says so |
| Table III category figures | Matched the per-type data, but each category has only 1–3 questions. Labelled descriptive |
| Personal-memory table (Table VI) | Taken from `backend/personal_graph_head_to_head_results.json`. Self-authored cases; the newest-wins baseline is our stand-in, not a published system |
| Claims of "guarantee" or "statistically significant" | Removed or qualified. The MRR gain over hybrid is reported as not established |
| Section references | "Section VIII" removed; it does not exist |
| Visible formatting errors | Caption backslashes and the title backslash fixed; no stray backslashes in the PDF text |

## References: must check before submission

I could not verify all 21 entries from here. Check each against its DOI or arXiv page:

- [5] Bruch et al., IEEE Big Data 2024: venue and page details.
- [9] Cai et al., IJCAI 2023 survey: venue.
- [12] Zheng et al., TPAMI 2026 "early access": likely needs the final citation.
- [16] Ko et al., UBMK 2024 (ReRag): verify title, venue and pages.
- [17] Ji et al., "RAG Certainty". An earlier draft in this repo cites this paper as ICMLA 2024
  (DOI 10.1109/ICMLA61862.2024.00133), while this draft cites ICASSP 2025. Verify which is correct.

Also check that every in-text citation matches the reference number.

## Related work: what must be read before submission

The related-work draft (`docs/RELATED_WORK.md`) rests on abstracts. Read the full texts
of CogMem (2610.11314), MemStrata (2606.26511) and MemoryLACE (2609.03201) before
making any comparison in the paper. The revised paper does not claim to beat any of them.

## Decision needed from you

1. Confirm the ICAD submission rules and the review model (blind or not) with the chairs.
2. Confirm that writing and tool use comply with IEEE's AI policy.
3. Confirm the title. The draft was retitled because its body evaluates retrieval-level
   validity rather than the temporal graph. Keep the old title only if the graph results
   are added to the paper.
4. Port the draft into IEEEtran (Overleaf is enough).
