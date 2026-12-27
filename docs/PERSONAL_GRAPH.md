# Adaptive temporal personal knowledge graph

Second Brain keeps a structured, evolving model of the user built from what the
user says, and uses it to retrieve evidence for answers. This page covers how it
works, what was measured, and what was not.

```
user text ──► claims ──► facts ──► evidence subgraph ──► answer / conflict / tentative / abstain
             (stored,    (derived    (current, earlier,
              with        on read)    conflicting + sources)
              source)
```

Code: `backend/app/personal_graph/`. The UI is **Memory Graph** (`/#/memory-graph`).
The API is `/api/pkg/*`.

## Where facts come from

Only text **the user wrote**: memories of type `manual`, `chat` or `voice`.
Screen captures, web pages and received mail are never read, because their "I"
is someone else. A chat message that states something about you is saved as a
`chat` memory, so it has a source you can inspect or delete. Set
`PKG_LEARN_FROM_CHAT=false` to turn that off, or `PKG_ENABLED=false` to leave
the graph out of chat.

The extractor is rule-based, English only, and deliberately conservative. It
covers common personal statements: home, work, role, study, preferences,
likes, pets, names, allergies, routines, relationship status, named dates and
numbers (birthday, exam, deadline, password, ...), and dated events. Anything
it misses is still retrievable as a source memory by the usual search.

## Two kinds of time

Every claim has a **record time** (when you said it) and, when the text says
so, a **valid time** (when it applies). "Back in January I joined a gym", said
on 20 March, answers *"When did I join?"* with January and *"When did I tell
you?"* with 20 March. Relative expressions are resolved against the day the
statement was made and reported no more precisely than they were said.

## Consolidation and conflict policy

A *claim* is one statement from one source; a *fact* is what the graph
currently believes about one (person, relation, condition), with every
supporting claim. Facts are recomputed from claims on every read, so deleting a
source takes effect at once and no derived row can go stale.

Repeated statements are merged: confidence is a noisy-OR over independent
sources. A *different* value in a single-valued slot is decided in this order:

| Signal | Outcome |
|---|---|
| explicit correction ("sorry, I meant...") | old value **retracted** (never true) |
| the new claim is about an earlier time | new one is **past** |
| announced change ("moved", "now", a later date) | old value **superseded**, kept as history |
| same person, after the relation's horizon | **superseded** (implicit change) |
| otherwise | both **disputed**, and the answer asks which is right |

The horizon depends on how volatile the relation is:

| Class | Relations | Implicit change after | Confidence half-life |
|---|---|---|---|
| immutable | origin, birth data, relatives' names | never | none |
| schedule | exam, deadline, appointment | never | 180 days |
| slow | home, employer, role, phone, diet | 14 days | 1095 days |
| fast | preferences, favourites, habits | 7 days | 365 days |
| activity | current focus and project | immediately | 180 days |

Hedged claims ("I might...") stay **tentative** and never displace a firm fact.
Temporary ones ("this week", "for a month") sit on top of the standing value
until they expire. Conditions ("at home", "on weekends") are separate slots, so
they do not contradict. Lists (likes, pets, allergies) accumulate, and "I don't
like X anymore" ends X. A decayed confidence below 0.5 marks a fact for review.

## User controls

Inspect every fact with its status, dates, confidence and quoted sources.
**Confirm** settles a conflict. **Correct** retires a wrong value and records
the right one. **Not true** drops a claim but keeps the memory. **Pin** stops a
fact ageing; **stop using after** sets a retention date. Deleting the source
memory removes its facts; a permanent delete also purges the extracted text.

| Endpoint | |
|---|---|
| `GET /api/pkg/graph` | facts, summaries, sources |
| `POST /api/pkg/ask` `{question, as_of?}` | decision and evidence subgraph |
| `POST /api/pkg/statements` `{text}` | remember a statement |
| `POST /api/pkg/claims/{id}/confirm\|correct\|reject\|retention` | user controls |

In chat, the graph's sources are placed ahead of the usual search results (at
most three), and the prompt states which values are current, earlier or in
conflict. With no language model running, the chat answers from the graph.

## Evaluation

```bash
python backend/scripts/run_personal_graph_eval.py cases
python backend/scripts/run_personal_graph_eval.py locomo --data LoCoMo/data/locomo10.json \
    --embedding-model sentence-transformers/all-MiniLM-L6-v2     # pip install nltk
python backend/scripts/run_personal_graph_eval.py longmemeval --data longmemeval_s_cleaned.json
```

No LLM is used anywhere. Results: `backend/personal_graph_*_results.json`.

Systems (the five ablations):

| Name | Valid time | Merge and supersede | Adaptive | Conflict links |
|---|---|---|---|---|
| `flat` | similarity ranking only | | | |
| `temporal_graph` | yes | no | no | no |
| `consolidation_only` | yes | yes | yes | no |
| `conflict_only` | yes | no | no | yes |
| `full` | yes | yes | yes | yes |

### Controlled cases

Updates, corrections, temporary and recurring values, conditions,
contradictions, delayed reports, past-state and record-time questions, hedging,
abstention and lists, with unrelated notes mixed in
(`app/research/memory_cases/`). Accuracy means the right decision type and the
right value, read from the evidence without an LLM.

| | flat | temporal_graph | consolidation_only | conflict_only | full |
|---|---|---|---|---|---|
| Development, 41 questions | 0.488 | 0.854 | 0.902 | 0.927 | **1.000** |
| Held out, 29 questions, first run | 0.414 | 0.862 | 0.897 | 0.931 | **0.966** |
| Held out, after two bug fixes | 0.448 | 0.897 | 0.931 | 0.966 | 1.000 |
| Stale answers, held out | 0.333 | 0 | 0 | 0 | 0 |
| Conflict recall, held out | 0 | 0 | 0 | 1.0 | 1.0 |

