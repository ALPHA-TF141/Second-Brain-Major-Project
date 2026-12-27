# Related work: draft section

Status: **draft**. Built from arXiv/ACM abstracts and search snippets only. The full
texts were not read, and no reported number below was reproduced. Before submission,
read each cited paper in full, check every quoted figure against its source, and
recheck the dates and venues. Items marked *(verify)* were not confirmed in the search.

## Draft text

**Memory for personal agents.** Several recent systems store a user's history as a
temporal graph so that an agent can answer questions about facts that change.
Zep builds a bi-temporal knowledge graph in which contradicted facts are invalidated
rather than deleted, and it uses an LLM to decide when facts contradict [1]. TAPE
proposes a temporal graph memory for personal LLM agents, with community-search
retrieval [2]. T-GRAG is a temporal GraphRAG method evaluated on Time-LongQA, a set of
annual-report questions, and reports gains from its own ablations [3]. These systems
treat time as a first-class property of memory, but their update and conflict
decisions rely on LLM calls, which makes them hard to audit or repeat exactly.

**Closest prior work.** CogMem stores claims in a graph with CURRENT, SUPERSEDED and
CONFLICTING views and evaluates on LoCoMo and LongMemEval [4]. It is the nearest
system to this work in its goals. Its intent parsing and judging use LLMs. MemoryLACE
adds merge, supersession and contradiction relations, classified by an LLM, and
reports runtime reduction against Hindsight on BEAM and StructMemEval [5]. MemStrata
uses deterministic (subject, relation, object) supersession with a bi-temporal ledger
and no LLM call in the update path [6]. SodaMem adds SUPERSEDES, CONTRADICTS and
UPDATES edges and reports 92.8% on LongMemEval-S, graded by the authors [7]. A
conflict-aware RAG design detects conflicts at ingestion and retrieval time with an LLM
judge and shows the conflicts to the user [8]. Among these, MemStrata is the closest in
mechanism, since it also avoids LLM calls, but it resolves supersession by rule without
an explicit state for disputed or abstained answers.

**Relation to this work.** The present system is a deterministic consolidation policy.
Each fact has an explicit status (current, superseded, past, retracted, disputed,
tentative, temporary, ended). A value that conflicts with the current one is either
superseded by an announced or implicit change, or held as disputed and surfaced to the
user, depending on the relation's volatility. The policy abstains when the graph cannot
decide, and the user can confirm, correct, reject or retain a fact. No LLM runs in
extraction, consolidation or answer selection. We do not claim that this beats the
systems above. We have not run them, and our evaluation differs from theirs. In a
controlled set of 70 questions, written by the same author as the policy, the full
policy scores 1.000, a newest-wins baseline 0.871 and the flat retriever 0.471. The
gap is concentrated in contradiction and hedged-claim questions, which the policy is
designed to handle [this work]. On LoCoMo, date resolution raises temporal-question
token F1 from 0.36 to 0.49 over a reader without date arithmetic, but graph variants do
not change evidence recall, because LoCoMo contains few updates or contradictions.
On LongMemEval, turn-level recall@5 is 0.895 with or without the graph. Answer accuracy
was not measured.

**Benchmarks.** LongMemEval tests long-term chat memory, including knowledge updates
and temporal reasoning [9]. LoCoMo contains long multi-session conversations with
question types that include temporal reasoning [10]. Neither was designed to test
whether a memory system reports a conflict or abstains. Conflict and abstention
are therefore measured here on controlled cases rather than on those benchmarks.

## Reference list (draft, to verify)

[1] P. Rasmussen et al., "Zep: A Temporal Knowledge Graph Architecture for Agent Memory," arXiv:2501.13956, 2025. *(verify authors)* Abstract read; the reported LongMemEval gain is the authors' figure with a GPT-4o reader.

[2] TAPE, temporal graph memory for personal LLM agents, IEEE ICDE 2026, DOI 10.1109/ICDE65706.2026.00318. Abstract only. *(verify authors)*

[3] T-GRAG, Temporal GraphRAG, arXiv:2508.01680, ACM MM 2025. Abstract only.

[4] CogMem, arXiv:2610.11314, 2026. Abstract only. **Not** the arXiv:2512.14118 paper that also uses the name "CogMem"; keep the two separate.

[5] MemoryLACE, arXiv:2609.03201, 2026. Abstract only.

[6] MemStrata, arXiv:2606.26511, 2026. Abstract only.

[7] SodaMem, arXiv:2608.08055, 2026. Abstract only.

[8] Conflict-aware RAG, arXiv:2611.41367, 2026. Abstract only.

[9] D. Wu et al., "LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory," arXiv:2410.10813, 2024. *(verify ID)*

[10] A. Maharana et al., "Evaluating Very Long-Term Conversational Memory of LLM Agents," arXiv:2402.17753, ACL 2024. *(verify ID)*. LoCoMo is released under CC BY-NC 4.0; state this where the data is used.

Also seen and not included in the core comparison: CARE (EMNLP 2025) and CARE-RAG (arXiv 2507.01281).

## Before this section can be submitted

- Read [4], [5], [6] and [7] in full. These are the closest comparison, and the
  mechanism descriptions above come only from their abstracts.
- Decide whether to run MemStrata-style or CogMem-style systems. Neither can be run here
  without an LLM, so a comparison would need the authors' code or a clearly labelled
  re-implementation.
- Keep the wording "not compared" for every system that was not run.
