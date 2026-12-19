# Staff sessions

## Staff sign-in opens a live fleet

**UI · no drone.** Use the class-owned clerk’s credentials in an unrecorded signed-out context. Submit the login form and wait for both the clerk’s identity and the live connection. This catches cookie, proxy or socket wiring that an isolated login response cannot prove. Share the account, while giving each test its own session.

[test_staff_sign_in_through_the_form_and_reach_the_live_fleet](../../../tests/ui/test_session.py)

## Reload preserves staff identity

**UI · no drone.** Open the fleet as the clerk in a dedicated session and reload. Verify the identity remains on the page. A reload discards the in-memory access state, exercising browser session restoration against the real API. It takes one reload and avoids waiting for a token to expire.

[test_signed_in_staff_stay_signed_in_after_a_reload](../../../tests/ui/test_session.py)

## Logout revokes only the chosen session

**API · no drone.** Two sessions of one clerk, each signed in on its own with its two cookies kept (the way a browser holds them). Sign out of the first, then ask the server about both. Two tests, each with its own pair of sessions, because a refresh spends a token and a sign-out ends a session. The signed-out session is refused, and the audit log names the reason `revoked`, so it was not an unknown or an expired one: a server that answered the sign-out without revoking the session would leave it accepted. The other session still refreshes: this catches revocation of the whole account, and it is also the control that shows the question can be answered yes. The rules of the endpoint (an unknown cookie, a wrong CSRF token, a second sign-out) are the API layer's and the integration tests'. Cost: two sign-ins and one or two cheap calls.

[test_signed_out_session_is_refused_by_the_server_and_audited_as_revoked](../../../tests/api/test_sessions.py)

[test_sign_out_leaves_the_other_session_of_the_user_working](../../../tests/api/test_sessions.py)

**UI · no drone.** Open the fleet as the clerk in a dedicated session, sign out through the account menu and open the login page: the form shows. A signed-in browser is sent from the login page to the fleet, and a page load restores a session while the browser holds its refresh cookie, so the form shows only if the browser's sign-out reached the server and its answer cleared the cookies. That is the wiring of the button, the cookie and the proxy that only a browser shows. What the server then does with that session and with the user's other sessions is the API test above; the store's call to `POST /auth/logout` with the CSRF token is `auth.test.ts`.

[test_signed_out_staff_are_not_restored_by_a_new_page_load](../../../tests/ui/test_session.py)

## Replay and authorization

Refresh-cookie reuse with matching CSRF yields 409 within the grace window and 401 plus family revocation after it. Cover the clock boundary and simultaneous refreshes in service integration. Viewer command and alert-removal denials belong at the guard. The sender’s successful delivery already has a deployed command test. [Refresh integration](../../../services/api/tests/integration/test_session_refresh.py) · [Permission matrix](../../../services/api/tests/integration/test_auth_and_registry.py)
