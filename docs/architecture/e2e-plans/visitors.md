# Visitor sandboxes

The visitor lifecycle (5a) and visitor isolation (5b) run, as sequenced in [issue #145](https://github.com/amiel349/skyhaul/issues/145). The stack is the one E2E stack with the sandboxes on and served by its own simulator ([design note](../m4-e2e.md#one-stack-per-run), [ADR 0021](../../adr/0021-e2e-framework.md) decision 19). Visitor tests need no serial group.

## A visitor's simulation, as six tests (5a)

One behaviour per test, so a failure at the start does not hide what comes after it. Each test has a visitor and a simulation of its own: the four that change theirs (a fault, two restarts, a stop) share one fixture, `visit`, that opens the page, presses Start simulation and waits until the first fleet's patrol is ACTIVE. All are **UI · real simulator**, in a fresh passwordless, unrecorded context.

**Opening the page welcomes the visitor and starts nothing** ([issue #294](https://github.com/amiel349/skyhaul/issues/294)). The app creates the visitor's session by itself, but not a simulation: the page shows the welcome card with Start simulation and no map, and the server holds no simulation for the visitor. This is what keeps crawlers that run JavaScript from holding demo slots. That no request is sent on any path (the store's `init`, every page) is proven in the store's unit tests; here the whole public entry path is checked once.
[test_opening_the_page_welcomes_the_visitor_and_starts_nothing](../../../tests/ui/test_visitor_simulation.py)

**Start simulation starts a five-drone simulation that patrols.** The visitor presses Start simulation on the welcome card. The page shows Running and 5 drones, the server agrees, and a drone's patrol becomes ACTIVE and its row shows a flight state. Not behind the fixture, so a broken start fails here and says so. This joins anonymous session creation, the sandbox manager, the simulator and the live fleet.
[test_start_simulation_starts_a_five_drone_simulation_that_patrols](../../../tests/ui/test_visitor_simulation.py)

**A command after "Reject next command" is shown NACKED with INJECTED.** Wait for the patrol to be ACTIVE (its start commands are then taken, so the fault cannot be spent on one of them). Use the visitor's fault, then send a valid SET_SPEED from the page. The page and the server show NACKED and INJECTED for that command, with the visitor as sender. This covers the public fault endpoint through the simulator and back. A pre-authenticated visitor or a scripted NACK could pass with the public entry path broken.
[test_command_after_the_reject_next_fault_is_shown_nacked_with_the_injected_reason](../../../tests/ui/test_visitor_simulation.py)

**Restart with one drone replaces the fleet with a new live one.** A new namespace, a new drone with telemetry, the page showing 1 drone and the old drone's row gone. This test shows the page adopts the new run over REST, which alone would pass with a broken socket (the app also polls `GET /sandbox` and reloads the fleet over REST). That the socket joined the new room is proven by the next test.
[test_restart_with_one_drone_replaces_the_fleet_with_a_new_live_one](../../../tests/ui/test_visitor_simulation.py)

**A restart delivers live updates for the new drone.** Restart with one drone and no patrol, so it stays landed (a patrolling drone is armed already). The page reads "Armed: No" over REST. Select the drone and send ARM from the form. The page shows "Armed: Yes" and the command ACKED, without a reload, and the server agrees. "Yes" can only come from a `drone.state` event over the new socket room: the page loads the fleet over REST when the run becomes RUNNING and when the socket joins, and never polls it while RUNNING (it polls only `GET /sandbox`, and only while STARTING or STOPPING). A restart that left the socket in the old room would show "No" until a reload. Closes the hole found in the 5a review.
[test_restart_delivers_live_updates_for_the_new_drone](../../../tests/ui/test_visitor_simulation.py)

**Stop ends the simulation and removes its rows.** Before the stop, named read-only queries show the simulation held its drones, a mission, commands and live state. After it reaches STOPPED they show zero drones, missions, commands and alerts for that namespace. The terminal sandbox row stays, in state STOPPED. **Redis keys are not asserted here:** telemetry that was queued before the simulator reset can still be written after the stop deleted the keys (the ingestor's registry cache, [issue #149](https://github.com/amiel349/skyhaul/issues/149)), so a check right after STOPPED would race the ingestor. That the stop deletes the drone-state and limiter keys is proven where nothing else writes, by `test_stop_is_idempotent_and_clears_the_simulator_redis_and_the_rows` in the API integration tests, which seeds a limiter key first. Not proven: that an alert existed before the stop, and the simulator's own inventory, which belongs to reset integration. The tests never wait for the idle expiry, and polling the visitor's API is no proof of inactivity ([issue #123](https://github.com/amiel349/skyhaul/issues/123)).
[test_stop_ends_the_simulation_and_removes_its_rows](../../../tests/ui/test_visitor_simulation.py)

## Two visitors see only their own live fleet (5b)

Two tests, **UI · two real sandbox fleets**, each with its own fixture of two visitors (two independent unrecorded contexts, both pages open, both simulations RUNNING and patrolling). This catches browser sessions or socket rooms crossing tenants. The route-by-route authorization matrix and synchronized start/stop races already have integration tests.

**Each visitor sees only their own drones on the open page.** Each page shows live sightings of its own five drones (a row with a flight state), so that the absence below is not vacuous. Then the other visitor's ids give zero rows on both pages, and visitor A's API cannot read visitor B's drone: 404, never 403, so the server does not confirm the drone exists.
[test_each_visitor_sees_only_their_own_drones_on_the_open_page](../../../tests/ui/test_visitor_isolation.py)

**A restart of one visitor's simulation leaves the other's live updates and fleet untouched.** A restarts with one drone and sees it live. B, selected on its own drone, still gets a new heartbeat time without a reload, which only a socket event can bring (see the restart entry above); its five rows remain, and neither page shows a row of the other's. Not ARM, as in the restart test: B's drone is patrolling, so it is armed already and the form refuses ARM. The heartbeat is a live value that changes every second on any drone.
[test_restart_of_one_visitors_simulation_leaves_the_others_live_updates_and_fleet_untouched](../../../tests/ui/test_visitor_isolation.py)

Use one fresh visitor per actor per attempt (`skyhaul.new_visitor()`, stopped at teardown on failure too). Only the manager creates or resets `sb` namespaces. Each visitor test starts five drones, and four of them can overlap on the four workers: up to 20 of the shared 40 slots, plus one more for a moment when a restart adds its one-drone run before the old run's slots are freed. The two 5b tests hold 10 each (6 after the restart); with the visitor tests of four workers running at once this stays within the limit. [Namespace integration](../../../services/api/tests/integration/test_namespace_isolation.py) · [Race tests](../../../services/api/tests/integration/test_sandbox_races.py)

## Stack and evidence

One stack, one job. The overlay sets `SANDBOX_ENABLED=true` and the API's `SIM_CONTROL_URL` to `http://drone-sim:8100`, the stack's own simulator, with the generated control token. The resolved-config guard checks that and that nothing new is published ([stack guard](../../../tools/e2e_stack.py), [stack tests](../../../tests/infra_tests/test_e2e_stack.py)). The visitor actor has no simulator handle and no test names an `sb` namespace ([actor tests](../../../tests/infra_tests/test_visitor.py)). The demo simulator's private network is a property of `compose.yaml`, not covered here.
