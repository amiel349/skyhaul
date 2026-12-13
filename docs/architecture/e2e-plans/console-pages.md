# Console pages

## The top navigation reaches every page

**UI · fake drone.** Sign in as admin on the map page and use the top bar to open Fleet, Missions, Alerts and Logs, requiring each page heading. Component tests cover the tables themselves. This checks the routes, the guard and the shared header in the deployed bundle.

[test_admin_reaches_fleet_missions_alerts_and_logs_from_the_top_navigation](../../../tests/ui/test_console_pages.py)

## Logs list the drone's commands newest first

**UI · fake drone.** A fixture makes a mission with a launch and an abort for one drone, then waits until the drone has answered every command. On the Logs page, the Commands tab filtered to that drone shows as many rows as the API lists, and each row is at the position of its command id in the API's newest-first order. Integration covers filters, paging and scoping. This checks the page against the real endpoint. Ordering is compared by row id, not by kind or time.

[test_logs_list_the_drones_commands_newest_first](../../../tests/ui/test_console_pages.py)

## Logs list a mission's events newest first

**UI · fake drone.** The same settled fixture. The Mission events tab, filtered by the live mission's id, shows one row per stored event, each at the position of its event id in the reverse of the mission's history. The event ids are the ones the API reports. This checks the second endpoint and tab on their own, so a failure on one tab hides nothing on the other.

[test_logs_list_the_missions_events_newest_first](../../../tests/ui/test_console_pages.py)

## Bulk delete removes finished missions and keeps the live one

**UI · fake drone.** With two finished missions and one live mission for a drone, select the two finished rows and delete them behind the confirmation. Their rows leave, REST answers 404 for both, and the live mission's row stays and its database row is not deleted. Component tests cover the runner, the disabled checkbox of a live row and the 429 stop. This checks the bulk path end to end.

[test_bulk_delete_removes_the_selected_finished_missions_and_keeps_the_live_one](../../../tests/ui/test_console_pages.py)

## A dispatcher opening the Logs is sent to the map

**UI.** The shared dispatcher opens `/logs` and lands on the map page, with no Logs heading. Component tests cover the link, and service tests cover the 403 for every role. This checks the route guard in the deployed bundle.

[test_dispatcher_opening_the_logs_is_sent_to_the_map](../../../tests/ui/test_console_pages.py)

## Feedback sent from the header reaches the admin

**UI · no drone.** A new viewer of the test's own opens the Missions page, sends a 4 with a message carrying a unique marker through the header's Send feedback dialog, and sees "Thanks, sent.". The admin's `GET /feedback`, narrowed to the marker, holds one row with that rating, message and the role `viewer`. A new user keeps the per-user limit (3 an hour) to this test; the E2E stack raises the per-address cap (`FEEDBACK_DAILY_LIMIT_PER_IP`), because all workers share one address. Component tests cover the dialog (count, disabled Send, the 429 message, kept text) and the admin page; integration tests cover validation, limits, permissions and the purge. This checks the dialog, the web origin's proxy and the API together.

[test_user_sends_feedback_from_the_header_and_the_admin_receives_it](../../../tests/ui/test_console_pages.py)
