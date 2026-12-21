# M6b · Retrieval of past failures for triage

Status on 2026-12-21: **plan for the owner's review.** Nothing is built. M6 itself is a plan too ([`m6-failure-triage.md`](m6-failure-triage.md)); this work starts only after M6 has shipped.

## Goal and done when

When a failed test on main looks like a failure the owner has already diagnosed, the triage report should say so and use it: "the same test failed with the same reason 12 days ago, and that was confirmed as an infrastructure cause". The precedent is extra evidence next to this run's observations. It never replaces them.

Done when retrieval beats triage without retrieval on M6's 40 held-out cases by the bar below, and the owner decides to keep it. If it misses the bar, it is removed and the result is recorded here as a decision.

## Why here and not in SkyhaulAI

M5 decided **No RAG** for the copilot: the fleet snapshot, the command schema and the place list fit in one prompt ([`m5-skyhaul-ai-chat.md`](m5-skyhaul-ai-chat.md)). That still holds. Triage is different: everything it needs about the current run already fits in the packet, but a single run cannot tell whether this failure has happened before and what it turned out to be. That history is the one missing input, and it does not fit in a prompt as it grows.

## What exists to build on

- The results ledger (`tests/infra/policy/results.py`) folds one run into `results.json`: outcome, attempts and a redacted `first_error`. It keeps no history across runs, and `first_error` is free text, so it cannot leave CI under M6's evidence boundary.
- M6 PR 2 adds the structured, allowlisted record per pytest attempt, and the packet built from it. These records, not the ledger's text, are what retrieval reuses.

## Design

### A. What is retrieved, and from where

A **history corpus**: one committed JSONL file in the repository (`tools/triage/history.jsonl`, final path set in PR 1). Each line is one past final failure that the owner has diagnosed:

- the static test ID and the observations of its final attempt, in exactly the packet's schema (phase, outcome, allowlisted reason, bounded numbers);
- the confirmed category, from M6 PR 1's enum (product, test, infrastructure, external dependency);
- the date it was confirmed.

Nothing else: no opaque case ID, no run link, no free text, no past model output. A past diagnosis written by the model is not stored, so the model never learns from its own unconfirmed answers.

A line enters the corpus only through a pull request that the owner merges. His merge is the confirmation. The repository is public, and the fields are the same enums and bounded numbers that already pass M6's boundary, so the file exposes nothing new.

The corpus is not built from old Actions artifacts. They expire after 90 days, carry no confirmed cause, and reading them would need another token and another provenance check.

### B. How retrieval works

Deterministic matching in code, with no embedding model and no vector store. Every field is an enum or a bounded number, so exact matching says everything similarity could, and an embedding call would be one more outbound data flow.

For each failed test, pick at most 3 precedents, newest first, in this order:

1. same static test ID and same final reason;
2. same final reason, another test;
3. same static test ID, another reason.

Precedents older than 180 days are not retrieved, since the test or the product has probably changed. The corpus is capped (for example 500 lines), and CI fails if it grows past the cap or a line fails the schema. With an empty corpus, the request is byte-identical to core M6's request.

### C. Staying inside the evidence boundary

- Precedents are read from the corpus in the trusted main commit that the triage job already checks out with read-only access. Pull request runs stay excluded, as in M6.
- Every corpus line is validated with the same packet schema before it is used. A line with an extra or free-text field fails CI.
- Precedents go to the model in their own delimited data block, labelled as past cases and not observations of this run. They get their own citation IDs (`h1` to `h3`), separate from this run's observations.
- The report validator gets one new rule: a diagnosis other than `unknown` must cite at least one observation of this run. A diagnosis supported only by precedents is rejected and becomes a safe `unknown`.
- M6's marker test is extended: the serialized fake-provider request with precedents still holds neither synthetic marker, and a corpus line carrying a marker is rejected by the schema check.
- The published summary names the precedents it used (test ID, category, age in days) from validated fields only.

### D. When

