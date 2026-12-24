# Simpler Playwright tests: findings and plan

Status: proposed · 2026-12-24 · based on `main` at `4cbeff4`. Nothing here is built yet.

Scope: the 15 browser tests in `tests/e2e/ui` and the page objects and fixtures under them. The companion plan for the API tests is PR #398 (`api-test-simplification.md`).

## Summary

The base is good: page objects, setup through the API, no sleeps, and tests that check both the page and the server. Three things make the tests hard to read:

1. **You must learn the framework before you can read a test**: `skyhaul.dispatcher.ui.fleet.open()`, then `row.locators.flight_state`.
2. **A few tests prove too much.** The median body is 12 lines, but 4 of 15 are over 20, and the longest has 31.
3. **Some browser tests check databases**, which a test without a browser can do.

**Should every role be a Skyhaul facade? Half yes.** Make the person the start of the test: `dispatcher.ui`, `dispatcher.api`. But do not put drones, databases and the simulator inside each role, because no role owns them.

---

## The roles question

Today:

```python
def test_...(self, skyhaul: UiSkyhaul) -> None:
    dispatcher = skyhaul.dispatcher
    fleet_page = dispatcher.ui.fleet.open()
```

You are right that this is backwards. The line `dispatcher = skyhaul.dispatcher` appears in 6 of the 15 tests. `skyhaul.ui` and `skyhaul.api` are worse: they silently mean *the admin's*, and nothing at the call says so.

| Option | A test reads | For | Against |
|---|---|---|---|
| A. As today | `skyhaul.dispatcher.ui` | no work | alias lines; hidden admin |
| B. Every role is a full facade | `dispatcher.ui`, `dispatcher.drones`, `dispatcher.db` | one object per test | see below |
| **C. Roles are fixtures; `skyhaul` keeps the world** (recommended) | `dispatcher.ui`, `skyhaul.drones` | you see who acts and what is only test setup | two fixtures in most tests |

Why not B:

- **It says things that are not true.** `viewer.drones.launch()` reads as if a viewer may launch a drone. It is the test, with admin rights, preparing data.
- **Tests with two people become unclear.** With a dispatcher and an admin colleague, are `dispatcher.drones` and `admin.drones` the same? They must be, so the name misleads.
- **A visitor deliberately has no simulator access.** A full facade per role would need an exception there.

With C, the signature tells you who takes part:

```python
def test_removed_alert_disappears_from_a_colleagues_open_page(
    self, skyhaul: Skyhaul, dispatcher: UiActor, admin: UiActor
) -> None:
```

| Fixture | What it is |
|---|---|
| `dispatcher`, `admin`, `viewer` | The shared user of that role: `.ui`, `.api`, `.user`. Signs in only if the test asks for it; the tab opens on the first `.ui`. |
| `visitor` | A new visitor for each test |
| `people` | The rarer cases: `people.new(role)`, `people.sign_in(account)`, `people.new_visitor()` for a second visitor, `people.signed_out_ui()` |
| `skyhaul` | The world, owned by nobody: `drones`, `sim`, `events`, `missions`, `db` |

`skyhaul.ui`, `skyhaul.api`, `skyhaul.dispatcher` and the like are removed, so there is one way to do it. `skyhaul` then needs no browser, and the `UiSkyhaul` subclass goes away.

**Clean-up order.** Today `skyhaul` stops the visitors' simulations before their tabs close. That job moves to `people`, which depends on the browser fixture; `visitor` and the role fixtures come from `people`. So visitors still stop first, then tabs close, then the test's data is removed.

**No browser in an API test.** This stays a type error: `dispatcher` is a `UiActor` in the UI suites and a plain `Actor`, without `.ui`, everywhere else.

This changes [ADR 0021](../adr/0021-e2e-framework.md) twice. Decision 8 rejected "a fixture per role" without giving a reason; the rest of it stays (no base class per role). Decision 20 names `UiSkyhaul`, and needs the new wording above. I tried the fixture order in a throwaway file: only a used role opens a tab, and tabs close before the test's data is removed. It was not tried on the real framework.

The API layer is not part of this. There, `skyhaul.actor(role)` makes a new user on every call, and tests may disable that user. The E2E `dispatcher` is shared and must never be changed, so the same name would mislead.

---

## Other findings

**1. `.locators.` appears 44 times in 15 tests.** Every page object has a second class that holds its locators: 29 of the 59 classes. A reader sees `detail.state.locators.text` where `detail.state` would do. The rule has a good purpose (tests never build a locator), but it does not need a second class.

**2. States are checked through an HTML attribute.** `to_have_attribute("data-state", "ACKED")` appears 11 times. It is the right thing to check, but it should read as `expect_state(command.status, "ACKED")`.

**3. Four tests are over 20 lines, and three of them prove several things.**

| Test | Lines | What it proves |
|---|---|---|
| `test_commands.py:42` go-to | 31 | the form, the flight, three stored commands and their order, the "Arrived" note, the notification bell |
| `test_commands.py:77` marker | 25 | one thing, but with a lot of measuring in view |
| `test_visitor_simulation.py:101` restart | 24 | a new fleet replaces the old one, *and* live updates reach the new drone |
| `test_visitor_simulation.py:138` stop | 21 | what the page shows, *and* what is left in Postgres and Redis |

**4. Browser tests read the databases.** The stop and restart tests count rows and Redis keys, and the delete test reads a mission row (`test_missions.py:128`).

**5. Waiting is spelled out in the test.** `wait_for_flight(lambda: ..., lambda ...: ..., description=...)` is used twice in `test_commands.py`, with a private helper above it.

