# Console pages

No E2E test is only about these pages. The alert removal and the mission deletion journeys go through the Alerts and Missions pages ([alerts](alerts.md), [missions](missions.md)). The rest is proven here:

| Behaviour | Proven by |
|---|---|
| The top navigation reaches every page and marks the current one | [AppNav.test.ts](../../../web/src/components/AppNav.test.ts), [App.test.ts](../../../web/src/App.test.ts) |
| Logs list commands and mission events newest first, filtered by drone or mission | the server's order and filters over real Postgres: [test_logbook.py](../../../services/api/tests/api/logbook/test_logbook.py); the page: [LogsView.test.ts](../../../web/src/views/LogsView.test.ts) |
| Anyone but an admin who opens `/logs` is sent to the map | [router.test.ts](../../../web/src/router.test.ts); the server's 403: `test_logbook.py` |
| Bulk delete removes the selected finished missions and keeps the live one | [MissionsView.test.ts](../../../web/src/views/MissionsView.test.ts); the server's rules: [test_missions.py](../../../services/api/tests/api/missions/test_missions.py) |
| Feedback from the header is stored and reaches the admin | [AppHeader.test.ts](../../../web/src/components/AppHeader.test.ts), [FeedbackLauncher.test.ts](../../../web/src/components/FeedbackLauncher.test.ts), [test_feedback.py](../../../services/api/tests/api/feedback/test_feedback.py) |

Accepted when these left the browser suite: no test opens the Logs page or sends feedback on the deployed stack.
