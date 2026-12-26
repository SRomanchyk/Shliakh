// Карта рейсу на публічній сторінці; оновлюється раз на хвилину.
(function () {
  "use strict";
  let data = JSON.parse(document.getElementById("trip-data").textContent);
  const map = L.map("map");
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18, attribution: "&copy; учасники OpenStreetMap",
  }).addTo(map);

  const pin = (color) => L.divIcon({
    className: "", iconSize: [14, 14],
    html: `<div style="width:14px;height:14px;border-radius:50%;background:${color};border:2px solid #fff;box-shadow:0 0 0 1px ${color}"></div>`,
  });
  const truckIcon = L.divIcon({
    className: "", iconSize: [26, 26],
    html: '<div style="width:26px;height:26px;border-radius:50%;background:#00777d;color:#fff;font-size:15px;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.35)">🚚</div>',
  });

  L.marker([data.from.lat, data.from.lng], { icon: pin("#2563eb") }).addTo(map).bindTooltip(data.from.name);
  L.marker([data.to.lat, data.to.lng], { icon: pin("#16a34a") }).addTo(map).bindTooltip(data.to.name);
  const planned = L.polyline([[data.from.lat, data.from.lng], [data.to.lat, data.to.lng]],
    { color: "#9ca3af", weight: 2, dashArray: "6 6" }).addTo(map);
  const track = L.polyline([], { color: "#00777d", weight: 4 }).addTo(map);
  let truck = null;

  function draw() {
    track.setLatLngs(data.track);
    if (data.visible && data.track.length) {
      const last = data.track[data.track.length - 1];
      if (truck) truck.setLatLng(last);
      else truck = L.marker(last, { icon: truckIcon, zIndexOffset: 1000 }).addTo(map);
    } else if (truck) { map.removeLayer(truck); truck = null; }
    document.getElementById("hidden-note").hidden = data.visible;
  }

  draw();
  map.fitBounds(planned.getBounds(), { padding: [30, 30] });

  async function refresh() {
    try {
      const r = await fetch(window.TRIP_DATA_URL, { headers: { Accept: "application/json" } });
      if (!r.ok) return;
      data = await r.json();
      draw();
      document.getElementById("eta").textContent = data.eta || "—";
      document.getElementById("km").textContent = data.remaining_km != null ? `${data.remaining_km} км` : "—";
      const s = document.getElementById("status");
      s.textContent = data.status_label;
      s.className = `status s-${data.status}`;
      const list = document.getElementById("events");
      list.replaceChildren(...data.events.map((e) => {
        const li = document.createElement("li");
        const t = document.createElement("span");
        t.className = "muted";
        t.textContent = e.at;
        li.append(t, " ", e.text);
        return li;
      }));
    } catch (e) { /* мережа недоступна — спробуємо наступного разу */ }
  }
  setInterval(refresh, 60000);
})();
