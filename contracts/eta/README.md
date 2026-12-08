# Time to destination (ETA)

One small function, written twice: in Python (fleet API, for the chat context and the confirmation card) and in TypeScript (web, for the live display from socket telemetry). [`cases.json`](cases.json) holds the shared test vectors and both unit suites run every case, so the two cannot drift. [`cases.schema.json`](cases.schema.json) fixes the file's shape. Decision: [ADR 0025](../../docs/adr/0025-skyhaul-ai-v2.md).

The function estimates; it does not simulate. It uses straight legs, as the simulator flies them.

## Inputs

| Field | Meaning |
|---|---|
| `position` | Last reported `{lat, lon}` |
| `altitude_m` | Altitude above home, meters |
| `flight_state` | `FlightState` |
| `link` | `UP` or `LOST` |
| `cruise_mps` | Last accepted `SET_SPEED`, else the simulator default 10 m/s. Not the instant ground speed |
| `takeoff_altitude_m` | Altitude the plan climbs to when the drone is on the ground (`LANDED`, `ARMED`); null when airborne |
| `targets` | Stops still to fly, in order, current target first. A live mission: its waypoints from `waypoint_index` on |
| `lands_at_end` | The plan ends with a landing at the last target (return home) |
| `home` | Home point, for the battery check |
| `est_remaining_s` | Last `BATTERY.est_remaining_s`, or null |

## Formula

Constants (also in `cases.json` under `constants`): earth radius `R = 6371008.8` m (IUGG mean), climb 3 m/s and descent 2 m/s (the simulator's `CLIMB_MPS` and `DESCEND_MPS`), warning ratio 0.8.

1. **No estimate** (`eta_s` null, `stops_s` empty, `battery_warning` false) when `link` is `LOST`, `flight_state` is `LANDING`, or `targets` is empty.
2. **Distance** between two points is the haversine great-circle distance:
   `h = sin²(Δφ/2) + cos φ1 · cos φ2 · sin²(Δλ/2)`, `d = 2R · asin(min(1, √h))`, with φ, λ in radians.
3. **On the ground** (`LANDED` or `ARMED`): `t = takeoff_altitude_m / 3` and the flight altitude is `takeoff_altitude_m`. **Airborne** (any other state): `t = 0` and the flight altitude is `altitude_m`. Altitude changes between airborne legs are ignored.
4. **Legs**: from `position` through each target in order, `t += d(previous, target) / cruise_mps`. After each target, record `t` as that stop's time.
5. **Total**: `t`, plus `flight altitude / 2` when `lands_at_end`.
6. **Rounding**: every reported number is `floor(x + 0.5)` of the unrounded value (half up; Python's `round` is half-to-even, so do not use it). Round only at the end, never a running sum.
7. **Battery check**: `way_home = 0` when `lands_at_end`, else `d(last target, home) / cruise_mps + flight altitude / 2`. `battery_warning = est_remaining_s is not null and total + way_home > 0.8 · est_remaining_s`, on unrounded values. It is a warning only.

An implementation passes when, for every case, `eta_s` and each `stops_s` entry are within `tolerance_s` (±1 s) of the expected value (both null, or both numbers), `stops_s` has the expected length, and `battery_warning` is equal. The threshold cases keep at least 2 s of margin, so float differences cannot flip them.

## Known differences from the simulator

- The simulator measures on a flat earth around the drone with 111,320 m per degree. Inside the demo area that is about 0.1 % longer than the haversine distance (under 1 s for a 5 km leg at 10 m/s). The tolerance is between the two implementations, not between the estimate and the simulator.
- The simulator climbs while it flies the first leg, so starting on the ground it arrives up to `takeoff_altitude_m / 3` seconds earlier (13 s at 40 m). The estimate adds the climb on purpose: it errs late, which the "delayed" rule and the battery check prefer.
- A GOTO with its own `speed_mps` flies at that speed. Copilot never sets it, so the function uses the cruise speed.

## Display (not part of the function)

Where the number shows, the "arriving" (under 15 s), "about N min" and "delayed" rules and the 15 s update cadence are display rules in the plan ([`docs/product/m5c-skyhaulai-v2.md`](../../docs/product/m5c-skyhaulai-v2.md), section H). The function only returns numbers.

## Changing a case

Add or change cases here first, compute the expected values with an independent calculation, check no unrounded value sits within 0.05 s of a `.5` boundary, then make both implementations pass.
