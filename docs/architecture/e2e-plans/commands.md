# Commands

## Broker confirmation and sender

**API · registered drone.** Send ARM once to a registered drone with no responder. Check SENT in the HTTP response, then read the command row by ID and match its sender and correlation ID. This catches a deployed publisher or persistence path that returns success too early. Share the send with the audit test and assert only immutable fields in the database: the unanswered row can time out during the suite.

[test_sent_command_is_broker_confirmed_and_stored_under_its_sender](../../../tests/api/test_commands.py)

## Request-to-audit correlation

**API · registered drone.** Reuse the class’s sent command. Read its audit entry by target ID and check command.send, success, the admin actor and the request ID shared with the command. The deployed HTTP-to-audit correlation is the extra proof over audit service tests. Looking up the newest audit entry would race other workers.

[test_sent_command_is_audited_under_the_id_of_its_request](../../../tests/api/test_commands.py)

## Accepted command reaches its sender

**API · fake drone.** Subscribe as the dispatcher before sending ARM. Match the ACKED event to the sent command, the correlation ID to the command heard by the drone, and ACKED to the REST record. This catches breaks in broker routing, ingestion or socket delivery. The fake gives an immediate deterministic ACK.

[test_command_the_drone_accepts_is_pushed_to_its_sender_as_acked](../../../tests/api/test_commands.py)

## Refusal reaches its sender

**API · fake drone.** Script ARM to NACK with INVALID_STATE, subscribe and send. Verify the same status and reason on the socket and stored command. A service test covers reply handling; this case catches loss of the reason between services. Give the script its own drone.

[test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason](../../../tests/api/test_commands.py)

## Delivered command times out

**API · fake drone.** Configure NoReply and observe ARM arriving before asserting TIMED_OUT on the socket and through REST. This distinguishes a silent drone from a broken send. The overlay’s three-second timeout is the main cost. Wait on the event rather than a timer.

[test_command_the_drone_never_answers_is_pushed_to_its_sender_as_timed_out](../../../tests/api/test_commands.py)

## Dispatcher submits a destination

**UI · fake drone.** Put the drone in flight, enter a GOTO target through the form and send. Compare the received coordinates and altitude to the input, then verify ACKED in the page and the sender and correlation in REST. This exercises form serialization all the way to the wire. A fake avoids waiting for travel.

[test_go_to_sent_from_the_form_reaches_the_flying_drone_and_is_shown_acked](../../../tests/ui/test_commands.py)

## Dispatcher sees the refusal reason

**UI · fake drone.** Script a BATTERY_TOO_LOW refusal and submit ARM on the page. Wait for NACKED and the reason in the command log, then check the stored reason. The API suite proves socket delivery; this test also catches a page that drops the live refusal. Keep detailed error wording and form availability in components.

[test_command_the_drone_refuses_is_shown_nacked_with_its_reason](../../../tests/ui/test_commands.py)

## Missed command failure pops up

**UI · fake drone.** Script NoReply for ARM, send it from the form, wait for it to reach the drone, then select a second drone. When the command times out, check the event's sentence in the bell and that its link selects the first drone again. Not the toast: it shows only the newest event of every drone the dispatcher sees, so the events of parallel tests replaced it in 5 runs of main (#298). The overlay's three-second timeout leaves ample time to move on, with no timer in the test. Component tests cover the toast's wording and Show; store and component tests cover the refusal wording, Fly to grouping and AI chat summaries (#281).

[test_command_that_gets_no_answer_after_moving_on_reaches_the_bell_and_opens_its_drone](../../../tests/ui/test_commands.py)

## ARM and takeoff change real flight state

**UI · real simulator.** Launch a landed drone. Send ARM and TAKEOFF from the form, wait for each ACKED row and an airborne transition, then verify both commands under the dispatcher in REST. A scripted ACK alone cannot exercise the real state machine and telemetry path. Accept TAKING_OFF or HOVERING so a slow browser can observe either.

[test_arm_then_take_off_from_the_form_are_acked_and_the_drone_leaves_the_ground](../../../tests/ui/test_commands.py)

## One Go to takes a landed drone to its destination

**UI · real simulator.** Use a landed drone from the class reserve. Submit one point and altitude in the Go to form. Verify the live Go to acknowledgement, then wait for the drone to hover at the point and check the three accepted commands share one correlation ID. Check that the fleet row and the bell both show Arrived for that drone. The route is long enough for an in-flight target report and short enough to bound the wait. This proves the deployed takeoff and travel end with the browser correlating the accepted command, cleared position target and hovering heartbeat.

[test_one_go_to_takes_a_landed_drone_to_its_destination](../../../tests/ui/test_commands.py)

## Command sent during confirmed link loss times out

**API · real simulator.** Launch a landed drone and subscribe as the dispatcher. Cut the link and confirm an open LINK_LOST alert for that drone, pushed to the dispatcher too. Send ARM and assert SENT, then match the TIMED_OUT socket event and REST state to the command ID. This exercises the command path during an actual outage. The launch, heartbeat silence and three-second command timeout drive the test's duration. Namespace reset clears the fault.

[test_command_sent_while_the_link_is_lost_is_accepted_and_ends_timed_out](../../../tests/api/test_commands.py)

## Planned API tests

**A late real ACK supersedes TIMED_OUT: dropped (#145, 5c).** Already proven at lower layers, with the real broker, ingestor and API: `test_no_reply_times_out_and_a_late_reply_wins_while_duplicates_and_strangers_do_not` (API integration, `late=true`), the ingestor integration test, and the web store and component tests. An E2E test would add only the simulator's own `REPLY_DELAY`; it stays optional in [issue #19](https://github.com/amiel349/skyhaul/issues/19).

**PR 7 decision · map-picked GoTo.** Drop the extra browser journey. The map component clicks the rendered map and observes the picked target. The form component consumes the same store, submits a six-decimal target with typed altitude and checks the request body. The existing fake flying drone above observes the deployed GOTO payload. No page-object addition or second command flight is needed. The outside-area warning stays in component coverage. [Map](../../../web/src/components/FleetMap.test.ts) · [Form](../../../web/src/components/CommandForm.test.ts)
