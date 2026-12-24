# Simpler API tests: findings and plan

Status: steps 1 to 9 accepted by the owner on 2026-12-24; steps 10 and 11 are not planned. Based on `main` at `4cbeff4`.

**Replaced in part (2026-12-24):** the owner found the design of analysis 1 (`method.answer()`, the `operation` decorator, `Answer`) too complex to explain. What is built is simpler: every client method returns one `ApiResponse` with `status_code`, `headers`, `error`, `detail`, `fields` and `data` (ADR 0028, amendment). Read that part below as history.

Scope: the shared client (`tests/client`) and the 271 API tests that use it: 248 in `services/*/tests/api` and 23 in `tests/e2e/api`. The tests keep running over HTTP against the real running service.

In file references, `api/` is short for `services/api/tests/api/`.

## Summary

| You said | What I found |
|---|---|
| Different kinds of results, unclear when to use which | **True, and worse than two kinds.** A call can give back a model, a raw dict, an exception, a `ProbeAnswer` or a `CookieSession`. Sending a chat message has five methods. |
| Unclear how to test status, body and headers | **True.** On a successful typed call a test cannot see the status or the headers at all. |
| Endpoints hard-coded in tests | **Mostly not the case.** No test spells a fleet API path to call it. A few tests do build a request by hand from a route constant and a JSON dict. |
| Tests are long | **True for a few.** The median body is 7 lines. 22 of 271 are over 20 lines. What makes the short ones hard to read is the setup around them. |
| Too many tiny classes | **True in `tests/e2e/api` and in the client.** The service tests have no test classes at all, only a few helper classes. |

My recommendation:

1. **Every client method can be called in two ways.** `drones.send(...)` gives the model. `drones.send.answer(...)` gives the HTTP answer: status, headers, body. All the other result types go away.
2. **One shared set of setup helpers**, grouped into small parts that `skyhaul` holds, in place of the copies in each file.
3. *Not planned (step 10):* test classes in `tests/e2e/api` only where they share expensive setup.

Expect fewer concepts more than fewer lines. I estimate 500 to 700 lines less out of 8,209.

---

## Analysis 1: calling the API

### What a call gives back today

| Result | When you get it | Example |
|---|---|---|
| Pydantic model | most domain methods, on success | `api.drones.send(...)` → `Command` |
| Raw `dict` | some copilot methods | `say`, `confirm_answer` (`tests/client/domains/copilot.py:53,96`) |
| `ApiError`, read through `refused(...)` | a 4xx answer | 117 uses |
| `ServerError`, read through `pytest.raises` | a 5xx answer | 8 uses |
| `ProbeAnswer` | `api.call`, `edge.*`, `simulator.attempt`, copilot `ask`, `send_raw`, `ask_to_confirm` ... | `tests/client/transport.py:90` |
| `CookieSession`, `KeptSession` | sign-in methods that keep cookies | `tests/client/domains/auth.py:17,26` |

The first and third rows are a good design: setup code gets a typed object, and a wrong status fails at once with a clear message. The problem is everything added beside them.

**1. One endpoint, many methods.** Each result type needed its own method:

| Endpoint | Ways to call it |
|---|---|
| Send a chat message | `propose`, `say`, `ask`, `send_raw`, `edge.chat_message` |
| Confirm a proposal | `confirm`, `confirm_answer`, `ask_to_confirm` |
| Sign in | `login`, `login_keeping_session`, `sign_in_with_cookies` |

`ask` and `say` send the same request. Nothing in the names says that one raises on a 403 and the other does not.

**2. The HTTP answer is hidden.** `send` checks for 202 inside the client (`expect=202`), so the test never shows it. `ProbeAnswer` has the status, but no body and only two headers. The same error code is `.code` on `ApiError` and `.error` on `ProbeAnswer`.

**3. This makes tests longer.** In the isolation walk, `every()` (`api/test_namespace_isolation.py:153`) requests every page twice: once as a probe to search the raw body, once as a model to read the items.

**4. An expected 503 is awkward.** `refused` rejects any 5xx, so eight places use `pytest.raises(ServerError)`, and five of them repeat the comment "The one 5xx a test expects".

