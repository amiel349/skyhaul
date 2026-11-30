// A mission route on the map: a line through numbered waypoints. It takes no pointer events (its pane
// has none), so a click on it is still a click on the map.
import L from "leaflet";
import type { MapRoute } from "../stores/mapPick";

export function createRouteLayer(map: L.Map, renderer: L.Renderer) {
  const layer = L.layerGroup().addTo(map);

  function sync(route: MapRoute | null, color: string): void {
    layer.clearLayers();
    if (!route) return;
    if (route.points.length > 1) {
      L.polyline(
        route.points.map((point) => [point.lat, point.lon]),
        { renderer, color, weight: 2, interactive: false },
      ).addTo(layer);
    }
    route.points.forEach((point, index) => {
      const current = index === route.current;
      const label = document.createElement("span");
      label.textContent = String(index + 1);
      label.dataset.testid = `map-waypoint-label-${index + 1}`;
      label.dataset.lat = String(point.lat);
      label.dataset.lon = String(point.lon);
      label.dataset.current = String(current);
      L.circleMarker([point.lat, point.lon], {
        renderer,
        radius: current ? 8 : 5,
        color,
        weight: 2,
        fillColor: color,
        fillOpacity: current ? 1 : 0.4,
        interactive: false,
      })
        .bindTooltip(label, {
          permanent: true,
          direction: "top",
          offset: [0, -6],
          className: current ? "drone-tag is-selected" : "drone-tag",
        })
        .addTo(layer);
    });
  }

  return { sync };
}
