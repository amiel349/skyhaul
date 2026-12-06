# Console pages

## The top navigation reaches every page

**UI · fake drone.** Sign in as admin on the map page and use the top bar to open Fleet, Missions, Alerts and Logs, requiring each page heading. Component tests cover the tables themselves. This checks the routes, the guard and the shared header in the deployed bundle.

[test_admin_reaches_fleet_missions_alerts_and_logs_from_the_top_navigation](../../../tests/ui/test_console_pages.py)

## Logs list commands and mission events newest first

**UI · fake drone.** A fixture makes a mission with a launch and an abort for one drone. On the Logs page, the Commands tab filtered to that drone lists the commands in the order the API returns them, and the Mission events tab filtered by mission id lists the events in reverse of the mission's history. Integration covers filters, paging and scoping. This checks the page against the real endpoints. Ordering is compared with the API, not with fixed timestamps.

[test_logs_list_the_commands_and_mission_events_of_a_mission_newest_first](../../../tests/ui/test_console_pages.py)

## Bulk delete skips live missions

**UI · fake drone.** With two finished missions and one live mission for a drone, the live row's checkbox is disabled. Select the two finished rows and delete them behind the confirmation. Their rows leave, REST answers 404 for both and the live mission stays. Component tests cover the runner and the 429 stop. This checks the bulk path end to end.

[test_bulk_delete_removes_the_selected_finished_missions_and_a_live_one_cannot_be_selected](../../../tests/ui/test_console_pages.py)

## A dispatcher cannot reach the logs

**UI · API.** As a control, the admin reads `GET /commands`. The shared dispatcher has no Logs link, `/logs` lands on the map page and `GET /commands` answers 403. Integration covers every role. This checks the guard and the server together from a real session.

[test_dispatcher_has_no_logs_link_is_sent_away_from_the_logs_and_the_server_refuses_them](../../../tests/ui/test_console_pages.py)
