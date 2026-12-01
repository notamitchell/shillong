---
layout: default
title: "Plan of the Cantonment of Shillong"
---
{% comment %}
  Zoomable view of the stitched scan in images/maps/. Leaflet shows it as a
  flat image (CRS.Simple): the small copy draws at once, and the full-size
  copy (6005 × 4567) replaces it when it has downloaded.
{% endcomment %}
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.css">

# Plan of the Cantonment of Shillong

*Showing proposed boundary.* Scroll or pinch to zoom, and drag to move around the plan.

<p class="data-status" id="planStatus" aria-live="polite">Loading the full-size plan…</p>
<div id="planMap" role="img" aria-label="Hand-drawn plan of the Cantonment of Shillong showing the proposed boundary, with hill shading, roads, streams and buildings" style="height:75vh;min-height:420px;border:1px solid #ccc;border-radius:4px;background:#e9dcc3"></div>

<p><a href="images/maps/shillong-cantonment-plan.jpg">Open the full-size image</a> (4.6 MB)</p>

<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.js"></script>
<script>
(function () {
  const W = 6005, H = 4567;
  const map = L.map('planMap', { crs: L.CRS.Simple, minZoom: -4, maxZoom: 2, zoomSnap: 0.25, attributionControl: false });
  const bounds = [[0, 0], [H, W]];
  const small = L.imageOverlay('images/maps/shillong-cantonment-plan-small.jpg', bounds).addTo(map);
  map.fitBounds(bounds);
  map.setMaxBounds(L.latLngBounds(bounds).pad(0.2));
  const status = document.getElementById('planStatus');
  const full = new Image();
  full.onload = () => {
    L.imageOverlay(full.src, bounds).addTo(map);
    map.removeLayer(small);
    status.hidden = true;
  };
  full.onerror = () => { status.textContent = 'The full-size plan could not load; showing a smaller copy.'; };
  full.src = 'images/maps/shillong-cantonment-plan.jpg';
})();
</script>
