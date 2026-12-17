# Missions

## A planned route reaches the drone

**UI · fake drone.** Enter waypoints in the planner, save and launch. Inspect START_MISSION at the drone and report ACTIVE for that command. Verify ACTIVE on the page, then compare the mission ID, creator and waypoints in REST and on the wire. This proves the browser-to-drone route without paying for a physical flight.

[test_mission_planned_on_the_page_and_launched_reaches_the_drone_and_becomes_active](../../../tests/ui/test_missions.py)

## A flown mission reaches completion

**UI · real simulator.** Launch a short, low-altitude route through the API and open its detail on the page. Wait for the mission ID to reach COMPLETED, then verify 100% in REST and on screen. Integration covers state transitions. This checks actual flight through to a live detail view. A short hop and a fresh drone from the class reserve limit elapsed time.

[test_launched_mission_flown_to_its_last_waypoint_is_shown_completed](../../../tests/ui/test_missions.py)

## Abort returns the drone to its home

**UI · real simulator.** Start a long enough route to observe ACTIVE and wait until the drone is at least 40 m from home. Abort from the detail panel. Verify ABORTED on the page and in REST, the RETURN_HOME command ACK, and landing at home. A fake cannot prove the physical return. Use a separate reserve drone and wait independently for final status and command reply.

[test_mission_aborted_with_return_home_ends_aborted_and_the_drone_lands_at_home](../../../tests/ui/test_missions.py)

## Abort redirects the drone to a new point

**UI · real simulator.** Launch a route north through the API, open its detail and wait until the drone has moved away from home. Use Abort and Go to a point to send it south instead. Verify ABORTED in the browser and REST, watch the active Go to marker, and wait for the drone to hover at the new coordinates. A separate reserve drone, a low altitude and a nearby redirect keep the flight short. The component tests cover the map pick, confirmation and refusal reasons.

[test_aborting_with_go_to_ends_the_mission_and_redirects_the_drone](../../../tests/ui/test_missions.py)

## A saved plan stays planned and can be renamed

**UI · fake drone.** Plan a route on the map page and press Save plan instead of launching. The detail shows PLANNED. Rename the mission and check the new name in the heading and in REST. Integration covers the name rules and the rename event. This checks that the planner's save path and the rename control reach the API from the browser. A fake drone is enough because nothing is launched.

[test_plan_saved_without_launching_stays_planned_and_can_be_renamed](../../../tests/ui/test_mission_lifecycle.py)

## A mission launched from the Missions page becomes active

**UI · fake drone.** Save a plan through the API for a fake drone, then press Launch on its row of the Missions page. The test inspects START_MISSION at the drone, reports ACTIVE, and waits for ACTIVE in the row. REST agrees. Integration covers the 409 for deleting a live mission and component tests cover the disabled Delete and its reason. This checks the launch path of the new page without a flight. The plan is saved by API to avoid a second planner journey.

[test_mission_launched_from_the_missions_page_becomes_active](../../../tests/ui/test_mission_lifecycle.py)

## A finished mission is deleted and stays gone

**UI · fake drone.** A fixture launches a mission for a fake drone, aborts it through the API, has the drone report ABORTED and waits for it. Delete it from the Missions page behind the confirmation and watch the row leave. Reload with the drone filter and see an empty table. REST answers 404 and a named database query shows the state ABORTED with `deleted_at` set. This proves the soft delete from the browser to the row. The real abort and return home are proven in the abort test above.

[test_finished_mission_deleted_after_confirmation_is_gone_after_a_reload_and_soft_deleted](../../../tests/ui/test_mission_lifecycle.py)

## Active mission during an outage (service integration)

The assertion lives in service integration, not E2E. The mission suite already starts a real simulator subprocess, ingestor, RabbitMQ, Postgres and Redis. The condition has no dependency on nginx, a browser or Compose. [test_a_mission_stays_active_when_its_drone_loses_the_link](../../../services/api/tests/integration/test_mission_flights.py) gives the test its own flyer and a long route. It waits for this mission to be ACTIVE and the drone airborne away from home, injects LINK_LOSS, then waits for an open LINK_LOST for that drone. It reads the same mission while the outage is confirmed and requires ACTIVE, with bounded state waits and the fault cleared at the end. This checks the decision at outage detection without paying for another deployed flight. Ordinary mission completion, cancel, start and abort already have coverage. [Mission harness](../../../services/api/tests/integration/test_mission_flights.py) · [Watchdog integration](../../../services/ingestor/tests/integration/test_missions_alerts.py)
