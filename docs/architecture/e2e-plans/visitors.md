# Visitor sandboxes

The visitor lifecycle (5a) runs. Visitor isolation (5b) is still planned in [issue #145](https://github.com/amiel349/skyhaul/issues/145). The stack is the one E2E stack with the sandboxes on and served by its own simulator ([design note](../m4-e2e.md#one-stack-per-run), [ADR 0021](../../adr/0021-e2e-framework.md) decision 19). Visitor tests need no serial group.

## A visitor's simulation, as four tests (5a)

One behaviour per test, so a failure at the start does not hide what comes after it. Each test has a visitor and a simulation of its own: the three that change theirs (a fault, a restart, a stop) share one fixture, `visit`, that opens the page and waits until the first fleet's patrol is ACTIVE. All are **UI · real simulator**, in a fresh passwordless, unrecorded context.

**Opening the page starts a five-drone simulation that patrols.** The app creates the visitor and the default fleet by itself. The page shows Running and 5 drones, the server agrees, and a drone's patrol becomes ACTIVE and its row shows a flight state. Not behind the fixture, so a broken start fails here and says so. This joins anonymous session creation, the sandbox manager, the simulator and the live fleet.
[test_opening_the_page_starts_a_five_drone_simulation_that_patrols](../../../tests/ui/test_visitor_simulation.py)

**A command after "Reject next command" is shown NACKED with INJECTED.** Wait for the patrol to be ACTIVE (its start commands are then taken, so the fault cannot be spent on one of them). Use the visitor's fault, then send a valid SET_SPEED from the page. The page and the server show NACKED and INJECTED for that command, with the visitor as sender. This covers the public fault endpoint through the simulator and back. A pre-authenticated visitor or a scripted NACK could pass with the public entry path broken.
[test_command_after_the_reject_next_fault_is_shown_nacked_with_the_injected_reason](../../../tests/ui/test_visitor_simulation.py)

**Restart with one drone replaces the fleet with a new live one.** A new namespace, a new drone with telemetry, the page showing 1 drone and the old drone's row gone. **Not proven here: that the browser's socket joined the new room.** The app also polls `GET /sandbox`, so the page can adopt the new run and reload its fleet over REST with a broken socket. Live delivery after a restart is the job of 5b, which requires an update for the new drone that only the socket delivers.
[test_restart_with_one_drone_replaces_the_fleet_with_a_new_live_one](../../../tests/ui/test_visitor_simulation.py)

**Stop ends the simulation and removes its rows.** Before the stop, named read-only queries show the simulation held its drones, a mission, commands and live state. After it reaches STOPPED they show zero drones, missions, commands and alerts for that namespace. The terminal sandbox row stays, in state STOPPED. **Redis keys are not asserted here:** telemetry that was queued before the simulator reset can still be written after the stop deleted the keys (the ingestor's registry cache, [issue #149](https://github.com/amiel349/skyhaul/issues/149)), so a check right after STOPPED would race the ingestor. That the stop deletes the drone-state and limiter keys is proven where nothing else writes, by `test_stop_is_idempotent_and_clears_the_simulator_redis_and_the_rows` in the API integration tests, which seeds a limiter key first. Not proven: that an alert existed before the stop, and the simulator's own inventory, which belongs to reset integration. The tests never wait for the idle expiry, and polling the visitor's API is no proof of inactivity ([issue #123](https://github.com/amiel349/skyhaul/issues/123)).
[test_stop_ends_the_simulation_and_removes_its_rows](../../../tests/ui/test_visitor_simulation.py)

## Two visitors see only their own live fleet (5b, planned)

**UI · two real sandbox fleets.** Open two independent visitor contexts and identify each run's drone IDs. Wait for a positive sighting and a live update in each context, then verify the other visitor's IDs are absent on both pages. Restart one run. Verify its new drone appears there and the untouched visitor keeps receiving its own updates without reload or foreign rows. This catches browser sessions or socket rooms crossing tenants. The route-by-route authorization matrix and synchronized start/stop races already have integration tests.

Use one fresh visitor per actor per attempt (`skyhaul.new_visitor()`, stopped at teardown on failure too). Only the manager creates or resets `sb` namespaces. Each visitor test starts five drones, and four of them can overlap on the four workers: up to 20 of the shared 40 slots, plus one more for a moment when a restart adds its one-drone run before the old run's slots are freed. The two 5b tests add about 10 more, still within the limit. [Namespace integration](../../../services/api/tests/integration/test_namespace_isolation.py) · [Race tests](../../../services/api/tests/integration/test_sandbox_races.py)

## Stack and evidence

One stack, one job. The overlay sets `SANDBOX_ENABLED=true` and the API's `SIM_CONTROL_URL` to `http://drone-sim:8100`, the stack's own simulator, with the generated control token. The resolved-config guard checks that and that nothing new is published ([stack guard](../../../tools/e2e_stack.py), [stack tests](../../../tests/infra_tests/test_e2e_stack.py)). The visitor actor has no simulator handle and no test names an `sb` namespace ([actor tests](../../../tests/infra_tests/test_visitor.py)). The demo simulator's private network is a property of `compose.yaml`, not covered here.
