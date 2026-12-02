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

## Active mission during an outage (service integration)

The assertion lives in service integration, not E2E. The mission suite already starts a real simulator subprocess, ingestor, RabbitMQ, Postgres and Redis. The condition has no dependency on nginx, a browser or Compose. [test_a_mission_stays_active_when_its_drone_loses_the_link](../../../services/api/tests/integration/test_missions.py) gives the test its own flyer and a long route. It waits for this mission to be ACTIVE and the drone airborne away from home, injects LINK_LOSS, then waits for an open LINK_LOST for that drone. It reads the same mission while the outage is confirmed and requires ACTIVE, with bounded state waits and the fault cleared at the end. This checks the decision at outage detection without paying for another deployed flight. Ordinary mission completion, cancel, start and abort already have coverage. [Mission harness](../../../services/api/tests/integration/test_missions.py) · [Watchdog integration](../../../services/ingestor/tests/integration/test_missions_alerts.py)
