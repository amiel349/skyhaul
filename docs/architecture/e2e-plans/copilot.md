# Copilot chat

Both journeys use the existing E2E stack and fake Gemini server. Each attempt owns a
one-use reply keyed by a unique prompt. The suffix prevents the rules fallback from
matching the request. Fixtures discard unused replies and stop the visitor’s sandbox
after the test. Each flight uses one real simulator drone.

**API · A confirmed chat launch is acknowledged by the drone.** An API visitor starts a
landed drone, requests a one-stop flight and confirms the proposal. The START_MISSION
command reaches the simulator and the ACK is visible through Fleet. This covers the
deployed proxy, Copilot, broker, simulator and ingestor. Proposal ownership and expiry
stay in service tests.
[test_confirmed_chat_launch_is_acknowledged_by_the_drone](../../../tests/e2e/api/test_copilot.py)

**UI · A visitor confirms a chat flight to Azrieli Towers.** A visitor sends a message and
confirms the card. The fleet page shows the drone flying without a reload, and the
visitor’s mission reaches COMPLETED. The fixture replaces the default patrol with one
landed drone near the destination to keep the flight bounded. Notice copy, individual
errors and keyboard focus stay at the component and store layers.
[test_visitor_confirms_a_chat_flight_to_azrieli_towers](../../../tests/e2e/ui/test_visitor_simulation.py)
