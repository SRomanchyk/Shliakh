// Карта в адмінці точок: на картці точки клік ставить координати,
// у списку точок показує всі точки на карті.
(function () {
  "use strict";

  const UKRAINE_CENTER = [48.6, 31.2];
  const TILES = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
  const ATTRIBUTION = "&copy; учасники OpenStreetMap";

  function baseMap(el, center, zoom) {
    const map = L.map(el).setView(center, zoom);
    L.tileLayer(TILES, { maxZoom: 18, attribution: ATTRIBUTION }).addTo(map);
    return map;
  }

  function editMap(el) {
    const latInput = document.getElementById("id_lat");
    const lngInput = document.getElementById("id_lng");
    if (!latInput || !lngInput) return;

    const lat = parseFloat(latInput.value.replace(",", "."));
    const lng = parseFloat(lngInput.value.replace(",", "."));
    const has = !isNaN(lat) && !isNaN(lng);
    const map = baseMap(el, has ? [lat, lng] : UKRAINE_CENTER, has ? 14 : 6);
    let marker = null;

    function place(latlng, pan) {
      if (marker) marker.setLatLng(latlng);
      else {
        marker = L.marker(latlng, { draggable: true }).addTo(map);
        marker.on("dragend", () => write(marker.getLatLng()));
      }
      if (pan) map.setView(latlng, Math.max(map.getZoom(), 14));
    }

    function write(latlng) {
      latInput.value = latlng.lat.toFixed(6);
      lngInput.value = latlng.lng.toFixed(6);
    }

    if (has) place([lat, lng], false);
    map.on("click", (e) => { place(e.latlng, false); write(e.latlng); });

    function fromInputs() {
      const a = parseFloat(latInput.value.replace(",", "."));
      const b = parseFloat(lngInput.value.replace(",", "."));
      if (!isNaN(a) && !isNaN(b)) place([a, b], true);
    }
    latInput.addEventListener("change", fromInputs);
    lngInput.addEventListener("change", fromInputs);
  }

  function listMap(el) {
    const data = JSON.parse(document.getElementById("points-data").textContent);
    const map = baseMap(el, UKRAINE_CENTER, 6);
    const colors = { loading: "#2563eb", unloading: "#16a34a", both: "#9333ea" };
    const bounds = [];
    data.forEach((p) => {
      const m = L.circleMarker([p.lat, p.lng], {
        radius: 8, color: colors[p.use], fillColor: colors[p.use], fillOpacity: 0.8,
      }).addTo(map);
      const link = document.createElement("a");
      link.href = p.url;
      link.textContent = p.name;
      const box = document.createElement("div");
      box.append(link, document.createElement("br"), `${p.company} · ${p.use_label}`);
      m.bindPopup(box);
      bounds.push([p.lat, p.lng]);
    });
    if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 12 });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const edit = document.getElementById("point-edit-map");
    if (edit) editMap(edit);
    const list = document.getElementById("point-list-map");
    if (list) listMap(list);
  });
})();
