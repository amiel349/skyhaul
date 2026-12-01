# Commands

## Broker confirmation and sender

**API · registered drone.** Send ARM once to a registered drone with no responder. Check SENT in the HTTP response, then read the command row by ID and match its sender and correlation ID. This catches a deployed publisher or persistence path that returns success too early. Share the send with the audit test and assert only immutable fields in the database: the unanswered row can time out during the suite.

[test_sent_command_is_broker_confirmed_and_stored_under_its_sender](../../../tests/api/test_commands.py#L24)

## Request-to-audit correlation

**API · registered drone.** Reuse the class’s sent command. Read its audit entry by target ID and check command.send, success, the admin actor and the request ID shared with the command. The deployed HTTP-to-audit correlation is the extra proof over audit service tests. Looking up the newest audit entry would race other workers.

[test_sent_command_is_audited_under_the_id_of_its_request](../../../tests/api/test_commands.py#L36)

## Accepted command reaches its sender

**API · fake drone.** Subscribe as the dispatcher before sending ARM. Match the ACKED event to the sent command, the correlation ID to the command heard by the drone, and ACKED to the REST record. This catches breaks in broker routing, ingestion or socket delivery. The fake gives an immediate deterministic ACK.

[test_command_the_drone_accepts_is_pushed_to_its_sender_as_acked](../../../tests/api/test_commands.py#L50)

## Refusal reaches its sender

**API · fake drone.** Script ARM to NACK with INVALID_STATE, subscribe and send. Verify the same status and reason on the socket and stored command. A service test covers reply handling; this case catches loss of the reason between services. Give the script its own drone.

[test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason](../../../tests/api/test_commands.py#L63)

## Delivered command times out

**API · fake drone.** Configure NoReply and observe ARM arriving before asserting TIMED_OUT on the socket and through REST. This distinguishes a silent drone from a broken send. The overlay’s three-second timeout is the main cost. Wait on the event rather than a timer.

[test_command_the_drone_never_answers_is_pushed_to_its_sender_as_timed_out](../../../tests/api/test_commands.py#L78)

## Dispatcher submits a destination

**UI · fake drone.** Put the drone in flight, enter a GOTO target through the form and send. Compare the received coordinates and altitude to the input, then verify ACKED in the page and the sender and correlation in REST. This exercises form serialization all the way to the wire. A fake avoids waiting for travel.

[test_go_to_sent_from_the_form_reaches_the_flying_drone_and_is_shown_acked](../../../tests/ui/test_commands.py#L19)

## Dispatcher sees the refusal reason

**UI · fake drone.** Script a BATTERY_TOO_LOW refusal and submit ARM on the page. Wait for NACKED and the reason in the command log, then check the stored reason. The API suite proves socket delivery; this test also catches a page that drops the live refusal. Keep detailed error wording and form availability in components.

[test_command_the_drone_refuses_is_shown_nacked_with_its_reason](../../../tests/ui/test_commands.py#L46)

## ARM and takeoff change real flight state

**UI · real simulator.** Launch a landed drone. Send ARM and TAKEOFF from the form, wait for each ACKED row and an airborne transition, then verify both commands under the dispatcher in REST. A scripted ACK alone cannot exercise the real state machine and telemetry path. Accept TAKING_OFF or HOVERING so a slow browser can observe either.

[test_arm_then_take_off_from_the_form_are_acked_and_the_drone_leaves_the_ground](../../../tests/ui/test_commands.py#L66)

## Planned API tests

**Command sent during confirmed link loss times out (#144).** Launch a fresh landed simulator drone in the staff stack. Subscribe as the dispatcher, inject link loss through the owned drone helper and confirm a current, open LINK_LOST alert for that drone. Send ARM during the outage. Match SENT, the pushed TIMED_OUT and the REST result to that command. The existing UI alert test proves outage detection and the fake proves silence; this adds the command path during a real outage. Allow for launch, the five-second heartbeat threshold and the three-second command timeout. Namespace reset removes the fault. [API plan](https://github.com/amiel349/skyhaul/issues/144)

**A late real ACK supersedes TIMED_OUT (#145, 5c).** In the staff stack, subscribe, inject REPLY_DELAY into an owned simulator drone via a typed framework helper, then send ARM. Select two command.updated events by ID and status and verify their order and final ACKED through REST. A listener that returns the first terminal status alone misses the correction. Choose a delay with margin over the overlay timeout, within the framework event deadline. The simulator control operation belongs to setup; the dispatcher sends the command through the fleet API. Keep presentation of status changes in component tests. [Simulator plan](https://github.com/amiel349/skyhaul/issues/145)

**Deferred map-picked GoTo (#19).** The current form test enters coordinates directly. A browser test can cover the missing map click by picking a target, sending it to a fake flying drone and comparing the received GOTO to the picked coordinates at the map’s precision. Reuse the existing command journey if it can still prove form serialization. Keep out-of-range feedback in component tests. [Dispatcher backlog](https://github.com/amiel349/skyhaul/issues/19#issuecomment-7192029053)
