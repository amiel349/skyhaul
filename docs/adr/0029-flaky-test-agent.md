# 0029 · An agent that fixes flaky tests

Status: accepted · 2026-12-30

Design: [`docs/architecture/m6-flaky-agent.md`](../architecture/m6-flaky-agent.md). Builds on [ADR 0021](0021-e2e-framework.md).

## Context

The quarantine bot moves a flaky test out of the main run. After that a person has to reproduce it, find the cause, fix it and prove the fix. The first M6 plan only added a written diagnosis of red runs, by a model without tools, which leaves all of that work.

## Decision

1. **The agent fixes, and a person merges.** It works on quarantined E2E tests only and may edit only existing E2E test files and page objects. A product bug ends in a report.
2. **Fixed code decides whether a fix is good.** Repeated runs in the mode that failed, and a static guard on the diff. Whether a changed assertion still proves the same thing is shown to the person who merges. The model's opinion of its own work decides nothing.
3. **LangGraph for the order of the steps, the Claude Agent SDK inside the steps that need a model.** The runs, limits and guard are plain Python functions that are tested without a model.
4. **Three jobs.** The job with the Claude credential cannot write to the repository, and the job that can write runs nothing from the patch. Generated test code runs only in a throwaway container.

## Considered

- **LangGraph with the Messages API and our own tools.** Full control of the tools, but we would write and secure file reading, search and editing ourselves, and a subscription token would not work.
- **The Claude Code GitHub Action.** Least code, but the order of steps, the limits and the proof would live in a prompt.
- **A plain Python loop.** Possible: the graph is small. LangGraph makes the branches explicit and testable one by one, and the project wants to show it. The cost is a dependency.
- **A second Unix user instead of a container.** Hides the credential, but leaves shared folders, leftover processes and the internet open.
- **Diagnosis only (the first plan).** Safer, but saves little work.

## Consequences

- The rule "the triage agent has no tools" becomes "read and edit tools on the checkout only, no shell or network".
- Two new dependencies, `langgraph` and `claude-agent-sdk`, in a dependency group of their own that only this tool installs.
- A public repository gets a workflow with the owner's Claude subscription token, which also shares the owner's usage limits. No pull request can start it.
- A flaky test whose cause is in `tests/infra` or the product still needs a person.
