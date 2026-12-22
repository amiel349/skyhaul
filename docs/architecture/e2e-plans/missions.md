# Missions

## A planned route reaches the drone

**UI · fake drone.** Enter waypoints in the planner, save and launch. Inspect START_MISSION at the drone and report ACTIVE for that command. Verify ACTIVE on the page, then compare the mission ID, creator and waypoints in REST and on the wire. This proves the browser-to-drone route without paying for a physical flight.

[test_mission_planned_on_the_page_and_launched_reaches_the_drone_and_becomes_active](../../../tests/e2e/ui/test_missions.py)

## A flown mission reaches completion

**API · real simulator.** Launch a short, low-altitude route through the API and wait for the mission to reach COMPLETED with 100% progress. Integration covers the state transitions from messages; this checks that an actual flight gets there. A short hop and a fresh drone from the class reserve limit elapsed time.

[test_launched_mission_flown_to_its_last_waypoint_is_completed](../../../tests/e2e/api/test_missions.py)

## Abort returns the drone to its home

**API · real simulator.** Launch a route long enough to observe ACTIVE, wait until the drone is at least 40 m from home and abort with RETURN_HOME. Verify ABORTED, the RETURN_HOME command ACK, and landing at home. A fake cannot prove the physical return. Use a separate reserve drone and wait independently for final status and command reply. This is the slowest API test: the flight out and back runs in real time.

[test_mission_aborted_with_return_home_ends_aborted_and_the_drone_lands_at_home](../../../tests/e2e/api/test_missions.py)

**UI · fake drone.** Abort an ACTIVE mission from its detail panel through the menu and the confirmation. RETURN_HOME arrives at the fake drone, which reports ABORTED, and the page and REST show it. This proves the button's way to the drone and back to the page.

[test_mission_aborted_from_the_page_sends_the_drone_home_and_is_shown_aborted](../../../tests/e2e/ui/test_missions.py)

## Abort redirects the drone to a new point

**API · real simulator.** Launch a route north, wait until the drone is at least 40 m from home and abort with GOTO to a point south of home. Verify ABORTED, then wait for the drone to hover at that point. The low altitude and the nearby redirect keep the flight short. The page's part has no flight: `MissionDetail.test.ts` proves the menu, the review, the request with its target and the refusal reasons, and `FleetView.test.ts` that the map keeps the accepted destination.

[test_mission_aborted_with_go_to_ends_aborted_and_the_drone_flies_to_the_new_point](../../../tests/e2e/api/test_missions.py)

## A finished mission is deleted and stays gone

**UI · fake drone.** A fixture launches a mission for a fake drone, aborts it through the API, has the drone report ABORTED and waits for it. Delete it from the Missions page behind the confirmation and watch the row leave. Reload with the drone filter and see an empty table. REST answers 404 and a named database query shows the state ABORTED with `deleted_at` set. This proves the soft delete from the browser to the row. The real abort and return home are proven in the API abort test above.

[test_finished_mission_deleted_after_confirmation_is_gone_after_a_reload_and_soft_deleted](../../../tests/e2e/ui/test_missions.py)

## Active mission during an outage (service integration)

The assertion lives in the ingestor's integration tests, not E2E: the decision is the ingestor's, and it has no dependency on nginx, a browser, Compose or the API. [test_silence_raises_one_link_lost_and_the_next_heartbeat_clears_it](../../../services/ingestor/tests/integration/test_missions_alerts.py) gives the drone an ACTIVE mission, lets its heartbeats stop on a fake clock until the watchdog raises LINK_LOST, and requires the mission still ACTIVE while the outage is confirmed. This checks the decision at outage detection without paying for a flight. Ordinary mission completion, cancel, start and abort already have coverage.

## Proven below the browser

- **Completion on the open page (COMPLETED, 100%):** [MissionDetail.test.ts](../../../web/src/components/MissionDetail.test.ts). The launch and abort journeys above prove that a pushed mission state reaches a page.
- **A saved plan stays planned and is renamed:** [MissionPanel.test.ts](../../../web/src/components/MissionPanel.test.ts), and over HTTP in [test_missions.py](../../../services/api/tests/api/missions/test_missions.py).
- **Launch from the Missions page, then ACTIVE in the row:** [MissionsView.test.ts](../../../web/src/views/MissionsView.test.ts). Starting a planned mission is in the same API test file.
