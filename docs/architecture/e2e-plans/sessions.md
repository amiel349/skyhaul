# Staff sessions

## Staff sign-in opens a live fleet

**UI · no drone.** Use the class-owned clerk’s credentials in an unrecorded signed-out context. Submit the login form and wait for both the clerk’s identity and the live connection. This catches cookie, proxy or socket wiring that an isolated login response cannot prove. Share the account, while giving each test its own session.

[test_staff_sign_in_through_the_form_and_reach_the_live_fleet](../../../tests/ui/test_session.py)

## Reload preserves staff identity

**UI · no drone.** Open the fleet as the clerk in a dedicated session and reload. Verify the identity remains on the page. A reload discards the in-memory access state, exercising browser session restoration against the real API. It takes one reload and avoids waiting for a token to expire.

[test_signed_in_staff_stay_signed_in_after_a_reload](../../../tests/ui/test_session.py)

## Logout revokes only the chosen session

**UI · no drone.** Open two distinct sessions of the same clerk. Retain wrapped refresh credentials for both, sign out of the first and open the login page again: a browser with a live session would be sent to the fleet, and `/` would now start a visitor, since the E2E stack has sandboxes on. Probe both sessions: the signed-out one has an audited revoked refusal; the untouched one still refreshes. This catches both client-only logout and account-wide revocation. The successful probe spends a token, so end that session’s use there.

[test_sign_out_ends_that_session_on_the_server_and_no_other_of_the_user](../../../tests/ui/test_session.py)

## Replay and authorization

Refresh-cookie reuse with matching CSRF yields 409 within the grace window and 401 plus family revocation after it. Cover the clock boundary and simultaneous refreshes in service integration. Viewer command and alert-removal denials belong at the guard. The sender’s successful delivery already has a deployed command test. [Refresh integration](../../../services/api/tests/integration/test_session_refresh.py) · [Permission matrix](../../../services/api/tests/integration/test_auth_and_registry.py)
