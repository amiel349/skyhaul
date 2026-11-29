# End-to-end tests

Run from the repository root with Python 3.12. The E2E dependencies have a separate lock under `tests/`.

```sh
uv venv --python 3.12 tests/.venv
uv pip sync --python tests/.venv/bin/python tests/requirements.txt
tests/.venv/bin/playwright install chromium
tests/.venv/bin/python -m pytest tests/unit -n 2
```

For the live smoke test, start with an approved disposable stack, a seeded admin, the simulator test profile and the web UI proxying to that stack. Supply these environment variables to the runner.

| Variable | Value |
| --- | --- |
| SKYHAUL_E2E_API_URL | Fleet API origin, without the version prefix |
| SKYHAUL_E2E_WEB_URL | Browser-facing web origin |
| SKYHAUL_E2E_SIM_URL | Simulator control origin |
| DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD | Bootstrap admin credentials |
| SIM_CONTROL_TOKEN | That simulator's control token |

```sh
tests/.venv/bin/python -m pytest tests/ui -q
tests/.venv/bin/python -m pytest tests/ui -n 2 --dist each -q
```

The second invocation runs the same journey on both workers to check isolation. Each worker logs in the admin and one fresh dispatcher once. Each attempt opens a page, refreshes its session and gets a fresh simulator namespace. Budget both invocations and any diagnostic rerun against the stack's shared login and refresh limits.

To demonstrate that the smoke test detects a stationary drone, temporarily omit the GOTO action in the test body. The home-latitude assertion must pass and the target-latitude assertion must fail. Restore the action and rerun on a fresh attempt.
