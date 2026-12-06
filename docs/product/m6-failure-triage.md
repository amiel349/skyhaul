# M6 · AI failure triage

A maintainer opening a failed API or UI E2E run on main should see which test failed, the likely cause, which observations support it, and one concrete next check. When the evidence is inconclusive, the report should say `unknown` and identify the missing observation.

This planning PR precedes five implementation PRs. The owner approves the plan and merges each PR separately. The proposed rollout uses Gemini and an advisory Actions job summary. The [threat model](../security/threat-model.md) currently anticipates Claude and PR comments. Approval of this plan selects the summary and Gemini for M6. Update the threat model as each new surface lands. The existing quarantine bot retains responsibility for quarantine decisions.

## Implementation order

| PR | Deliverable | Acceptance and lowest test layer |
| --- | --- | --- |
| 1 | Define versioned evidence and report formats with worked examples. Define product, test, infrastructure, external dependency and unknown, including how to label ambiguous cases. | Contract tests accept a cited diagnosis and an unknown report with missing evidence. A validator test rejects a citation absent from the packet. |
| 2 | Build a local packet extractor over the existing E2E upload gate's staged results. Associate each observation with the test ID, workflow run and attempt, and test retry. Export bounded, allowlisted observations. | Fixture-based tests cover a final failure, a pass after retry, missing evidence, sensitive input and size limits. Retries remain distinguishable from workflow reruns. |
| 3 | Build a tool-free triage CLI with fake and Gemini providers. Treat evidence and provider output as untrusted. Render reports through validated fields with safe summary formatting. | Unit tests cover timeout, invalid output, unsafe text and invented citations. Each produces a safe unknown result. A fake-provider CLI test proves the packet-to-report wiring without credentials. |
| 4 | Evaluate Gemini and a fixed rules baseline on the same 40 held-out synthetic cases. Include clear failures, insufficient evidence and misleading instructions. Freeze labels and expected supporting observations before measuring. | Report both accuracy counts, errors by category and citation quality. Require at least 32 correct diagnoses, more correct than the baseline, and every privacy and citation check to pass. An incomplete live run reports availability and cannot qualify the release. |
| 5 | Publish an advisory Actions summary for failed E2E tests on trusted main runs after successful evidence staging. Grant the triage job read-only repository access. Use the approved run budget and a secret available only to the live provider step. | Repeat a synthetic failure twice on CI. Verify the summary names the correct attempt and the original test failure stays visible. Exercise a rejected gate and verify zero provider calls. |

## Evidence boundary

The E2E gate decides what can be staged. The extractor makes a narrower decision about what can leave CI for inference. Use repository-owned test identifiers and enumerated or normalized observations. Keep raw logs, traces, screenshots, request bodies, arbitrary exception text and credentials out of the packet. Validate and scrub the final report before publishing it. The model has no repository, shell or network tools. A missing packet or failed gate skips inference. Report only a fixed status in that case.

For example, a failed command-status assertion followed by a passing retry establishes the retry outcome. On its own it cannot identify whether the simulator, API or test caused the delay. A useful unknown report would ask the maintainer to check when the acknowledgement arrived relative to the assertion deadline.

## Owner checkpoints

- **Before PR 3** show three synthetic packets, their exact outbound fields, and proposed limits for calls, tokens, elapsed time and cost per run. Get approval before connecting the live provider.
- **Before PR 5** show the completed live score, the rules baseline, individual mistakes, and privacy and citation results. If the release bar is missed, bring the results to the owner before rollout.
- For each PR run the full `make check` before every push, wait for green CI and request independent review in a separate worktree. Run repeated checks on CI. Each test proves one behaviour with setup and cleanup in fixtures.