**5. Special cases in methods.** `sandbox.current()` turns a 404 into `None`, so test after test needs `assert current is not None`. `missions.remove()` accepts a 404 unless told `missing_ok=False`.

### Are endpoints hard-coded?

| Where | What | Verdict |
|---|---|---|
| Fleet API calls | none; routes are generated from the OpenAPI spec | good, keep |
| `missions/test_missions.py:198-205`, `sandboxes/test_races.py:44` | route constant plus a hand-written JSON body, only to get the status | fix: use the domain method |
| `edge/test_errors.py`, `sandboxes/test_visitors.py:127`, `test_permissions.py`, the isolation walk | route constants, for broken bodies or a walk over all routes | keep: this is the subject of the test |
| `services/copilot/tests/api/conftest.py:106-125` | `/control/...` paths of the fake model | fine: in one helper, not in tests |
| `services/copilot/tests/api/test_access.py:34,54,72,103` | `"auth/me"`, `"sandbox"` | fine: what copilot calls on the fleet is what is being checked |

There is one gap. The guard that forbids written paths scans only `tests/` and `tools/` (`tests/infra_tests/test_routes.py:129`), not `services/*/tests/api`.

### Recommendation: one method, two ways to call it

```python
sent = dispatcher.api.drones.send(drone_id, "ARM")  # a Command; any refusal raises
answer = dispatcher.api.drones.send.answer(drone_id, "ARM")  # the HTTP answer, whatever it is

assert answer.status == 202
assert answer.headers["x-request-id"] == answer.body.correlation_id
assert answer.body.type == "ARM"  # the same typed Command
```

The whole rule for a test author:

| I am testing | I write |
|---|---|
| what the system did | `api.drones.send(...)` |
| that it refuses | `with refused(403, "forbidden"):` |
| the HTTP answer itself | `api.drones.send.answer(...)`, then `.status`, `.headers`, `.body`, `.error` |

`api.call(ROUTE, ...)` stays as the one low-level door, for a body no method can send (broken JSON) and for tests that walk every route. It returns the same `Answer`.

**How it works.** Each domain method is written once and describes the request. A small decorator, about 40 lines, adds the two ways to call it:

```python
@operation
def get(self, mission_id: str) -> Request[Mission]:
    return Request(GET_MISSION, read=Mission.model_validate, params={"mission_id": mission_id})
```

- **`read`** turns the JSON into the result. It covers the methods that unwrap an answer (`missions.create`), build a tuple (`list`) or return `None` for an empty one (`sandbox.stop`).
- **`success`** is a set of statuses, `{200}` unless given: `sandbox.stop` has `{202, 204}`, `readiness` has `{200, 503}`.
- **`.body` raises `ApiError` on any other status**, so its type is never "maybe nothing".
- **Secret headers** are a separate argument that takes only `Secret` values. Copilot's `say` passes its edge secret as a plain header today; that ends.

I tried this shape in a throwaway file on methods like `create`, `list` and `stop`: it runs, and `mypy --strict` keeps the argument and return types for both calls. It has not been tried on the real client.

**Secrets stay safe.** pytest prints the values in a failed `assert`, so hiding them in `Answer`'s own text is not enough. The rules of today's `ApiError` carry over: `.headers` never holds `set-cookie` or `authorization`, and its other values are redacted. Cookies are available only by name or as a `Secret`. The body of a refusal is not available as text, only `.error`, `.fields` and `.mentions(...)`, because its messages can quote the input. `Answer` never prints its body. A test that looks for leaked text asks `answer.mentions(text)`, so a failure shows only yes or no.

Also change:

- **`refused(503, "command_not_sent")` is allowed** when the test names both the status and the code. A 500 is still never accepted. The contract documents 503 on seven operations and 500 on none.
- **`sandbox.current()` returns a sandbox or raises.** "There is none" becomes `with refused(404):`.
- **The client registers tokens with the redactor itself**, not the tests (about 20 calls today in the fleet API tests).
- **Remove shape checks the client already does.** Since #393 every fleet and copilot answer is checked against the contract. `extra="forbid"` on nine models, `BODY_FIELDS` (`auth/test_sessions.py:39`, `sandboxes/test_visitors.py:39`) and `REQUIRED`/`ALLOWED` (`edge/test_errors.py:28`) repeat it. The simulator's control API is not covered by that check, so its shape checks stay.

