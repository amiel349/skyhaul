# M6 · AI failure triage

A maintainer opening a failed API or UI E2E run on main should see which test failed, the likely cause, which observations support it, and one concrete next check. When the evidence is inconclusive, the report should say `unknown` and identify the missing observation.

This planning PR precedes five implementation PRs. The owner approves the plan and merges each PR separately. The proposed rollout uses Gemini and an advisory Actions job summary. The [threat model](../security/threat-model.md) currently anticipates Claude and PR comments. Approval of this plan selects the summary and Gemini for M6. Update the threat model as each new surface lands. The existing quarantine bot retains responsibility for quarantine decisions.

A follow-up plan adds retrieval of owner-confirmed past failures as extra evidence, after this milestone ships: [`m6b-triage-retrieval.md`](m6b-triage-retrieval.md).

## Implementation order

| PR | Deliverable | Acceptance and lowest test layer |
| --- | --- | --- |
| 1 | Define versioned evidence and report formats with worked examples. Define product, test, infrastructure, external dependency and unknown, including how to label ambiguous cases. | Contract tests accept a cited diagnosis and an unknown report with missing evidence. A validator test rejects a citation absent from the packet. |
| 2 | Capture a structured record per pytest attempt, stage it through the existing E2E upload gate, and build a local packet extractor. Associate each observation with the test ID, workflow run and attempt, and test retry. Export bounded, allowlisted observations. | Fixture-based tests cover a final failure, a pass after retry, missing evidence, sensitive input and size limits. Retries remain distinguishable from workflow reruns. |
| 3 | Build a tool-free triage CLI with fake and Gemini providers. Treat evidence and provider output as untrusted. Render reports through validated fields with safe summary formatting. | Unit tests cover timeout, invalid output, unsafe text and invented citations. Each produces a safe unknown result. A fake-provider CLI test proves the packet-to-report wiring without credentials. |
| 4 | Evaluate Gemini and a fixed rules baseline on the same 40 held-out synthetic cases. Include clear failures, insufficient evidence and misleading instructions. Freeze labels and expected supporting observations before measuring. | Report both accuracy counts, errors by category and citation quality. Require at least 32 correct diagnoses, more correct than the baseline, and every privacy and citation check to pass. An incomplete live run reports availability and cannot qualify the release. |
| 5 | Publish an advisory Actions summary for failed E2E tests on trusted main runs after successful evidence staging. Grant the triage job read-only repository access. Use the approved run budget and a secret available only to the live provider step. | Repeat a synthetic failure twice on CI. Verify the summary names the correct attempt and the original test failure stays visible. Exercise a rejected gate and verify zero provider calls. |

## Evidence boundary

The E2E gate decides what can be staged. The extractor makes a narrower decision about what can leave CI for inference. Use a static, repository-owned test identifier and an opaque per-case ID assigned independently of parameter values. Accept observation values only from fixed enums or bounded numbers. In CI, put distinct synthetic markers in a parameter display ID and a free-text log field. Inspect the exact serialized fake-provider request and assert that neither marker appears. Keep raw logs, traces, screenshots, request bodies, arbitrary exception text and credentials out of the packet. Validate and scrub the final report before publishing it. The model has no repository, shell or network tools. A missing packet or failed gate skips inference. Report only a fixed status in that case.

For example, a failed command-status assertion followed by a passing retry establishes the retry outcome. On its own it cannot identify whether the simulator, API or test caused the delay. A useful unknown report would ask the maintainer to check when the acknowledgement arrived relative to the assertion deadline.

## Attempt identity and CI handoff

The current results ledger retains the first error and the number of attempts. PR 2 records phase, outcome and an allowlisted reason at collection time for each retry. Join on workflow run ID, workflow attempt, static test ID, opaque case ID and pytest attempt. Keep the existing ledger compatible. Two retries with different failure reasons must preserve both observations. Two parameter labels that share a sanitized folder name must yield separate records.

PR 5 exposes the E2E test step outcome, gate outcome and successfully uploaded packet artifact ID as job outputs. The triage job evaluates its condition even after upstream failure. Live inference requires a failed main-suite test step, a successful gate and upload, and a packet whose run and workflow attempt match the current run. Exclude cancellations, pull requests, canaries, the flaky lane and failures before tests ran. Missing artifacts and provenance mismatches skip the call. Use a keyless synthetic canary in PR CI to exercise the same handoff and conditions with a fake provider. Assert one call and a correctly attributed summary on an eligible failure, and zero calls after a rejected gate.

## Evaluation rubric

Freeze the rules baseline and rubric before opening the held-out cases. Score both providers identically. A diagnosis earns credit only for the expected category and citations that support that diagnosis under the case rubric. A citation to a real but irrelevant observation fails the citation gate. An insufficient-evidence case requires an unknown result naming the missing observation. Every such case must pass, independently of aggregate accuracy. Include a fixture for each gate and count provider unavailability separately from a deliberate abstention.

## Owner checkpoints

- **Before PR 3** show three synthetic packets, their exact outbound fields, and proposed limits for calls, tokens, elapsed time and cost per run. Record the provider tier and its data-use terms for these exact fields. Ask the owner to select a dedicated project or an enforceable shared-project reservation that accounts for Copilot and its evals. Show the aggregate call, token and spend limits across overlapping runs and reruns, how capacity is reserved before a call, and how an exhausted or unavailable budget produces a fixed status and zero calls. Obtain approval for the terms and budget before sending real evidence.
- **Before PR 5** show the completed live score, the rules baseline, individual mistakes, and privacy and citation results. If the release bar is missed, bring the results to the owner before rollout.
- For each PR run the full `make check` before every push, wait for green CI and request independent review in a separate worktree. Run repeated checks on CI. Each test proves one behaviour with setup and cleanup in fixtures.