After M6 PR 5 is merged, the core live score has met M6's bar, and the advisory summary has run on main. If core M6 misses its own bar, retrieval is not the fix, and this plan waits.

## Evaluation: with and without retrieval

Use M6's 40 held-out synthetic cases and its frozen rubric, unchanged.

**Eval corpus, frozen before measuring.** Before any live run, commit an eval corpus and the rule that built it. Each held-out case is assigned by a seeded draw to one group:

- about 16 with a **matching precedent** (same category as the case's true answer);
- about 8 with a **misleading precedent** (same test and reason, a different category);
- about 16 with **no precedent**.

Insufficient-evidence cases are spread across the groups, so a precedent is tested against turning an `unknown` into a guess. Precedent lines are generated from the case with different numbers, never copied. Distractor lines for other tests fill out the corpus. This eval corpus is separate from the real one.

**Four arms in one live session:** rules, rules with precedents, Gemini, Gemini with precedents. Gemini without precedents is rerun rather than taken from M6 PR 4, so the two Gemini arms face the same model version. The rules arm with precedents uses one fixed rule: take the confirmed category of a tier-1 precedent.

**Keep retrieval only if all of these hold:**

1. Gemini with precedents gets at least 3 more correct diagnoses than Gemini without, and at least 32 of 40.
2. Every insufficient-evidence case still returns `unknown` naming the missing observation.
3. In the misleading group, at most one case that was right without precedents turns wrong with them.
4. Every privacy and citation check passes, including the rejection of precedent-only diagnoses.
5. Gemini with precedents beats rules with precedents. If the simple rule does as well, the owner chooses between shipping the rule and dropping retrieval.
6. Tokens and calls per run stay within the budget the owner approved for M6.

An incomplete live run reports availability and cannot qualify, as in M6.

What this measures: whether the model uses a precedent correctly and resists a misleading one. It does not show how often real failures on main repeat. That is learned only after real lines are added.

## PR plan

| PR | Deliverable | Acceptance and lowest test layer |
| --- | --- | --- |
| 1 | History line format (a version bump of M6's evidence format), `h` citation IDs, the validator rule, the corpus file with its CI check, and the frozen eval corpus with the rule that built it. | Contract tests accept a diagnosis citing this run and a precedent, and reject a precedent-only diagnosis. Schema tests reject a free-text field, an extra field and a corpus over the cap. |
| 2 | The retriever and its packet block, off by default in the triage CLI. | Unit tests cover the three tiers, the 180-day cut-off, the cap of 3 and an empty corpus giving a byte-identical request. A fake-provider CLI test inspects the serialized request for allowlisted fields only and absent markers. |
| 3 | The four-arm live evaluation and its report. If the owner keeps retrieval: turn it on in the Actions summary, show the precedents used, update the threat model. If not: remove the retriever and record the decision here. | The report shows every arm's counts, errors by category, citation quality and per-case flips between the Gemini arms. |

Adding real corpus lines (a small command that turns a staged packet and the owner's category into a validated line) comes after the keep decision, in a follow-up.

## Owner checkpoints

- **Approving this plan** approves: a committed corpus in the public repository, lines added only by his merge, and deterministic matching with no embeddings.
- **Before PR 1 merges** he sees the eval corpus's groups, how many cases fall in each, and the keep bar. Both are frozen before any live run.
- **Before PR 3's live run** show the exact outbound request with precedents for three synthetic packets, and the added tokens and calls per run against M6's approved budget. Obtain approval before the run.
- **After the live run** show all four arms, every case that changed between the Gemini arms, and the misleading group's results. The owner decides to keep or remove retrieval.
- For each PR run the full `make check` before every push, wait for green CI and request independent review in a separate worktree, as in M6.

## Out of scope

- Retrieval in SkyhaulAI (M5's No RAG decision stands).
- Embedding models, vector databases and retrieval over raw logs, traces or screenshots.
- Automatic labels from the quarantine bot or from the model's own reports.
- Changes to quarantine decisions, which stay with the quarantine bot.