### Alternatives

| Option | For | Against |
|---|---|---|
| Keep today's design and document it | no work | five ways to send a message stay; success status stays hidden |
| **Every call returns an `Answer`; use `.body` for the model** | truly one kind of result; no decorator | about 400 call sites change, UI tests included; `.body` on every setup line; a forgotten check passes silently |
| Models from methods, `api.call(ROUTE, body={...})` for HTTP | smallest client change | puts request bodies back in the tests, which you do not want |
| `api.last_answer` after a call | tiny | hidden state; wrong when two threads call |
| **`method()` and `method.answer()`** (recommended) | one method per endpoint; existing model calls do not change; you see at the call which one you get | the decorator is clever code, though in one place |

The second option is the serious rival. I prefer the last one because most calls are setup, and setup should be short and fail loudly.

---

## Analysis 2: shorter, simpler tests

### What makes them hard to read

**1. Setup is copied, not shared.**

| Copied | Where |
|---|---|
| Insert a drone row | 6 files: alerts, commands, missions, conditional launch, fleet, logbook |
| Read the audit log | a query written out in 10 files; `_last_audit_id` and `_audit_since` exist twice |
| Start a sandbox and wait for it | `_running` in `test_sandboxes.py:64` and `test_faults.py:42` |
| Run calls at the same moment | 4 hand-made versions with a barrier and threads |

**2. Lines that say nothing about the test.**

- `skyhaul = skyhaul_with_sandboxes`: 21 times.
- `if TYPE_CHECKING:` to import the fixture's type: 17 files.
- `Callable[[Config], AbstractContextManager[Skyhaul]]` and similar: 21 times.
- `adult_notice_accepted=True`: 57 times in the copilot tests. `copilot.as_(copilot.visitor())`: 41 times.
- "Moved from the integration folder in phase 4": 14 file headers. That is history, and git has it.

**3. Some tests prove several things.** 102 of 271 test names contain "and". The longest body (41 lines, 13 asserts) is `test_a_visit_is_a_passwordless_visitor_user_with_a_two_hour_session` (`sandboxes/test_visitors.py:62`). It covers the answer, the cookies, the stored user, the audit entry, ending an older session and a refresh.

**4. The fixture file is big.** `api/conftest.py` has 624 lines, and its `Skyhaul` class has 20 methods.

### Where shared setup lives

`skyhaul` only holds parts. Each part is a small class in its own file and has its own methods, so `skyhaul` does not grow. A part that would replace nothing is not created.

| Part | Methods | Replaces |
|---|---|---|
| `skyhaul.drones` | `add()`, `set_live_state()` | 6 copied drone helpers |
| `skyhaul.commands` | `add()` | command rows inserted by hand |
| `skyhaul.missions` | `add()` | mission rows inserted by hand |
| `skyhaul.sandboxes` | `add()`, `start_running()`, `settle()` | 2 copies of `_running` |
| `skyhaul.users` | `new(role)`, `new_visitor()` | `skyhaul.actor(role)`, `skyhaul.visitor()` |
| `skyhaul.audit` | `entries(...)` | audit queries written out in 10 files |

A part prepares data or reads it, directly. What a user does still goes over HTTP through `.api`. `users.new(role)` makes a new user on every call, as `actor(role)` does today.

**Fixtures live as close as possible to the tests that use them.**

| Who uses it | Where it goes |
|---|---|
| One test file | that file (`skyhaul_with_sweep`, `skyhaul_on_script`) |
| Several files in one folder | that folder's `conftest.py` (today only `sandboxes/`: `sandbox_config`) |
| Several folders | `api/conftest.py` (`skyhaul`, `skyhaul_on`, `broker`, `skyhaul_with_clock`) |

