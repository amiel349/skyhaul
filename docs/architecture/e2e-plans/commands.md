# Commands

## Broker confirmation and sender

**API · registered drone.** Send ARM once to a registered drone with no responder. Check SENT in the HTTP response, then read the command row by ID and match its sender and correlation ID. This catches a deployed publisher or persistence path that returns success too early. Share the send with the audit test and assert only immutable fields in the database: the unanswered row can time out during the suite.

[test_sent_command_is_broker_confirmed_and_stored_under_its_sender](../../../tests/e2e/api/test_commands.py)

## Request-to-audit correlation

**API · registered drone.** Reuse the class’s sent command. Read its audit entry by target ID and check command.send, success, the admin actor and the request ID shared with the command. The deployed HTTP-to-audit correlation is the extra proof over audit service tests. Looking up the newest audit entry would race other workers.

[test_sent_command_is_audited_under_the_id_of_its_request](../../../tests/e2e/api/test_commands.py)

## Accepted command reaches its sender

**API · fake drone.** Put the drone in flight and subscribe as the dispatcher before sending a GOTO. Match the ACKED event to the sent command, the payload and correlation ID to the command heard by the drone, and ACKED and the sender to the REST record. This catches breaks in broker routing, ingestion or socket delivery. The fake gives an immediate deterministic ACK.

[test_command_the_drone_accepts_is_pushed_to_its_sender_as_acked](../../../tests/e2e/api/test_commands.py)

## Refusal reaches its sender

**API · fake drone.** Script ARM to NACK with INVALID_STATE, subscribe and send. Verify the same status and reason on the socket and stored command. A service test covers reply handling; this case catches loss of the reason between services. Give the script its own drone.

[test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason](../../../tests/e2e/api/test_commands.py)

## Delivered command times out

**API · fake drone.** Configure NoReply and observe ARM arriving before asserting TIMED_OUT on the socket and through REST. This distinguishes a silent drone from a broken send. The overlay’s three-second timeout is the main cost. Wait on the event rather than a timer.

[test_command_the_drone_never_answers_is_pushed_to_its_sender_as_timed_out](../../../tests/e2e/api/test_commands.py)

## Drone's history of commands

**API · fake drone.** Send ARM and then LAND, each one once the drone has the one before, and read the drone's commands. Both are there, the newest first. This catches a deployed query that loses a command or its order. Two short sends, no wait for a timeout.

[test_drones_history_shows_every_command_newest_first](../../../tests/e2e/api/test_commands.py)

## One Go to takes a landed drone to its destination

**UI · real simulator.** Launch a landed drone. Submit one point and altitude in the Go to form. Verify the live Go to acknowledgement, then wait for the drone to hover at the point and check the three accepted commands share one correlation ID. Check that the fleet row and the bell both show Arrived for that drone. The route is long enough for an in-flight target report and short enough to bound the wait. This proves the deployed takeoff and travel end with the browser correlating the accepted command, cleared position target and hovering heartbeat.

[test_one_go_to_takes_a_landed_drone_to_its_destination](../../../tests/e2e/ui/test_commands.py)

## Command sent during confirmed link loss times out

**API · real simulator.** Launch a landed drone and subscribe as the dispatcher. Cut the link and confirm an open LINK_LOST alert for that drone, pushed to the dispatcher too. Send ARM and assert SENT, then match the TIMED_OUT socket event and REST state to the command ID. This exercises the command path during an actual outage. The launch, heartbeat silence and three-second command timeout drive the test's duration. Namespace reset clears the fault.

[test_command_sent_while_the_link_is_lost_is_accepted_and_ends_timed_out](../../../tests/e2e/api/test_commands.py)

## Planned API tests

**A late real ACK supersedes TIMED_OUT: dropped (#145, 5c).** Already proven at lower layers, with the real broker, ingestor and API: `test_no_reply_times_out_and_a_late_reply_wins_while_duplicates_and_strangers_do_not` (API integration, `late=true`), the ingestor integration test, and the web store and component tests. An E2E test would add only the simulator's own `REPLY_DELAY`; it stays optional in [issue #19](https://github.com/amiel349/skyhaul/issues/19).

**PR 7 decision · map-picked GoTo.** Drop the extra browser journey. The map component clicks the rendered map and observes the picked target. The form component consumes the same store, submits a six-decimal target with typed altitude and checks the request body. The accepted-command API test above observes the deployed GOTO payload. No page-object addition or second command flight is needed. The outside-area warning stays in component coverage. [Map](../../../web/src/components/FleetMap.test.ts) · [Form](../../../web/src/components/CommandForm.test.ts)

## Proven below the browser

- **The form's payload reaches the drone:** `CommandForm.test.ts` posts what was typed; the accepted-command API test above compares it with what the drone received. [Form](../../../web/src/components/CommandForm.test.ts)
- **A refusal and its reason on the page:** `CommandList.test.ts`; its delivery is the API refusal test above. [List](../../../web/src/components/CommandList.test.ts)
- **An unanswered command in the bell, with a link to its drone:** `FlightNotifications.test.ts`; its delivery is the API timeout test above. [Bell](../../../web/src/components/FlightNotifications.test.ts)
- **ARM and TAKEOFF change real flight state:** the landed Go to above sends both, each ACKED by the simulator. Each command type's request is in `commands.test.ts`. [Store](../../../web/src/stores/commands.test.ts)
