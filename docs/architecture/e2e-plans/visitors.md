# Visitor sandboxes

The visitor lifecycle (5a) runs. Visitor isolation (5b) is still planned in [issue #145](https://github.com/amiel349/skyhaul/issues/145). The stack is the one E2E stack with the sandboxes on and served by its own simulator ([design note](../m4-e2e.md#one-stack-per-run), [ADR 0021](../../adr/0021-e2e-framework.md) decision 19). Visitor tests need no serial group.

## A visitor commands, restarts and stops a simulation (5a)

**UI · real simulator.** Open the fleet in a fresh passwordless, unrecorded context. The app creates its visitor and the default five-drone patrol. Wait for the owned drone's patrol to be ACTIVE (its start commands are then taken, so a fault cannot be spent on one of them). Use the visitor's "Reject next command" fault, then send a valid SET_SPEED from the page. Match NACKED and INJECTED to that command on the page and on the server, with the visitor as sender. Restart with one drone: a new namespace, a live fleet, the old drone's row gone from the page. Then stop. This joins anonymous session creation, the public fault endpoint, the simulator and socket reconnection on restart. A pre-authenticated visitor or a scripted NACK could pass with the public entry path broken.

Before the stop, the test shows the second run held its drone, a mission, commands and its drone-state key. After the simulation reaches STOPPED it uses named read-only queries (`namespace_rows`, `sandbox`, `sandbox_keys`) to assert zero drones, missions, commands, alerts, drone-state keys and limiter keys for that namespace. The terminal sandbox row stays, in state STOPPED. Not proven: that alerts or limiter keys existed before the stop (a run with no alert and no visitor command has none), and the simulator's own inventory, which belongs to reset integration. The test never waits for the idle expiry, and polling the visitor's API is no proof of inactivity ([issue #123](https://github.com/amiel349/skyhaul/issues/123)). The visitor's context records nothing, because its access, refresh and CSRF secrets cannot yet be scrubbed and verified. The test asserts only the stopped namespace: after a restart, the replaced run's drone-state keys were seen to linger until the reaper's next pass, which was reported to the backend owner. [Manager stop](../../../services/api/src/skyhaul_api/sandbox/manager.py)

[test_visitor_starts_commands_restarts_and_stops_a_simulation_and_stop_removes_its_data](../../../tests/ui/test_visitor_simulation.py)

## Two visitors see only their own live fleet (5b, planned)

**UI · two real sandbox fleets.** Open two independent visitor contexts and identify each run's drone IDs. Wait for a positive sighting and a live update in each context, then verify the other visitor's IDs are absent on both pages. Restart one run. Verify its new drone appears there and the untouched visitor keeps receiving its own updates without reload or foreign rows. This catches browser sessions or socket rooms crossing tenants. The route-by-route authorization matrix and synchronized start/stop races already have integration tests.

Use one fresh visitor per actor per attempt (`skyhaul.new_visitor()`, stopped at teardown on failure too). Only the manager creates or resets `sb` namespaces. The two tests need roughly 15 drones together, within the shared limit of 40. [Namespace integration](../../../services/api/tests/integration/test_namespace_isolation.py) · [Race tests](../../../services/api/tests/integration/test_sandbox_races.py)

## Stack and evidence

One stack, one job. The overlay sets `SANDBOX_ENABLED=true` and the API's `SIM_CONTROL_URL` to `http://drone-sim:8100`, the stack's own simulator, with the generated control token. The resolved-config guard checks that and that nothing new is published ([stack guard](../../../tools/e2e_stack.py), [stack tests](../../../tests/infra_tests/test_e2e_stack.py)). The visitor actor has no simulator handle and no test names an `sb` namespace ([actor tests](../../../tests/infra_tests/test_visitor.py)). The demo simulator's private network is a property of `compose.yaml`, not covered here.