An inner `conftest.py` never redefines a fixture of an outer one. Helpers are not fixtures: they are methods of a part.

### What to change

**Simplify or merge**

| What | Change |
|---|---|
| `skyhaul` and `skyhaul_with_sandboxes` | One `skyhaul`, with sandboxes on, as the public demo runs. The one test that needs them off (`test_permissions.py`, last test) asks for that. |
| `skyhaul_on(config)` | Returns the app directly and cleans up by itself, as `copilot_with` already does. No `with`, no extra indentation. |
| `api/conftest.py` | Split into plain modules under `support/` (serving, broker, the parts below). Tests import the types normally, so `TYPE_CHECKING` goes. |
| Six drone helpers, `Rows` and `Seeded` (`logbook/test_logbook.py:54,62`) | `skyhaul.drones.add()`, `skyhaul.commands.add()`, `skyhaul.missions.add()` |
| Audit helpers | `skyhaul.audit.entries(action=..., actor=..., target=...)` |
| Four thread setups | `at_once(call, call)`, which returns the answers |
| `Options` (copilot conftest) | Keyword arguments: `copilot_with(gemini_limits=(1, 300))` |
| `Scripted` (`api/conftest.py:453`) | Used by one test: return the pair |
| `VisitorSession` and `Account` | One class. Both are "a user, their api, their token". |
| `FakeSiteverify` (`test_sandboxes.py`) | Move beside the other fakes in `seam_fakes` |
| `Page`, `every`, `filtered_to_b` (isolation walk) | *Not planned (step 11).* One request per page once an `Answer` has both the body and `mentions` |
| `PendingFlight`, `TwoSessions` (`tests/e2e/api`) | *Not planned (step 10).* Each wraps one fixture's result: use a helper or two lines in the test |

**Test classes in `tests/e2e/api` (not planned, step 10).** A rule requires every test there to be in a class. Of the nine classes, only four share class-level setup: `TestCommands`, `TestRegisteredDrone`, `TestMissionFlights`, `TestSignOut`. The other five only add `self` and indentation, and two of them hold a single test and need an entry in an exceptions list (`test_test_code_boundaries.py:190`). Make them plain functions. The UI suites keep their rule.

**Remove: already proven elsewhere**

| Test | Proven by |
|---|---|
| `api/test_the_layer.py` (2 tests) | `auth/test_auth.py`; every test that signs in |
| `test_an_unauthenticated_caller_is_401`, `test_every_role_but_admin_is_refused_with_403` (`logbook/test_logbook.py:138,145`; 8 cases) | the permission matrix, which walks every route and role |
| The 403 half of `test_only_the_admin_lists_and_deletes_feedback` (`feedback/test_feedback.py:155`), and its three roles | the permission matrix; keep one list-and-delete test |
| `TestCommands`, `TestRegisteredDrone` (E2E, 4 tests) | the API layer, once `commands/test_commands.py:54` also checks the audit entry's request id; your decision, see question 5 |

**Looks excessive, but keep**

| What | Why |
|---|---|
| The isolation walk (509 lines, one test) | It proves no user reaches another's data on any route, and fails when a new route has no entry. Make it shorter, not weaker. |
| The role loop in `fleet/test_drones.py:113` | It reads real telemetry as a dispatcher and an admin. The matrix checks only that they are not refused. |
| The permission matrix | One test replaces hundreds, and its expected answers come from the spec. |
| `BrokerListener` and the `_fence` helpers | They prove that something did *not* happen, without sleeping. |
| `test_health.py` starting its own three containers | It stops them one by one. |
| The race tests | Each guards a real double-write. Only their setup shrinks. |
| `FakeFleet`, `FakeModel` | They let copilot be tested alone. |
| One-method client classes (`AuditApi`, `CommandsApi`) | About ten lines each, and they keep `api.<domain>.<verb>` true everywhere. |
| `Actor` | UI tests extend it with a browser. |
| `Visit` (`tests/e2e/api/test_visitors.py`) | Three tests use it, and the names help. |

---

## Before and after

The "after" code is a sketch: it uses helpers from this plan and has not been run.

