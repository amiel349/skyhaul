# Fleet registry and live map

## Viewer reads an admin registration

**API · registered drone.** Register one class-owned drone as admin. Read it as the worker’s viewer and compare name and home. This cheap smoke catches a role or deployment wiring error across registration and readback. The permission matrix belongs to service integration. No flight or telemetry is needed.

[test_registered_drone_is_served_to_a_viewer](../../../tests/e2e/api/test_drones.py)

## Registration persists in its namespace

**API · registered drone.** Read the same registration by ID using the named Postgres query. Verify the stored name, live deletion flag and namespace prefix. This checks the deployed database behind an API-created record and shares all registration cost with the viewer test. Schema and soft-deletion edge cases stay in integration.

[test_registered_drone_is_stored_in_the_database](../../../tests/e2e/api/test_drones.py)

## An open map tracks a real flight

**UI · real simulator.** Take off, capture the marker relative to its home, then send a northbound GOTO through the API. Wait for at least three pixels of northward movement and verify latitude increased. This catches a stale map receiving live flight data. Relative position avoids viewport offsets; the small threshold still depends on render speed, so use the existing flight wait and avoid a fixed screenshot delay.

[test_drone_marker_moves_north_on_the_open_map_after_a_go_to_north](../../../tests/e2e/ui/test_commands.py)

## PR 7 decision · trail growth and visibility

Drop the proposed trail journey. Fleet store tests append distinct positions. The browser component checks that the rendered polyline grows, switches between all, selected and off, and restores the saved choice on a fresh mount. The live map test above already proves deployed position updates arrive. Neither the trail nor its preference needs an additional network round trip. Avoid a shared browser preference and timing-sensitive pixel assertions. Keep a 200-moving-drone frame-time benchmark separate from the functional test that reuses 200 line objects. [Fleet store](../../../web/src/stores/fleet.test.ts) · [Map component](../../../web/src/components/FleetMap.test.ts)

## Proven below the browser

A drone that comes online on an open page gets its row, state and battery: [FleetList.test.ts](../../../web/src/components/FleetList.test.ts), over the store's handling of an unknown id ([fleet.test.ts](../../../web/src/stores/fleet.test.ts)). A page opened mid-flight draws the marker at its position: [FleetMap.test.ts](../../../web/src/components/FleetMap.test.ts), in a real browser.
