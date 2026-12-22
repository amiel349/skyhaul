# Alerts

## A dispatcher acknowledges a live alert

**UI · fake drone.** Filter the open page to an owned drone, raise GEOFENCE_BREACH and wait for the identified row. Acknowledge it there and check acknowledged_by through REST. This exercises ingest, live delivery and the authenticated write. The helper waits for the new alert ID, avoiding stale rows with the same code.

[test_alert_a_drone_raises_reaches_the_open_page_and_the_dispatcher_acknowledges_it](../../../tests/ui/test_alerts.py)

## Filtered removal reaches a colleague

**UI · fake drone.** Show the owned alert in two independent actors’ pages. Establish a positive sighting on the colleague’s page and the filtered total before removal. Verify both pages empty without reload and REST returns no alerts for that drone. Two sessions are the cost required to catch a change applied only to the initiating client.

[test_removed_alert_leaves_the_server_and_a_colleagues_open_page](../../../tests/ui/test_alerts.py)

## Battery recovery clears an open alert

**UI · fake drone.** Raise LOW_BATTERY on an owned drone at 18%, observe the open row, then report 90%. Wait for the new battery value and the row’s disappearance and check cleared_at through REST. This proves that a real ingestor decision reaches the open browser. A fake makes the recovery immediate and repeatable.

[test_low_battery_alert_leaves_the_open_alerts_once_the_battery_recovers](../../../tests/ui/test_alerts.py)

**API · fake drone.** The same recovery without a page: the alert's end and the new battery value are pushed to a dispatcher, and REST has `cleared_at`. `AlertList.test.ts` proves that the pushed end takes the row out of the tray.

[test_low_battery_alert_is_cleared_and_pushed_once_the_battery_recovers](../../../tests/api/test_alerts.py)

## A simulator outage raises a visible alert

**UI · real simulator.** Launch a private drone, open the filtered page and cut the link. Match the alert’s ID and LINK_LOST code on the page and through REST. Only actual simulator silence exercises the fault and the ingestor watchdog together. Launch and the silence threshold dominate the cost. The namespace reset clears the injected fault.

[test_link_loss_injected_into_a_simulated_drone_raises_an_alert_on_the_open_page](../../../tests/ui/test_alerts.py)

## Single removal and first acknowledgement (service integration)

Drop the second two-browser deletion. Single DELETE integration verifies the colleague's REST list keeps the other ID and the producer emits exactly one namespaced `alert.removed` with the deleted ID. The bulk journey above exercises delivery of that same event on an already-open page. The socket, store and row component cover consumption, survivor and confirmation behavior. [Removal over HTTP](../../../services/api/tests/api/alerts/test_alerts.py) · [Socket handler](../../../web/src/realtime/socket.test.ts) · [Alert store](../../../web/src/stores/alerts.test.ts) · [Alert list](../../../web/src/components/AlertList.test.ts)

The first acknowledgement audit assertion is in the existing service integration acknowledgement case, [test_a_drone_alert_is_listed_and_acked_by_a_dispatcher_not_a_viewer](../../../services/api/tests/integration/test_missions.py). It matches the successful `alert.ack` row by actor and alert ID, checks its request ID against the first response's `X-Request-ID`, and verifies that a repeat leaves one row. The existing UI test already covers the live acknowledgement. [Acknowledgement integration](../../../services/api/tests/integration/test_missions.py) · [Audit write](../../../services/api/src/skyhaul_api/alerts/routes.py)

## Fault coverage kept lower

The visitor BATTERY_DRAIN action multiplies drain by 20 for 60 seconds. Low battery warns at 20%; critical battery at 10% triggers return-home when airborne. Test those combined effects with a near-threshold battery in the simulator. GPS_DRIFT is control-only and bounded at 500 m against the E2E stack’s 10 km fence. Test a breach near the edge using deterministic simulator positions. The live-alert test above already covers delivery to the browser. [Fault tests](../../../services/drone_sim/tests/unit/test_faults.py) · [Deferred fault cases](https://github.com/amiel349/skyhaul/issues/19)