### 1. Testing the status: concurrent launches (`missions/test_missions.py:194`)

```python
# before
dispatcher = skyhaul.actor(Role.DISPATCHER)
body = {"drone_id": _drone(skyhaul), "waypoints": [waypoint(30).model_dump()], "start": True}
barrier = threading.Barrier(5)
statuses: list[int] = []


def launch() -> None:
    barrier.wait()
    statuses.append(dispatcher.api.call(routes.CREATE_MISSION, body=body).status)


threads = [threading.Thread(target=launch) for _ in range(5)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join(30)
assert sorted(statuses) == [201, 409, 409, 409, 409]
```

```python
# after
missions = skyhaul.users.new(Role.DISPATCHER).api.missions
drone_id = skyhaul.drones.add().id


def launch() -> Answer[Mission]:
    return missions.create.answer(drone_id, [waypoint(30)], start=True)


answers = at_once(*[launch] * 5)

assert sorted(answer.status for answer in answers) == [201, 409, 409, 409, 409]
```

### 2. An expected 503 (`sandboxes/test_sandboxes.py:215`)

```python
# before
# The one 5xx a test expects: ``refused`` never accepts one, so the error is read here.
with pytest.raises(ServerError) as full:
    visitor.api.sandbox.start(drone_count=5)  # 41

assert (full.value.status, full.value.code) == (503, "sandbox_capacity")
```

```python
# after
with refused(503, "sandbox_capacity"):
    visitor.api.sandbox.start(drone_count=5)  # 41
```

### 3. Setup that hides the test (`sandboxes/test_sandboxes.py:283`, 38 lines)

```python
# before: 25 lines insert a drone, a command and a mission, then
(drone_id,) = _running(skyhaul, visitor.api).drone_ids
with refused(409, "idempotency_key_reused") as command:
    visitor.api.drones.send(drone_id, "LAND", idempotency_key=key)
...
```

```python
# after: the whole test
visitor = skyhaul.users.new_visitor()
earlier = skyhaul.sandboxes.add(visitor.user.id, S.FAILED).namespace
leftover = skyhaul.drones.add(namespace=earlier).id
skyhaul.commands.add(leftover, by=visitor, idempotency_key="reused")
skyhaul.missions.add(leftover, by=visitor, idempotency_key="reused")
drone_id = skyhaul.sandboxes.start_running(visitor).drone_ids[0]

with refused(409, "idempotency_key_reused") as command:
    visitor.api.drones.send(drone_id, "LAND", idempotency_key="reused")
with refused(409, "idempotency_key_reused") as mission:
    visitor.api.missions.create(drone_id, ROUTE, start=False, idempotency_key="reused")

assert earlier not in f"{command.value} {mission.value}"
```

### 4. Copilot (`test_model_failures.py`, `test_access.py`)

```python
# before
reply = copilot.as_(copilot.visitor()).say(COUNT, adult_notice_accepted=True)
assert reply["text"] == "I can't help with that."

answer = copilot.as_(visitor).ask("hello")
assert (answer.status, answer.error) == (403, "sandbox_required")
```

```python
# after: ask_model is a message sent with the adult notice accepted
reply = copilot.visitor().chat.ask_model(COUNT)
assert reply.text == "I can't help with that."

with refused(403, "sandbox_required"):
    visitor.chat.say("hello")
```

### 5. One long test becomes four (`sandboxes/test_visitors.py:62`)

- `test_a_visit_starts_a_two_hour_session` (answer and cookies)
- `test_a_visitor_is_stored_without_a_password_and_audited`
- `test_starting_a_visit_ends_the_session_the_browser_held`
- `test_a_visit_can_be_refreshed`

Every assertion is kept, except the field list the contract check already covers. A failure then names what broke.

---

## Refactor plan

Each step is one PR, keeps every suite green and updates the skills it affects. You can stop after any step. Sizes are rough changed lines: S under 200, M 200 to 600.

