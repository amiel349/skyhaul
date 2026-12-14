import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";
import type { Point } from "../stores/mapPick";
import { token } from "../theme/theme";

const OFFSETS: Record<"left" | "top" | "bottom", L.PointTuple> = {
  left: [-8, 0],
  top: [0, -8],
  bottom: [0, 8],
};

/** A named point and dashed connector on the selected drone's overlay. */
export function createSelectedPoint(
  map: L.Map,
  pointRenderer: L.Renderer,
  lineRenderer: L.Renderer,
  title: string,
  direction: keyof typeof OFFSETS,
  testId?: string,
) {
  let marker: L.CircleMarker | null = null;
  let line: L.Polyline | null = null;
  let markerSignature = "";
  let lineSignature = "";

  function sync(drone: FleetDrone | undefined, point: Point | null | undefined): void {
    if (!drone || !point) {
      marker?.remove();
      line?.remove();
      marker = null;
      line = null;
      markerSignature = "";
      lineSignature = "";
      return;
    }

    const accent = token("--accent");
    const panel = token("--panel");
    const at = L.latLng(point.lat, point.lon);
    const text = `${title} · ${drone.name}`;
    const nextMarker = `${point.lat}|${point.lon}|${accent}|${panel}|${text}`;
    if (markerSignature !== nextMarker) {
      markerSignature = nextMarker;
      const label = document.createElement("span");
      label.textContent = text;
      if (testId) label.dataset.testid = testId;
      label.dataset.lat = String(point.lat);
      label.dataset.lon = String(point.lon);
      const style = { color: panel, fillColor: accent };
      if (marker) {
        marker.setLatLng(at).setStyle(style).setTooltipContent(label);
      } else {
        marker = L.circleMarker(at, {
          ...style,
          renderer: pointRenderer,
          radius: 5,
          weight: 2,
          fillOpacity: 1,
          interactive: false,
        }).bindTooltip(label, {
          permanent: true,
          direction,
          offset: OFFSETS[direction],
          className: "drone-tag is-selected",
        }).addTo(map);
      }
    }

    const position = drone.state?.position;
    if (!position) {
      line?.remove();
      line = null;
      lineSignature = "";
      return;
    }
    const nextLine = `${position.lat}|${position.lon}|${point.lat}|${point.lon}|${accent}`;
    if (lineSignature === nextLine) return;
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
  }

  return { sync };
}
