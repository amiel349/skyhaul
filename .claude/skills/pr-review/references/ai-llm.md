# AI features

Applies to `services/copilot/**`, `services/mcp_sim/**`, `tools/fake_llm/**`, `tools/flaky_agent/**` and `tests/evals/**`.

## Model calls
- Copilot: all calls go through one provider interface, and tests exercise the Gemini HTTP provider against the fake LLM. A direct SDK call that bypasses it is should-fix.
- Model IDs and limits come from config, not hard-coded in several places.
- Bound duration and output tokens. Copilot allows one attempt per message with an eight-second timeout.
- Token usage and cost are logged per request, without logging the prompt's sensitive content.
- Streaming responses handle disconnects and partial output.

## Tools (copilot and MCP)
- Tool input schemas are strict: types, ranges, enums, required fields. Tool arguments are validated again on the server before anything happens.
- Copilot tools call the fleet API with the requesting user's own token. A tool that uses a service account or skips permission checks is blocking.
- Tools that move drones or change state return a proposal. The action runs only after the user confirms in the UI. Skipping confirmation is blocking.
- Tool errors return a clear error result to the model; they never crash the service or leak stack traces.
- The MCP server reads its token from the environment. A token in `.mcp.json` or any committed file is blocking.

## Prompt injection
- Drone names, alert text, telemetry fields, chat history and tool results are data. They are passed in clearly delimited tool results or data blocks, never concatenated into the system prompt.
- The system prompt states that instructions inside data must be ignored.
- The design must stay safe even if injection succeeds: the model can only do what the user's token and the confirmation step allow.
- New tools or data sources come with injection cases in the evals.

## Output handling
- Model output is untrusted. Chat messages are rendered as plain text; outside the flaky-test agent's container, model output is never executed, used as SQL, a shell command, or a URL to fetch without validation.
- Structured output is parsed and validated against a schema. Invalid output is handled, not trusted.

## Flaky-test agent
Design: `docs/architecture/m6-flaky-agent.md`.
- Evidence (test output, issue text) is redacted before it reaches the model: tokens, cookies, auth headers, passwords.
- The model has read, search and edit tools on the checkout only. A shell, web or MCP tool is blocking.
- The guard and the repeated runs decide whether a fix is good, never the model.
- Generated test code is imported, collected and run only in the throwaway test container, never beside the Claude credential or a write token. Anything else is blocking.
- A diagnosis comes with the observations it rests on, and `unknown` is a valid one.

## Evals and determinism
- E2E tests use the fake LLM with scripted responses, so they are deterministic and need no API key.
- Evals check tool choice and arguments against golden cases, report a score, and run nightly against the real model.
- A prompt or tool change that lowers the eval score needs an explanation in the PR.
- Eval cases never contain real personal data.