What separates the systems: only conflict-aware ones report contradictions;
only adaptive ones keep "I might join..." from replacing the current employer;
without adaptivity a change with no cue word ("editor: Vim", a year later "VS
Code") is reported as a conflict; `flat` mostly fails corrections, past states
and lists.

**Read these with care.** The same author wrote the cases and the code. The
development set was used to build it. The held-out set was written before the
extractor, but its first run exposed two bugs (an allergy phrasing and a
faithfulness check), which were then fixed. The cases probe each mechanism, so a
high score shows the implementation does what it is designed to do. It is not
evidence of accuracy on real users.

### Head-to-head with a newest-wins baseline

`python backend/scripts/run_head_to_head.py` runs the same 70 questions (41 dev, 29
held out) through four systems and reports paired statistics: exact McNemar tests
on discordant questions, and 95% paired bootstrap intervals (10,000 resamples,
seed 0). Results: `backend/personal_graph_head_to_head_results.json`.

`latest_wins` is deterministic newest-wins supersession per (subject, relation,
condition): no volatility horizons, no hedging, no conflict states. It is a
stand-in for rule-based supersession, written for this comparison. It is **not** a
reimplementation of any published system, and no published system was run here.

| System | Dev (41) | Held out (29) | Pooled (70) |
|---|---|---|---|
| flat | 0.488 | 0.448 | 0.471 |
| latest_wins | 0.854 | 0.897 | 0.871 |
| consolidation_only | 0.902 | 0.931 | 0.914 |
| full | **1.000** | **1.000** | **1.000** |

Paired differences on the pooled 70 questions:

| Comparison | Difference | 95% CI | Discordant (A only / B only) | McNemar p |
|---|---|---|---|---|
| full vs latest_wins | +0.129 | [0.057, 0.214] | 9 / 0 | 0.004 |
| full vs consolidation_only | +0.086 | [0.029, 0.157] | 6 / 0 | 0.031 |
| full vs flat | +0.529 | [0.414, 0.643] | 37 / 0 | <0.001 |
| latest_wins vs flat | +0.400 | [0.286, 0.529] | 29 / 1 | <0.001 |

The full-vs-latest_wins gap sits in two categories. On `contradiction`, latest_wins
scores 0.0 on both splits and full 1.0. On `tentative` (hedged claims), latest_wins
scores 0.0 on both splits, consolidation_only 1.0 and full 1.0. A newest-wins rule is wrong on these by construction, so the
gap measures whether the mechanisms are present, not how often they matter in real
use. The cases were written by the same author as the policy, so this is a test of
designed behaviour, not an independent benchmark.

### LoCoMo

10 conversations, 5,882 turns, 1,986 questions. Evidence recall@k over
categories 1-4; graph systems put fact sources ahead of the same ranker.

| | recall@5 | recall@10 | recall@25 | temporal-question recall@5 |
|---|---|---|---|---|
| BM25, flat | 0.512 | 0.599 | 0.685 | 0.622 |
| BM25 + graph | 0.511 | 0.602 | 0.687 | 0.633 |
| MiniLM, flat | 0.354 | 0.445 | 0.576 | 0.405 |
| MiniLM + graph | 0.393 | 0.474 | 0.596 | 0.576 |

All four graph variants retrieve identically: LoCoMo has almost no updates or
contradictions, so it cannot tell consolidation or conflict policies apart.

Temporal questions (321), answered with a date and scored with LoCoMo's
normalisation and Porter-stemmed token F1:

| Method | BM25 | MiniLM |
|---|---|---|
| session date of the top turn | 0.358 | 0.308 |
| resolve "yesterday", "last week"... in the top turn | 0.452 | 0.359 |
| + dated events from the graph | **0.494** | **0.490** |

This gain is over a reader that does no date arithmetic. An LLM given the turn
and its date could do some of it on its own; that comparison was not run.

Cost: 1,115 claims (937 of them events) from 5,882 turns; extraction 0.31 ms per
turn; consolidation under 2 ms per conversation; graph query under 0.3 ms.

### LongMemEval (turn-level retrieval, 419 questions)

| session level | recall_any@5 | recall_all@5 | ndcg_any@10 |
|---|---|---|---|
| BM25 | 0.895 | 0.726 | 0.733 |
| BM25 + graph (full) | 0.895 | 0.723 | 0.732 |

The graph does not help retrieval here. It changed the top 5 on 15 questions,
and slightly hurt multi-session ones. Its intended benefit, avoiding stale or
contradictory answers, shows only in answers, which need an LLM reader and
judge.

## Not measured, and limits

- **Answer accuracy and calibration with an LLM.** No model was available, so
  LoCoMo and LongMemEval question answering was not scored.
- **Real users.** The extractor's coverage of everyday language is unmeasured
  outside the cases above. On LoCoMo most claims are events; open-ended facts
  are missed. It cannot yet link "it", "there" or "my new job".
- **Related systems** (Zep, TAPE, T-GRAG, CogMem, MemoryLACE) were not
  reproduced or compared, so no novelty or superiority claim follows from this.
- **Design choices** (horizons, half-lives, three graph slots) were fixed by
  reasoning, not fitted. One was changed after inspecting LoCoMo: focus and
  project became "newest wins", because two parallel projects were being
  reported as a contradiction.
- **Scale.** Facts are recomputed from all claims on each question; that is
  milliseconds for thousands of claims and would need caching far beyond that.
