---
name: api-tests
description: How to write the API-layer tests (services/*/tests/api) and the fixtures and parts under them - who acts, where test data and database access go, and what a test should look like. Use whenever you write, change or review an API-layer test, a fixture of one, or anything in services/api/tests/api_environment.
---

# API-layer tests

An API-layer test sends real HTTP requests to one running service. It should be short enough to explain in a minute. Whether a check belongs here at all: the `choosing-tests` skill. The shared client (routes, `ApiResponse`, contract checks): the `e2e-tests` skill, "The API client and the API layer".

## What a test looks like

```python
def test_a_planned_mission_can_be_cancelled(skyhaul: Skyhaul, drone_id: str) -> None:
    dispatcher = skyhaul.dispatcher
    mission = _planned_mission(dispatcher.api, drone_id)

    response = dispatcher.api.missions.cancel(mission.id)

    assert response.status_code == HTTPStatus.OK
    assert response.data.state is MissionState.CANCELLED
    assert _command_types(dispatcher.api, drone_id) == []
```

Prepare, act, check, with a blank line between them. The name says what is proven.

## What `skyhaul` holds

`skyhaul` is the running system as one test sees it. It gives people, test data and a way to look inside. It is in `services/api/tests/api_environment`.

| | What it is for |
|---|---|
| `skyhaul.admin`, `.dispatcher`, `.viewer` | A signed-in person: `.api` sends requests, `.user` is who they are, `.token` is their session |
| `skyhaul.new_actor(role)` | Another person: a second user of a role, or a role from `parametrize` |
| `skyhaul.new_visitor()`, `.anonymous_api` | A visitor without a password; the API with nobody signed in |
| `skyhaul.seed` | Test data: `add_drone()`, `add_user(role)`, `add_sandbox(owner_id, state)` |
| `skyhaul.db`, `skyhaul.redis` | What is stored, when the API does not show it |
| `skyhaul.events` | Live events: `listen`, `publish`, `refusal` |

Some tests need a special app. Each has a fixture of its own, and only there does the extra part exist, so mypy finds a wrong use:

- `skyhaul_with_sandboxes` has `.sandboxes`; `skyhaul_with_clock` has `.clock`.
- `skyhaul_on(config)` and `skyhaul_with_sandboxes_on(**settings)` start an app with other settings, in a `with` block.

## Rules

1. **`skyhaul` only holds people and parts.** SQL, Redis and HTTP code goes into the part it belongs to. Otherwise the class grows until nobody can say what it does.
2. **A person is always an `Actor`.** Requests always read `dispatcher.api.missions...`, here and in E2E.
3. **Take the people on the first line of the test:** `dispatcher = skyhaul.dispatcher`. The first use creates the user and signs in. Later in the test, that login could end up in a log, a count or a moved clock.
4. **Check through the API first.** Use `skyhaul.db` only for what no endpoint shows, such as a password hash. SQL stays in a helper with a name, not in the test.
5. **Plain values stay fixtures**, such as `drone_id`. So does `broker`, which few tests need.

**Where a new helper goes:** in the test file while one file uses it. When a second file needs it, it moves to the part it belongs to, never onto `skyhaul` itself. Name it after what it does or returns: `_planned_mission`, not `_plan`.

**For now:** the fixtures `admin`, `dispatcher`, `viewer` and `anonymous` are the old style. New tests do not use them.

## Copilot and the simulator

Their API tests (`services/copilot/tests/api`, `services/drone_sim/tests/api`) have no staff and no database, so they have no `skyhaul`: each has its own small fixture. The test shape, rule 4 and the helper rule apply there too.
