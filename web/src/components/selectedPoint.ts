import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";
import type { Point } from "../stores/mapPick";
import { token } from "../theme/theme";

/** A host for the selected point's Vue marker and its dashed connector. */
export function createSelectedPoint(
  map: L.Map,
  lineRenderer: L.Renderer,
) {
  let marker: L.Marker | null = null;
  let line: L.Polyline | null = null;
  let lineSignature = "";

  function sync(drone: FleetDrone | undefined, point: Point | null | undefined): HTMLElement | undefined {
    if (!drone || !point) {
      marker?.remove();
      line?.remove();
      marker = null;
      line = null;
      lineSignature = "";
      return;
    }

    const accent = token("--accent");
    const at = L.latLng(point.lat, point.lon);
    if (!marker) {
      marker = L.marker(at, {
        pane: "selected-points",
        keyboard: false,
        interactive: false,
        icon: L.divIcon({ className: "selected-map-point", iconSize: [24, 24] }),
      }).addTo(map);
      const host = marker.getElement();
      if (host) L.DomEvent.disableClickPropagation(host);
    } else if (!marker.getLatLng().equals(at, 0)) {
      marker.setLatLng(at);
    }

    const position = drone.state?.position;
    if (!position) {
      line?.remove();
      line = null;
      lineSignature = "";
      return marker.getElement();
    }
    const nextLine = `${position.lat}|${position.lon}|${point.lat}|${point.lon}|${accent}`;
    if (lineSignature === nextLine) return marker.getElement();
    lineSignature = nextLine;
    const ends = [L.latLng(position.lat, position.lon), at];
    if (line) {
      line.setLatLngs(ends).setStyle({ color: accent });
    } else {
      line = L.polyline(ends, {
        renderer: lineRenderer,
        color: accent,
        weight: 1.5,
        dashArray: "5 6",
        interactive: false,
      }).addTo(map);
    }
    return marker.getElement();
  }

  return { sync };
}
