# Missions

## A planned route reaches the drone

**UI · fake drone.** Enter waypoints in the planner, save and launch. Inspect START_MISSION at the drone and report ACTIVE for that command. Verify ACTIVE on the page, then compare the mission ID, creator and waypoints in REST and on the wire. This proves the browser-to-drone route without paying for a physical flight.

[test_mission_planned_on_the_page_and_launched_reaches_the_drone_and_becomes_active](../../../tests/ui/test_missions.py#L30)

## A flown mission reaches completion

**UI · real simulator.** Launch a short, low-altitude route through the API and open its detail on the page. Wait for the mission ID to reach COMPLETED, then verify 100% in REST and on screen. Integration covers state transitions. This checks actual flight through to a live detail view. A short hop and a fresh drone from the class reserve limit elapsed time.

[test_launched_mission_flown_to_its_last_waypoint_is_shown_completed](../../../tests/ui/test_missions.py#L65)

## Abort returns the drone to its home

**UI · real simulator.** Start a long enough route to observe ACTIVE and wait until the drone is at least 40 m from home. Abort from the detail panel. Verify ABORTED on the page and in REST, the RETURN_HOME command ACK, and landing at home. A fake cannot prove the physical return. Use a separate reserve drone and wait independently for final status and command reply.

[test_mission_aborted_with_return_home_ends_aborted_and_the_drone_lands_at_home](../../../tests/ui/test_missions.py#L85)

## Deferred active-mission outage

**An active mission remains active when its link drops (#19).** Start a real drone on a route long enough to still be active after the watchdog fires. Confirm ACTIVE first, induce link loss and observe the new open alert, then read the same mission by ID. This API scenario would detect an unintended coupling between link health and mission state. It needs no browser. The separate create/start/complete and abort proposals repeat existing coverage, including explicit start and LAND abort in integration. [Mission integration](../../../services/api/tests/integration/test_missions.py) · [Deferred mission cases](https://github.com/amiel349/skyhaul/issues/19#issuecomment-7161719773)