**6. Fixtures return tuples that are unpacked by position**, such as `visitor, page, drone_id, message = chat_flight`. `chat_flight.drone_id` is easier to follow. Two fixtures also sit in the middle of `TestMissions`, between the tests.

**7. Names are long:** a median of 63 characters.

**8. One test clicks a locator directly** (`test_commands.py:74`), which the skill's own rules forbid.

---

## Before and after

Sketches: not run.

### Alerts (`test_alerts.py:31`)

```python
# before
courier = skyhaul.drones.fake()
alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
dispatcher = skyhaul.dispatcher
alerts_page = dispatcher.ui.alerts.open()
colleague_alerts = skyhaul.ui.fleet.open().alerts
alerts_page.filter_by_drone(courier.id)
expect(colleague_alerts.row(alert.id).locators.root).to_be_visible()
expect(alerts_page.table.locators.rows).to_have_count(1)

alerts_page.remove_filtered()

expect(alerts_page.table.locators.rows).to_have_count(0)
expect(colleague_alerts.locators.row(alert.id)).to_have_count(0)  # pushed: no reload
assert dispatcher.api.alerts.list(drone_id=courier.id) == ()
```

```python
# after
drone = skyhaul.drones.fake()
alert = skyhaul.drones.raise_alert(drone, "GEOFENCE_BREACH")
colleague_alerts = admin.ui.fleet.open().alerts
expect(colleague_alerts.row(alert.id).root).to_be_visible()
alerts_page = dispatcher.ui.alerts.open()
alerts_page.filter_by_drone(drone.id)
expect(alerts_page.table.rows).to_have_count(1)

alerts_page.remove_filtered()

expect(alerts_page.table.rows).to_have_count(0)
expect(colleague_alerts.row(alert.id).root).to_have_count(0)  # pushed: no reload
assert dispatcher.api.alerts.list(drone_id=drone.id) == ()
```

For this, `row()` must stop unfolding the tray as a side effect; opening the tray becomes part of opening the page or its own step.

### Go-to (`test_commands.py:42`, 31 lines)

```python
# after
drone = skyhaul.drones.launch()
target = north_of(drone.home, metres=110)
fleet_page = dispatcher.ui.fleet.open()
row = fleet_page.fleet_list.row(drone.id)
row.select()
expect_state(row.flight_state, "LANDED")

fleet_page.command_form.go_to(target, altitude_m=8)

expect_state(fleet_page.command_log.latest.status, "ACKED")
skyhaul.drones.wait_until_hovering_at(drone, target)
expect_state(row.flight_state, "HOVERING")
expect(row.outcome).to_have_text(re.compile(r"^Arrived"))
```

The three commands, their order and their shared id are already proven by `services/api/tests/api/commands/test_commands.py:98`. Who requested them is not, so that check is added there first. The notification bell gets an arrival case in `web/src/components/FlightNotifications.test.ts`, which has none today.

---

## What to keep

| What | Why |
|---|---|
| Page objects split into pages, panels and widgets | Each matches a part of the screen |
| Checking the page *and* the server | A page that only looks right cannot pass |
| Fake drones where flight does not matter | Fast and exact |
| Test classes in the UI suites | You chose to keep this rule |
| `UiActor` | It becomes the main thing a test uses |
| The marker test | The only proof that the map moves. Hide the measuring, keep the test. |
| The long comment in the restart test | It explains why the check proves a live update; move it to the helper |

## Refactor plan

One PR each, every suite green. S is under 200 changed lines, M is 200 to 600.

| # | PR | Size | Risk | Improves |
|---|---|---|---|---|
| U1 | Role fixtures and `people`; move both E2E suites, `tests/canary` and the framework's own tests; add a lifecycle test for a visitor made only through `people`; remove `UiSkyhaul`; amend ADR 0021 and the skill | M | Medium: sign-in and clean-up order. The browser lifecycle tests cover it. | Tests start with the person |
| U2 | Move locators onto the page objects; add `expect_state`; change the guard so that tests still cannot build or click a locator | M | Low: mechanical | Removes 29 classes and `.locators.` |
| U3 | Helpers that name a step: `go_to`, `wait_until_hovering_at`, `north_of`, `open_notifications` | S | Low | Shorter flight tests |
| U4 | Move the database checks to tests without a browser, adding what is missing there first | S | Medium: a check could get lost on the way | Browser tests check what a user sees |
| U5 | Split the restart test, trim the go-to test, use named fields, shorter names | S | Low. The split starts one more simulation, so the suite gets a little slower. | One reason to fail per test |

**What U4 must add before it removes anything:**

- Stop: the API test (`sandboxes/test_sandboxes.py:176`) checks drones, commands and live state, but not missions and alerts. Add those two.
- Stop and restart, issue #149 (late telemetry bringing a stopped drone back): nothing to add. Two integration tests already prove the two halves: `test_state_still_queued_when_a_sandbox_stops_does_not_come_back` (ingestor, `test_ingestor.py:213`) and `test_a_stop_marks_the_namespace_before_it_looks_for_the_drone_state` (API, `test_sandbox_reaper.py:247`). What we give up is seeing both halves together on the deployed stack.
- Delete: the API test (`missions/test_missions.py:295`) checks the 404s and the audit entry, but not that the row is still stored.

**Order with the API plan:** independent, but do not run U1 and API step 2 at the same time: both change the E2E framework.

## Questions for you

1. **Option C for the roles?** I recommend yes: roles as fixtures, and `skyhaul` for the world.
2. **May the separate `Locators` classes go?** I recommend yes. It changes rule 1 of the `e2e-tests` skill.
3. **All five steps?** I recommend yes. If you want less, U1 and U2 give most of the readability.
