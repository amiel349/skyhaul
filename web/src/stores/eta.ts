// Time to destination for what is on screen. The numbers come from the pure functions in ../eta; this store
// keeps, per drone target, the first estimate and the number on screen so the text changes at most every 15 s.
import { defineStore } from "pinia";
import type { Mission } from "../api/types";
import { advance, DELAYED, formatEta, trackText, UNKNOWN, type Track } from "../eta/display";
import { estimate, type Trip } from "../eta/eta";
import { missionTrip, targetTrip } from "../eta/live";
import { useFleetStore } from "./fleet";

/** Text for the time to the end of a mission and to its next stop. */
export interface MissionEta {
  nextStop: string;
  end: string;
}

const key = (prefix: string, points: { lat: number; lon: number }[]): string =>
  `${prefix}:${points.map((p) => `${p.lat},${p.lon}`).join(";")}`;

export const useEtaStore = defineStore("eta", () => {
  const fleet = useFleetStore();
  // Not reactive on purpose: reading a number is what a component re-renders for (every telemetry message),
  // and keeping the track is a memo, not state anyone watches.
  const tracks = new Map<string, Track>();
  const missionTracks = new Map<string, { track: Track; endS: number }>();

  /** Live time to the target of a FLYING or RETURNING drone; null when nothing should show. */
  function forDrone(droneId: string, nowMs: number = Date.now()): string | null {
    const drone = fleet.drones.get(droneId);
    const trip = drone ? targetTrip(drone, drone.state) : null;
    if (!trip) {
      tracks.delete(droneId);
      return null;
    }
    if (trip.link === "LOST") return UNKNOWN;
    const seconds = estimate(trip).eta_s;
    if (seconds === null) return null;
    const track = advance(tracks.get(droneId), key(trip.flight_state, trip.targets), seconds, nowMs);
    tracks.set(droneId, track);
    return trackText(track);
  }

  /** Time to the next stop and to the end of an ACTIVE mission; null when nothing should show. */
  function forMission(mission: Mission, nowMs: number = Date.now()): MissionEta | null {
    const drone = fleet.drones.get(mission.drone_id);
    const trip: Trip | null = missionTrip(mission, drone);
    if (!trip) {
      missionTracks.delete(mission.id);
      return null;
    }
    if (trip.link === "LOST") return { nextStop: UNKNOWN, end: UNKNOWN };
    const result = estimate(trip);
    const next = result.stops_s[0];
    if (result.eta_s === null || next === undefined) return null;
    const known = missionTracks.get(mission.id);
    // One track per mission and stop: it starts again at each stop.
    const track = advance(known?.track, key(mission.id, trip.targets.slice(0, 1)), next, nowMs);
    // The end moves with the next stop: both are taken in the same refresh.
    const endS = track.shownAt === known?.track.shownAt && track.key === known?.track.key ? known.endS : result.eta_s;
    missionTracks.set(mission.id, { track, endS });
    return { nextStop: trackText(track), end: track.delayed ? DELAYED : formatEta(endS) };
  }

  /** Forget everything (sign out). */
  function clear(): void {
    tracks.clear();
    missionTracks.clear();
  }

  return { forDrone, forMission, clear };
});