| # | PR | Size | Risk | Improves |
|---|---|---|---|---|
| 1 | Client: add `operation` and `Answer`; convert the fleet domains. Existing tests do not change. Rewrite the two guards in `test_routes.py` to read `Request(...)`, or they would pass without checking anything. Extend the path guard to `services/*/tests/api`, allowing the two existing `/api/v1` literals (`test_permissions.py:30`, copilot `conftest.py:182`). | M | Medium: every test uses the client. The framework's own tests and all suites cover it. | Status, headers and body become testable |
| 2 | Move copilot, simulator, `edge` and `api.call` to `Answer`; delete `ProbeAnswer` and the duplicate methods. Also touches the framework's own tests. | M | Medium: it rewrites the permission matrix, the isolation walk and the leak checks. Plant a leak and a wrong role, and see them fail. | One method per endpoint |
| 3 | Sign-in: one method each for login, visit and refresh; the client registers secrets | M | Medium: secrets. Needs the security review. | Shorter auth and visitor tests |
| 4 | `refused(503, code)`, `sandbox.current()`, drop repeated shape checks | S | Low | Fewer special cases |
| 5 | Split `api/conftest.py` into `support/` parts and place each fixture by the rule above; `skyhaul.users`; one `skyhaul` with sandboxes on; `skyhaul_on` without `with` | M | **Highest:** changes the app most tests run on. Do it alone, with a stress run. One test (`test_sandboxes.py:465`) runs two apps in turn and must stop the first one itself. | Removes most boilerplate |
| 6 | Fill the parts (`add`, `audit.entries`, `start_running`) and `at_once`; delete the copies | M | Low | Short setup |
| 7 | Remove the tests proven elsewhere | S | Low: break the rule on purpose first and see the other test fail | Less to read and run |
| 8 | Split the tests over 20 lines, where they prove several things | M, two PRs | Low: list each assertion before and after | One reason to fail per test |
| 9 | Copilot tests: `visitor.chat`, `ask_model`, keyword options, one reply model | M | Low: mechanical | Removes the biggest repetition |
| ~~10~~ | *Not planned.* `tests/e2e/api`: plain functions where nothing is shared; update the rule and its guard | S | Low: test ids change, so flaky history restarts for them | No empty classes |
| ~~11~~ | *Not planned.* Shorten the isolation walk | S | Medium: security test. Plant a leak and see it fail. | One request per page |

Steps 1, 2, 5 and 6 bring most of the benefit. If you want only a small part, do 4, 6 and 7: they need no new client design.

## Earlier decisions this changes

| Decision | Where | Change |
|---|---|---|
| "A method whose caller needs a response header returns a small typed result" | `test-architecture.md:54`, `e2e-tests` skill | `.answer()` replaces those special results. This rule is how the extra types grew. |
| "A 5xx is never a refusal" | `e2e-tests` skill, `tests/client/refusal.py` | A 503 named with its code is accepted; a 500 never is |

[ADR 0028](../adr/0028-shared-test-client.md) itself holds: one client, its own package, the same for every layer. Step 1 adds an amendment to it.

## Questions for you

Question 5 does not block the other steps. Choosing steps 1 to 9 answers 1, 2 and 3 (yes to each recommendation), 4 (the class rule stays) and 6. Question 5 is still open: until it is answered, step 7 leaves `TestCommands` and `TestRegisteredDrone` alone.

1. **`.answer()`, or an `Answer` from every call?** I recommend `.answer()`. The other is more uniform, but changes about 400 calls and lengthens setup.
2. **May `refused` accept a 503 when the test names its code?** I recommend yes.
3. **Sandboxes on by default in the API layer?** I recommend yes. Every limit tied to that switch concerns visitors and sandboxes, so I expect no other change, but only step 5's run can prove it.
4. **Drop the class rule for `tests/e2e/api`?** I recommend yes, and keep it for the UI.
5. **Delete `TestCommands` and `TestRegisteredDrone` from E2E?** I recommend yes, after one assertion moves down: only E2E checks today that a command's audit entry has its request id. The API layer proves the rest, and the other E2E tests send commands and register drones on the deployed stack. What we would lose is reading those rows back on that stack.
6. **How far do you want to go?** Answered: steps 1 to 9.
