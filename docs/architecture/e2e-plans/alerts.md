# Alerts

## A dispatcher acknowledges a live alert

**UI · fake drone.** Filter the open page to an owned drone, raise GEOFENCE_BREACH and wait for the identified row. Acknowledge it there and check acknowledged_by through REST. This exercises ingest, live delivery and the authenticated write. The helper waits for the new alert ID, avoiding stale rows with the same code.

[test_alert_a_drone_raises_reaches_the_open_page_and_the_dispatcher_acknowledges_it](../../../tests/ui/test_alerts.py#L16)

## Filtered removal reaches a colleague

**UI · fake drone.** Show the owned alert in two independent actors’ pages. Establish a positive sighting on the colleague’s page and the filtered total before removal. Verify both pages empty without reload and REST returns no alerts for that drone. Two sessions are the cost required to catch a change applied only to the initiating client.

[test_removed_alert_leaves_the_server_and_a_colleagues_open_page](../../../tests/ui/test_alerts.py#L33)

## Battery recovery clears an open alert

**UI · fake drone.** Raise LOW_BATTERY on an owned drone at 18%, observe the open row, then report 90%. Wait for the new battery value and the row’s disappearance and check cleared_at through REST. This proves that a real ingestor decision reaches the open browser. A fake makes the recovery immediate and repeatable.

[test_low_battery_alert_leaves_the_open_alerts_once_the_battery_recovers](../../../tests/ui/test_alerts.py#L53)

## A simulator outage raises a visible alert

**UI · real simulator.** Launch a private drone, open the filtered page and cut the link. Match the alert’s ID and LINK_LOST code on the page and through REST. Only actual simulator silence exercises the fault and the ingestor watchdog together. Launch and the silence threshold dominate the cost. The namespace reset clears the injected fault.

[test_link_loss_injected_into_a_simulated_drone_raises_an_alert_on_the_open_page](../../../tests/ui/test_alerts.py#L74)

## Deferred single-alert removal

**A single-row removal reaches a colleague (#19).** Use two actors and two fake-raised alerts for one owned drone. Establish both rows on the observer’s page, remove one by ID and wait for just that row to disappear on the observer and in REST. The survivor distinguishes single removal from filtered bulk removal. Confirm-dialog behavior already has component coverage. [Dispatcher backlog](https://github.com/amiel349/skyhaul/issues/19#issuecomment-7192029053)

## Fault coverage kept lower

The visitor BATTERY_DRAIN action multiplies drain by 20 for 60 seconds. Low battery warns at 20%; critical battery at 10% triggers return-home when airborne. Test those combined effects with a near-threshold battery in the simulator. GPS_DRIFT is control-only and bounded at 500 m against the E2E stack’s 10 km fence. Test a breach near the edge using deterministic simulator positions. The live-alert test above already covers delivery to the browser. [Fault tests](../../../services/drone_sim/tests/unit/test_faults.py) · [Deferred fault cases](https://github.com/amiel349/skyhaul/issues/19)
