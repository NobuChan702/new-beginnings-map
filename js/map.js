(function () {
  "use strict";

  // Leaflet doubles every canvas on a retina screen, even at 1.25 device pixels.
  // Cap that buffer unless the screen is actually at 2x.
  const canvasUpdate = L.Canvas && L.Canvas.prototype._update;
  if (canvasUpdate && !L.Canvas.prototype._nbCapped) {
    L.Canvas.prototype._nbCapped = true;
    L.Canvas.prototype._update = function () {
      const retina = L.Browser.retina;
      const dpr = window.devicePixelRatio || 1;
      if (retina && dpr < 1.75) L.Browser.retina = false;
      try {
        return canvasUpdate.apply(this, arguments);
      } finally {
        L.Browser.retina = retina;
      }
    };
  }

  const CFG = Object.assign(
    {
      minZoom: 0,
      overzoomLevels: 3,
      politicalOpaqueUntil: 2,
      politicalFadeEnd: 4.25,
      politicalTintOpacity: 0.28,
      outlinesFadeStart: 2.75,
      outlinesFadeEnd: 4.5,
      outlineOpacity: 0.9,
      provinceLabelMinZoom: 5,
      flatFadeStartOffset: 0,
      flatFadeEndOffset: 1,
    },
    window.NB_CONFIG || {}
  );

  const state = {
    meta: null,
    lut: null,
    nations: [],
    nationsById: new Map(),
    provinces: new Map(),
    claims: new Map(),
    capitalNames: new Map(),
    settlementRows: null,
    buildings: null,
    alliances: null,
    religions: null,
    religionDetails: {},
    provinceNames: new Map(),
    flags: new Map(),
    mode: "auto",
    overlays: { borders: true, claims: true, occupied: true, revolts: true, events: true, markers: true, infra: true, trade: true, sectors: true, alliances: false, religion: false, ids: false, deposits: false, winds: false, hazards: false, landmarks: false },
    labelLayer: null,
    map: null,
    provinceTip: null,
    provinceTipId: null,
    popupOpen: false,
    layers: {},
    highlightLayer: null,
    highlightUrl: null,
    claimLayer: null,
    claimUrl: null,
    claimMarkers: null,
    infraLayer: null,
    infraKey: null,
    flatLayer: null,
    flatRenderer: null,
    flatBorderOn: null,
    flatCollection: null,
    flatById: null,
    historySnapshots: [],
    historyIndex: 0,
    historyView: null,
    historyRenderer: null,
    fogRenderer: null,
    changeLayer: null,
    occLayer: null,
    revoltLayer: null,
    eventLayer: null,
    workLayer: null,
    workMarkers: null,
    fogLayer: null,
    battleLayer: null,
    infraRaw: null,
    tradeRaw: null,
    tradeLayer: null,
    tradeRenderer: null,
    sectorFeatures: null,
    sectorRows: null,
    historyStyled: null,
    markLayer: null,
    marksRenderer: null,
    imageBounds: null,
    activeNationId: null,
    placeCanvases: [],
    iconImages: new Map(),
  };

  const highlightCanvas = document.createElement("canvas");
  const claimCanvas = document.createElement("canvas");

  function setStatus(text, isError) {
    const el = document.getElementById("status");
    if (!text) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = text;
    el.style.borderColor = isError ? "#BC0501" : "rgba(230,230,234,0.35)";
  }

  function headerOffset() {
    const header = document.querySelector("header");
    const height = header ? header.offsetHeight : 58;
    document.documentElement.style.setProperty("--header-h", height + "px");
    return height;
  }

  function esc(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function fmtArea(n) {
    return Math.round(Number(n) || 0).toLocaleString("en-US") + "\u00a0km\u00b2";
  }

  function labelTier(tier) {
    if (!tier) return "";
    if (String(tier).toUpperCase() === "NPC") return "NPC";
    const text = String(tier);
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function labelTerrain(name) {
    const text = String(name || "unknown").replace(/_/g, " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function labelWater(value) {
    if (value === "shallow") return "Shallow";
    if (value === "mid") return "Mid";
    if (value === "deep") return "Deep";
    return value ? String(value) : "Unknown";
  }

  function formatPct(value) {
    const n = Number(value);
    if (!isFinite(n)) return "";
    if (Math.abs(n - Math.round(n)) < 0.05) return String(Math.round(n));
    return n.toFixed(1);
  }

  function safeColor(color) {
    return /^#[0-9a-fA-F]{6}$/.test(color || "") ? color : "#E6E6EA";
  }

  function hexToRgb(color) {
    const hex = safeColor(color).slice(1);
    return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
  }

  function smoothstep(t) {
    const x = Math.min(1, Math.max(0, t));
    return x * x * (3 - 2 * x);
  }

  function fade(zoom, start, end, from, to) {
    if (zoom <= start) return from;
    if (zoom >= end) return to;
    const t = smoothstep((zoom - start) / (end - start));
    return from + (to - from) * t;
  }

  function politicalOpacity(zoom) {
    return fade(zoom, CFG.politicalOpaqueUntil, CFG.politicalFadeEnd, 1, CFG.politicalTintOpacity);
  }

  function outlineOpacity(zoom) {
    return fade(zoom, CFG.outlinesFadeStart, CFG.outlinesFadeEnd, 0, CFG.outlineOpacity);
  }

  function zoomCeiling(meta) {
    const extra = Number(CFG.overzoomLevels);
    const levels = Number.isFinite(extra) ? extra : 3;
    return meta.native_zoom + levels;
  }

  function wraps() {
    return !!(state.meta && state.meta.wrap_x);
  }

  function wrapX(x, width) {
    const w = width || (state.meta && state.meta.width) || 0;
    if (!w) return x;
    let value = Number(x) % w;
    if (value < 0) value += w;
    return value;
  }

  function tileX(index, count) {
    if (!count) return index;
    return ((index % count) + count) % count;
  }

  function tileCounts(meta, zoom) {
    const scale = Math.pow(2, Math.max(0, meta.native_zoom - zoom));
    const viewW = Math.max(1, Math.round(meta.width / scale));
    const viewH = Math.max(1, Math.round(meta.height / scale));
    return {
      x: Math.max(1, Math.ceil(viewW / meta.tile_size)),
      y: Math.max(1, Math.ceil(viewH / meta.tile_size)),
    };
  }

  // Empty pixels on the right of the last column. The sheet width is not a
  // whole number of tiles, so a wrapped copy shows that strip as a black bar.
  function sheetPad(meta, zoom) {
    const z = Math.min(zoom, meta.native_zoom);
    const scale = Math.pow(2, Math.max(0, meta.native_zoom - z));
    const sheet = Math.max(1, Math.round(meta.width / scale));
    const extra = tileCounts(meta, z).x * meta.tile_size - sheet;
    return extra > 0 ? extra : 0;
  }

  function viewShifts() {
    if (!wraps() || !state.map) return [0];
    const w = state.meta.width;
    const bounds = state.map.getBounds();
    const west = bounds.getWest();
    const east = bounds.getEast();
    let first = Math.floor(west / w);
    let last = Math.floor((east - 1e-9) / w);
    if (last < first) last = first;
    if (last - first > 6) {
      const center = Math.round(((west + east) / 2) / w);
      first = center - 3;
      last = center + 3;
    }
    const out = [];
    for (let k = first; k <= last; k++) out.push(k);
    return out.length ? out : [0];
  }

  function presentX(x) {
    if (!wraps() || !state.map) return x;
    const w = state.meta.width;
    const center = state.map.getCenter().lng;
    let value = Number(x);
    while (value - center > w / 2) value -= w;
    while (center - value > w / 2) value += w;
    return value;
  }

  function presentPath(points) {
    if (!wraps() || !state.map || !points || points.length < 1) return points;
    const w = state.meta.width;
    const center = state.map.getCenter().lng;
    const xs = [Number(points[0][0])];
    for (let i = 1; i < points.length; i++) {
      let value = Number(points[i][0]);
      while (value - xs[i - 1] > w / 2) value -= w;
      while (xs[i - 1] - value > w / 2) value += w;
      xs.push(value);
    }
    let mid = 0;
    for (let i = 0; i < xs.length; i++) mid += xs[i];
    mid /= xs.length;
    const shift = Math.round((center - mid) / w) * w;
    return points.map(function (point, index) {
      return [xs[index] + shift, point[1]];
    });
  }

  // Shift a whole ring by the same amount. Moving each corner on its own
  // folds a polygon that is wider than half the world, which is how the fog
  // rectangle was stretched across known sea.
  function shiftRing(ring, dx) {
    if (!dx || !ring) return ring;
    const out = new Array(ring.length);
    for (let i = 0; i < ring.length; i++) out[i] = [ring[i][0] + dx, ring[i][1]];
    return out;
  }

  function shiftGeometry(geometry, dx) {
    if (!geometry || !dx) return geometry;
    if (geometry.type === "Polygon") {
      return { type: "Polygon", coordinates: geometry.coordinates.map(function (ring) { return shiftRing(ring, dx); }) };
    }
    if (geometry.type === "MultiPolygon") {
      return {
        type: "MultiPolygon",
        coordinates: geometry.coordinates.map(function (poly) {
          return poly.map(function (ring) { return shiftRing(ring, dx); });
        }),
      };
    }
    if (geometry.type === "LineString") {
      return { type: "LineString", coordinates: shiftRing(geometry.coordinates, dx) };
    }
    if (geometry.type === "MultiLineString") {
      return {
        type: "MultiLineString",
        coordinates: geometry.coordinates.map(function (line) { return shiftRing(line, dx); }),
      };
    }
    return geometry;
  }

  function wrappedFeatures(features) {
    const list = features || [];
    if (!wraps() || !state.meta) return list;
    const shifts = viewShifts();
    if (shifts.length === 1 && shifts[0] === 0) return list;
    const ordered = shifts.slice().sort(function (a, b) { return Math.abs(b) - Math.abs(a); });
    const w = state.meta.width;
    const out = [];
    for (let s = 0; s < ordered.length; s++) {
      const dx = ordered[s] * w;
      for (let i = 0; i < list.length; i++) {
        const feature = list[i];
        out.push({
          type: "Feature",
          properties: feature.properties,
          geometry: shiftGeometry(feature.geometry, dx),
        });
      }
    }
    return out;
  }

  function outsideView(minX, minY, maxX, maxY, grown) {
    if (!wraps()) {
      return maxX < grown.getWest() || minX > grown.getEast() || maxY < grown.getSouth() || minY > grown.getNorth();
    }
    const w = state.meta.width;
    const shifts = viewShifts();
    for (let i = 0; i < shifts.length; i++) {
      const dx = shifts[i] * w;
      if (!(maxX + dx < grown.getWest() || minX + dx > grown.getEast() || maxY < grown.getSouth() || minY > grown.getNorth())) return false;
    }
    return true;
  }

  // A cached pad may only stand in for the view while it is still about the same size.
  // Zooming in used to keep every marker and sector from the wider view.
  function padHolds(pad, view) {
    if (!pad || !pad.bounds || !view || !pad.bounds.contains(view)) return false;
    const bw = pad.bounds.getEast() - pad.bounds.getWest();
    const bh = pad.bounds.getNorth() - pad.bounds.getSouth();
    const vw = Math.max(1e-6, view.getEast() - view.getWest());
    const vh = Math.max(1e-6, view.getNorth() - view.getSouth());
    // Two zoom levels in either direction can keep the layer already on screen.
    return bw <= vw * 4 && bh <= vh * 4;
  }

  function pointSeen(x, y, grown) {
    if (!wraps()) return grown.contains(L.latLng(y, x));
    const w = state.meta.width;
    const shifts = viewShifts();
    for (let i = 0; i < shifts.length; i++) {
      if (grown.contains(L.latLng(y, x + shifts[i] * w))) return true;
    }
    return false;
  }

  function flatFade(zoom) {
    if (!state.meta) return 0;
    const native = state.meta.native_zoom;
    const start = native + Number(CFG.flatFadeStartOffset || 0);
    const endOffset = CFG.flatFadeEndOffset == null ? 1 : Number(CFG.flatFadeEndOffset);
    const end = Math.max(start + 0.05, native + endOffset);
    return fade(zoom, start, end, 0, 1);
  }

  function flatAmount(zoom) {
    if (!state.flatLayer || !state.meta) return 0;
    return flatFade(zoom);
  }

  function flatStyle(feature, lines) {
    const props = (feature && feature.properties) || {};
    const kind = props.kind;
    const borders = state.overlays.borders;
    if (kind === "fog") {
      return { stroke: false, fill: !lines, fillColor: props.color || fogColor(), fillOpacity: lines ? 0 : 1, interactive: false };
    }
    if (kind === "sea") {
      // Auto and Depth keep the bathymetry tiles. Political has no depth art,
      // so it paints the published sea colour. Fog is a separate feature.
      const paint = state.mode === "political";
      return {
        stroke: false,
        fill: paint && !lines,
        fillColor: props.color || "#0B1A4A",
        fillOpacity: paint && !lines ? 1 : 0,
        interactive: false,
      };
    }
    if (kind === "province") {
      const look = historyLook(props.id);
      if (look.fog) {
        return { stroke: false, fill: !lines, fillColor: fogColor(), fillOpacity: lines ? 0 : 1, interactive: false };
      }
      return {
        // The fill lives under the ownership plates. The line is drawn again
        // above those plates so a cover cannot erase the province border.
        stroke: !!(lines && borders),
        color: look.stroke || "#16140f",
        weight: borders ? look.weight || 1 : 0,
        opacity: 0.95,
        dashArray: look.dash || null,
        lineJoin: "round",
        fill: !lines,
        fillColor: look.fill || provinceFillColor(props.id) || props.color || "#8d8678",
        fillOpacity: lines ? 0 : 1,
        interactive: false,
      };
    }
    return {
      stroke: !!(lines && borders),
      color: "#E6E6EA",
      weight: borders ? 2.5 : 0,
      opacity: 1,
      lineJoin: "round",
      lineCap: "round",
      fill: false,
      interactive: false,
    };
  }

  function setOn(layer, on) {
    const map = state.map;
    if (!layer || !map) return;
    const has = map.hasLayer(layer);
    if (on && !has) layer.addTo(map);
    else if (!on && has) map.removeLayer(layer);
  }

  function stackRasters() {
    const map = state.map;
    const order = ["depth", "terrain", "political", "outlines"];
    order.forEach(function (name) {
      const layer = state.layers[name];
      if (layer && map.hasLayer(layer)) layer.bringToFront();
    });
  }

  function showPhoto(layer, opacity) {
    if (!layer) return;
    if (opacity <= 0.01) {
      // Leave an already-mounted photo in place at opacity 0 so zooming back
      // does not wait on tiles, and so the flat board is what the player sees.
      if (state.map.hasLayer(layer)) layer.setOpacity(0);
      return;
    }
    setOn(layer, true);
    layer.setOpacity(opacity);
  }

  function applyMode() {
    const map = state.map;
    if (!map) return;
    const zoom = map.getZoom();
    const borders = state.overlays.borders;
    const flat = flatAmount(zoom);
    const photo = 1 - flat;
    const political = state.layers.political;
    const terrain = state.layers.terrain;
    const depth = state.layers.depth;
    const outlines = state.layers.outlines;
    if (state.mode === "political") {
      showPhoto(political, photo);
      setOn(terrain, false);
      setOn(depth, false);
      showPhoto(outlines, borders ? CFG.outlineOpacity * photo : 0);
    } else if (state.mode === "terrain") {
      showPhoto(terrain, 1);
      setOn(political, false);
      setOn(depth, false);
      showPhoto(outlines, borders ? CFG.outlineOpacity : 0);
    } else if (state.mode === "depth") {
      // Known sea stays on the depth tiles at every zoom. The flat board
      // covers land and uncharted water, not the bathymetry.
      showPhoto(depth, 1);
      setOn(political, false);
      setOn(terrain, false);
      showPhoto(outlines, borders ? CFG.outlineOpacity * 0.7 * photo : 0);
    } else {
      showPhoto(terrain, 1);
      showPhoto(political, politicalOpacity(zoom) * photo);
      setOn(depth, false);
      const amount = outlineOpacity(zoom) * photo;
      showPhoto(outlines, borders ? amount : 0);
    }
    stackRasters();
    // In Terrain view, ownership overlays must not block terrain at all,
    // just as the baked political tiles and vassal/junior panes are already
    // hidden in Terrain mode. A 0.4 fade still showed political colour, so
    // hide history/alliance/religion/sector fills, the claim raster and the
    // claimed hatch entirely in Terrain mode; solid in Political/Auto.
    (function () {
      const terrain = state.mode === "terrain";
      const op = terrain ? "0" : "1";
      ["history", "alliance", "religion", "sector"].forEach(function (name) {
        const pane = map.getPane(name);
        if (pane) pane.style.opacity = op;
      });
    })();
    if (state.claimLayer && map.hasLayer(state.claimLayer)) state.claimLayer.setOpacity(state.mode === "terrain" ? 0 : photo);
    if (state.highlightLayer && map.hasLayer(state.highlightLayer)) state.highlightLayer.setOpacity(state.mode === "terrain" ? 0 : photo);
    const flatOn = state.mode !== "terrain" && flat > 0.02;
    if (state.flatLayer && state.flatPaintMode !== state.mode) {
      state.flatPaintMode = state.mode;
      state.flatLayer.setStyle(function (feature) { return flatStyle(feature, false); });
      if (state.borderLayer) state.borderLayer.setStyle(function (feature) { return flatStyle(feature, true); });
    }
    const pane = map.getPane("flat");
    if (pane) pane.style.opacity = flatOn ? String(flat) : "0";
    setOn(state.flatLayer, flatOn);
    const marks = map.getPane("marks");
    if (marks) marks.style.opacity = state.mode === "terrain" ? "0" : flat > 0.02 ? String(flat) : "0";
    setOn(state.markLayer, state.mode !== "terrain" && state.overlays.claims && flat > 0.02);
    if (state.overlays.claims && flat > 0.02) installHatchPattern();
    if (state.flatLayer && state.flatBorderOn !== borders) {
      state.flatLayer.setStyle(function (feature) { return flatStyle(feature, false); });
      if (state.borderLayer) state.borderLayer.setStyle(function (feature) { return flatStyle(feature, true); });
      state.flatBorderOn = borders;
      state.historyStyled = null;
      restyleFlatForHistory();
    }
    syncFlatBorders();
    refreshHistoryZoom();
    document.getElementById("depth-legend").hidden = state.mode !== "depth" || flat > 0.98;
    syncOwnerRecolor();
    syncOwnerSeams();
    syncUnionJuniors();
    syncConfederation();
    paintVisibleFlat();
  }

  // Province lines live on their own pane so they stay above ownership plates.
  // The pane is fully transparent until the flat board fades in, and a mounted
  // layer would still be projected and stroked on every pan. Mount it only
  // while it can actually be seen.
  function syncFlatBorders() {
    const map = state.map;
    if (!map) return;
    const flat = flatAmount(map.getZoom());
    const showLines = !!(state.overlays.borders && state.mode !== "terrain" && flat > 0.02 && state.borderLayer);
    const linePane = map.getPane("flatBorders");
    if (linePane) linePane.style.opacity = showLines ? String(flat) : "0";
    setOn(state.borderLayer, showLines);
  }

  function syncClaimVisibility() {
    const map = state.map;
    if (!map) return;
    if (state.overlays.claims) {
      if (state.claimLayer && !map.hasLayer(state.claimLayer)) state.claimLayer.addTo(map);
      if (state.claimMarkers && !map.hasLayer(state.claimMarkers)) state.claimMarkers.addTo(map);
    } else {
      if (state.claimLayer && map.hasLayer(state.claimLayer)) map.removeLayer(state.claimLayer);
      if (state.claimMarkers && map.hasLayer(state.claimMarkers)) map.removeLayer(state.claimMarkers);
    }
  }

  function syncInfraVisibility() {
    const map = state.map;
    if (!map || !state.infraLayer) return;
    setOn(state.infraLayer, state.overlays.infra);
  }

  function syncTradeVisibility() {
    const map = state.map;
    if (!map) return;
    if (!state.overlays.trade) {
      if (state.tradeLayer && map.hasLayer(state.tradeLayer)) map.removeLayer(state.tradeLayer);
      return;
    }
    if (!state.tradeLayer || !map.hasLayer(state.tradeLayer)) renderTrade();
  }

  function makeTileLayer(folder, errorTile, pane) {
    const meta = state.meta;
    const options = {
      tileSize: meta.tile_size,
      noWrap: true,
      minZoom: CFG.minZoom,
      maxZoom: zoomCeiling(meta),
      maxNativeZoom: meta.native_zoom,
      className: "nb-raster",
      bounds: state.imageBounds,
      errorTileUrl: errorTile,
      updateWhenZooming: false,
      keepBuffer: 1,
    };
    if (pane) options.pane = pane;
    const url = "tiles/" + folder + "/{z}/{x}/{y}.webp";
    if (!meta.wrap_x) return L.tileLayer(url, options);
    const wrapped = Object.assign({}, options, { noWrap: false });
    delete wrapped.bounds;
    const Layer = L.TileLayer.extend({
      // Horizontal copies wrap. Rows above or below the sheet are not a second map.
      _isValidTile: function (coords) {
        const counts = tileCounts(meta, Math.min(coords.z, meta.native_zoom));
        return coords.y >= 0 && coords.y < counts.y;
      },
      getTileUrl: function (coords) {
        const counts = tileCounts(meta, Math.min(coords.z, meta.native_zoom));
        if (coords.y < 0 || coords.y >= counts.y) return this.options.errorTileUrl;
        return L.Util.template(this._url, { z: coords.z, x: tileX(coords.x, counts.x), y: coords.y });
      },
      // Each world copy must start on the sheet edge. The tile grid is wider
      // than the sheet, and that spare strip is a black bar at the seam.
      _getTilePos: function (coords) {
        const pos = L.GridLayer.prototype._getTilePos.call(this, coords);
        const z = Math.min(coords.z, meta.native_zoom);
        const counts = tileCounts(meta, z);
        const extra = sheetPad(meta, z);
        if (extra > 0) {
          const copy = Math.floor(coords.x / counts.x);
          if (copy !== 0) pos.x -= copy * extra;
        }
        return pos;
      },
      createTile: function (coords, done) {
        const z = Math.min(coords.z, meta.native_zoom);
        const counts = tileCounts(meta, z);
        const copy = L.point(tileX(coords.x, counts.x), coords.y);
        copy.z = coords.z;
        const tile = L.TileLayer.prototype.createTile.call(this, copy, done);
        const pad = sheetPad(meta, z);
        if (pad > 0 && tileX(coords.x, counts.x) === counts.x - 1) {
          tile.style.clipPath = "inset(0 " + pad + "px 0 0)";
        }
        return tile;
      },
    });
    return new Layer(url, wrapped);
  }

  function scheduleViewWork() {
    if (state.viewJob) return;
    state.viewJob = requestAnimationFrame(function () {
      state.viewJob = 0;
      const map = state.map;
      if (!map || map._animatingZoom) return;
      refreshWrapCopies();
      paintVisibleFlat();
      renderInfra();
      renderTrade();
      renderSectors();
      renderVillages();
      renderAlliances();
      renderReligions();
      renderRivers();
      refreshSectorHighlight();
      if (wraps()) renderAtlas();
    });
  }

  function setMovingChrome(hidden) {
    const map = state.map;
    if (!map) return;
    const visibility = hidden ? "hidden" : "";
    ["sector", "history", "alliance", "religion", "junior", "marks"].forEach(function (name) {
      const pane = map.getPane(name);
      if (!pane) return;
      const svgs = pane.getElementsByTagName("svg");
      for (let i = 0; i < svgs.length; i++) svgs[i].style.visibility = visibility;
    });
    if (!state.labelLayer) return;
    state.labelLayer.eachLayer(function (layer) {
      const el = layer.getElement && layer.getElement();
      if (el) el.style.visibility = visibility;
    });
  }

  function initMap(meta) {
    state.meta = meta;
    state.imageBounds = L.latLngBounds([0, 0], [meta.height, meta.width]);
    const maxZoom = zoomCeiling(meta);
    // Keep infinite: true. Leaflet's Simple CRS uses a longitude/latitude
    // projection whose world is only -180..180. With infinite turned off,
    // every tile of this 12000px sheet is rejected and the map stays blank.
    const crs = L.extend({}, L.CRS.Simple, {
      transformation: new L.Transformation(1, 0, 1, 0),
      scale: function (zoom) {
        return Math.pow(2, zoom - meta.native_zoom);
      },
      zoom: function (scale) {
        return Math.log(scale) / Math.LN2 + meta.native_zoom;
      },
      distance: function (a, b) {
        const dx = b.lng - a.lng;
        const dy = b.lat - a.lat;
        return Math.sqrt(dx * dx + dy * dy) * meta.km_per_px * 1000;
      },
      infinite: true,
    });
    const map = L.map("map", {
      crs: crs,
      minZoom: CFG.minZoom,
      maxZoom: maxZoom,
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      wheelPxPerZoomLevel: 80,
      attributionControl: false,
      zoomControl: true,
      maxBounds: meta.wrap_x
        ? L.latLngBounds([-meta.height * 0.15, -1e9], [meta.height * 1.15, 1e9])
        : state.imageBounds.pad(0.15),
      maxBoundsViscosity: 0.85,
      fadeAnimation: true,
      zoomAnimation: true,
      inertia: true,
      // Vector overlays share one canvas unless a layer needs an SVG pattern.
      preferCanvas: true,
    });
    state.map = map;
    window.nbMap = map;
    // Above the political photo and below rivers, so an Auto tint blends like
    // the political tiles and rivers stay on top of both.
    map.createPane("annexTint");
    const annexTintPane = map.getPane("annexTint");
    annexTintPane.style.zIndex = "210";
    annexTintPane.style.pointerEvents = "none";
    state.annexTintRenderer = L.canvas({ pane: "annexTint", padding: 0.5 });
    map.createPane("rivers");
    const riverPane = map.getPane("rivers");
    riverPane.style.zIndex = "348";
    riverPane.style.pointerEvents = "none";
    state.riverRenderer = L.canvas({ pane: "rivers", padding: 0.25 });
    map.createPane("vassal");
    const vassalPane = map.getPane("vassal");
    vassalPane.style.zIndex = "357";
    vassalPane.style.pointerEvents = "none";
    state.vassalRenderer = L.canvas({ pane: "vassal", padding: 0.5 });
    // Same slot as the recolor, created after it so a same-colour stroke sits
    // on the shared edge and covers the baked nation line.
    map.createPane("seam");
    const seamPane = map.getPane("seam");
    seamPane.style.zIndex = "357";
    seamPane.style.pointerEvents = "none";
    state.seamRenderer = L.canvas({ pane: "seam", padding: 0.5 });
    map.createPane("junior");
    const juniorPane = map.getPane("junior");
    juniorPane.style.zIndex = "364";
    juniorPane.style.pointerEvents = "none";
    state.juniorRenderer = L.svg({ pane: "junior", padding: 0.5 });
    map.createPane("flat");
    const flatPane = map.getPane("flat");
    flatPane.style.zIndex = "350";
    flatPane.style.pointerEvents = "none";
    flatPane.style.opacity = "0";
    state.flatRenderer = L.canvas({ pane: "flat", padding: 0.5 });
    map.createPane("history");
    const historyPane = map.getPane("history");
    historyPane.style.zIndex = "380";
    historyPane.style.pointerEvents = "none";
    state.historyRenderer = L.svg({ pane: "history", padding: 0.75 });
    map.createPane("infra");
    const infraPane = map.getPane("infra");
    infraPane.style.zIndex = "390";
    state.infraRenderer = L.canvas({ pane: "infra", padding: 0.35 });
    map.createPane("trade");
    const tradePane = map.getPane("trade");
    tradePane.style.zIndex = "405";
    state.tradeRenderer = L.canvas({ pane: "trade", padding: 0.2 });
    map.createPane("sector");
    const sectorPane = map.getPane("sector");
    sectorPane.style.zIndex = "358";
    state.sectorFillRenderer = L.canvas({ pane: "sector", padding: 0.2 });
    // Occupied sectors keep an SVG renderer so the diagonal hatch can paint.
    state.sectorRenderer = L.svg({ pane: "sector", padding: 0.2 });
    map.createPane("sectorline");
    const sectorLinePane = map.getPane("sectorline");
    sectorLinePane.style.zIndex = "359";
    sectorLinePane.style.pointerEvents = "none";
    state.sectorLineRenderer = L.canvas({ pane: "sectorline", padding: 0.2 });
    map.createPane("sectorhit");
    const sectorHitPane = map.getPane("sectorhit");
    sectorHitPane.style.zIndex = "388";
    sectorHitPane.style.pointerEvents = "none";
    map.createPane("fog");
    const fogPane = map.getPane("fog");
    fogPane.style.zIndex = "480";
    fogPane.style.pointerEvents = "none";
    state.fogRenderer = L.canvas({ pane: "fog", padding: 0.15 });
    map.createPane("alliance");
    const alliancePane = map.getPane("alliance");
    // Above history (380) so bloc colour is not buried under the transfer/
    // occupation fills for annexed/occupied member provinces. When Alliances
    // is OFF this layer is removed, so history mint/pattern shows again.
    alliancePane.style.zIndex = "382";
    alliancePane.style.pointerEvents = "none";
    state.allianceRenderer = L.svg({ pane: "alliance", padding: 0.5 });
    map.createPane("religion");
    const religionPane = map.getPane("religion");
    // Above history for the same reason as alliances: religion colour must
    // show on annexed provinces, not be covered by the transfer fill.
    religionPane.style.zIndex = "384";
    religionPane.style.pointerEvents = "none";
    state.religionRenderer = L.svg({ pane: "religion", padding: 0.5 });
    map.createPane("photoBorders");
    const photoBorders = map.getPane("photoBorders");
    // Above plates, vassal stripes, occupation, alliances, and religion.
    // The outline tiles are the same light borders every other nation uses.
    const borderZ = window.NB_FILL && window.NB_FILL.borderPaneZ ? window.NB_FILL.borderPaneZ() : 386;
    photoBorders.style.zIndex = String(borderZ);
    photoBorders.style.pointerEvents = "none";
    map.createPane("flatBorders");
    const flatBorders = map.getPane("flatBorders");
    const flatBorderZ = window.NB_FILL && window.NB_FILL.flatBorderPaneZ ? window.NB_FILL.flatBorderPaneZ() : 387;
    flatBorders.style.zIndex = String(flatBorderZ);
    flatBorders.style.pointerEvents = "none";
    flatBorders.style.opacity = "0";
    state.borderRenderer = L.canvas({ pane: "flatBorders", padding: 0.5 });
    map.createPane("marks");
    const marksPane = map.getPane("marks");
    marksPane.style.zIndex = "360";
    marksPane.style.pointerEvents = "none";
    marksPane.style.opacity = "0";
    state.marksRenderer = L.svg({ pane: "marks", padding: 0.5 });
    map.zoomControl.setPosition("topleft");
    state.layers.terrain = makeTileLayer("terrain", "assets/empty.webp");
    state.layers.terrain.setUrl("tiles/terrain/{z}/{x}/{y}.webp?v=3");
    state.layers.political = makeTileLayer("political", "assets/empty.webp");
    installPoliticalHoles(state.layers.political);
    state.layers.depth = makeTileLayer("depth", "assets/empty.webp");
    state.layers.outlines = makeTileLayer("outlines", "assets/blank.webp", "photoBorders");
    L.control.scale({ imperial: false, metric: true, position: "bottomright", maxWidth: 160 }).addTo(map);
    installMinimap(map, meta);
    installLayers(map);
    state.labelLayer = L.layerGroup();
    map.on("zoom", function () {
      if (state.modeFrame) return;
      state.modeFrame = requestAnimationFrame(function () {
        state.modeFrame = 0;
        applyMode();
      });
    });
    map.on("movestart", function () { setMovingChrome(true); });
    map.on("moveend", function () { setMovingChrome(false); });
    map.on("moveend zoomend", refreshProvinceLabels);
    map.on("moveend zoomend", scheduleViewWork);
    map.fitBounds(state.imageBounds, {
      paddingTopLeft: [12, headerOffset() + 8],
      paddingBottomRight: [12, 12],
      animate: false,
    });
    applyMode();
    headerOffset();
    state.wrapShiftSig = wraps() ? viewShifts().join(",") : "";
    window.addEventListener("resize", function () {
      headerOffset();
      map.invalidateSize();
    });
  }

  function installLayers(map) {
    const Control = L.Control.extend({
      options: { position: "topright" },
      onAdd: function () {
        const el = L.DomUtil.create("div", "nb-layers");
        el.innerHTML =
          '<button type="button" class="nb-layers-toggle" aria-expanded="false" aria-controls="layer-panel">Layers</button>' +
          '<div id="layer-panel" class="nb-layers-panel" hidden>' +
          "<p>View</p>" +
          '<label><input type="radio" name="nb-view" value="auto" checked> Auto</label>' +
          '<label><input type="radio" name="nb-view" value="political"> Political</label>' +
          '<label><input type="radio" name="nb-view" value="terrain"> Terrain</label>' +
          '<label><input type="radio" name="nb-view" value="depth"> Depth</label>' +
          "<p>Overlays</p>" +
          '<label><input type="checkbox" data-overlay="borders" checked> Province borders</label>' +
          '<label><input type="checkbox" data-overlay="claims" checked> Claimed nations</label>' +
          '<label><input type="checkbox" data-overlay="occupied" checked> Occupied territory</label>' +
          '<label><input type=\"checkbox\" data-overlay=\"revolts\" checked> Revolts</label>' +
          '<label><input type=\"checkbox\" data-overlay=\"events\" checked> Events</label>' +
          '<label><input type="checkbox" data-overlay="sectors" checked> Sectors</label>' +
          '<label><input type="checkbox" data-overlay="alliances"> Alliances</label>' +
          '<label><input type="checkbox" data-overlay="religion"> Religion</label>' +
          '<label><input type="checkbox" data-overlay="markers" checked> Battles &amp; armies</label>' +
          '<label><input type="checkbox" data-overlay="infra" checked> Infrastructure</label>' +
          '<label><input type="checkbox" data-overlay="trade" checked> Trade routes</label>' +
          '<label><input type="checkbox" data-overlay="ids"> Province IDs</label>' +
          "</div>";
        L.DomEvent.disableClickPropagation(el);
        L.DomEvent.disableScrollPropagation(el);
        const panel = el.querySelector(".nb-layers-panel");
        const button = el.querySelector(".nb-layers-toggle");
        button.addEventListener("click", function () {
          const open = panel.hasAttribute("hidden");
          setLayersOpen(open);
        });
        el.querySelectorAll('input[name="nb-view"]').forEach(function (input) {
          input.addEventListener("change", function () {
            if (!input.checked) return;
            state.mode = input.value;
            applyMode();
          });
        });
        el.querySelectorAll("input[data-overlay]").forEach(function (input) {
          input.addEventListener("change", function () {
            state.overlays[input.dataset.overlay] = input.checked;
            if (input.dataset.overlay === "sectors" && !input.checked) {
              state.sectorHit = null;
              clearSectorHighlight();
            }
            applyMode();
            syncClaimVisibility();
            syncHistoryOverlays();
            syncInfraVisibility();
            syncTradeVisibility();
            renderSectors();
            renderVillages();
            renderAlliances();
            renderReligions();
            refreshProvinceLabels();
            if (wraps()) renderAtlas();
          });
        });
        if (wraps()) appendRoundControls(panel);
        return el;
      },
    });
    new Control().addTo(map);
  }

  function installMinimap(map, meta) {
    const Control = L.Control.extend({
      options: { position: "topright" },
      onAdd: function () {
        const root = L.DomUtil.create("div", "nb-minimap");
        root.innerHTML =
          '<button type="button" class="nb-mini-toggle" aria-expanded="true">Overview</button>' +
          '<div class="nb-mini-frame" aria-label="Overview map. Click or drag to move the main map.">' +
          '<img alt="" draggable="false" src="' + esc(meta.overview || "assets/overview.webp") + '">' +
          '<div class="nb-mini-rect"></div>' +
          '<div class="nb-mini-rect nb-mini-rect-b" hidden></div>' +
          "</div>";
        L.DomEvent.disableClickPropagation(root);
        L.DomEvent.disableScrollPropagation(root);
        const frame = root.querySelector(".nb-mini-frame");
        const rect = root.querySelector(".nb-mini-rect");
        const rectB = root.querySelector(".nb-mini-rect-b");
        const button = root.querySelector(".nb-mini-toggle");
        const image = root.querySelector("img");
        frame.style.aspectRatio = meta.width + " / " + meta.height;

        function collapsed(next) {
          root.classList.toggle("is-collapsed", next);
          button.setAttribute("aria-expanded", String(!next));
          frame.setAttribute("aria-hidden", String(next));
          if (!next) requestAnimationFrame(updateRect);
        }
        if (window.matchMedia("(max-width: 720px)").matches) collapsed(true);
        button.addEventListener("click", function (event) {
          L.DomEvent.stop(event);
          collapsed(!root.classList.contains("is-collapsed"));
        });

        function updateRect() {
          if (root.classList.contains("is-collapsed")) return;
          if (meta.wrap_x) {
            updateRectWrap();
            return;
          }
          const fw = frame.clientWidth;
          const fh = frame.clientHeight;
          if (!fw || !fh) return;
          const bounds = map.getBounds();
          const west = bounds.getWest();
          const east = bounds.getEast();
          const south = bounds.getSouth();
          const north = bounds.getNorth();
          let left = (west / meta.width) * fw;
          let top = (south / meta.height) * fh;
          let width = ((east - west) / meta.width) * fw;
          let height = ((north - south) / meta.height) * fh;
          if (width < 8) {
            left -= (8 - width) / 2;
            width = 8;
          }
          if (height < 8) {
            top -= (8 - height) / 2;
            height = 8;
          }
          left = Math.max(0, Math.min(left, fw - 4));
          top = Math.max(0, Math.min(top, fh - 4));
          width = Math.max(4, Math.min(width, fw - left));
          height = Math.max(4, Math.min(height, fh - top));
          rect.style.left = left + "px";
          rect.style.top = top + "px";
          rect.style.width = width + "px";
          rect.style.height = height + "px";
        }

        function placeMini(node, start, end, fw, top, height) {
          const left = (start / meta.width) * fw;
          const width = Math.max(4, ((end - start) / meta.width) * fw);
          node.hidden = false;
          node.style.left = Math.max(0, Math.min(left, fw - 4)) + "px";
          node.style.top = top + "px";
          node.style.width = Math.max(4, Math.min(width, fw - left)) + "px";
          node.style.height = height + "px";
        }

        function updateRectWrap() {
          const fw = frame.clientWidth;
          const fh = frame.clientHeight;
          if (!fw || !fh) return;
          const bounds = map.getBounds();
          const span = bounds.getEast() - bounds.getWest();
          const south = bounds.getSouth();
          const north = bounds.getNorth();
          let top = (south / meta.height) * fh;
          let height = ((north - south) / meta.height) * fh;
          if (height < 8) {
            top -= (8 - height) / 2;
            height = 8;
          }
          top = Math.max(0, Math.min(top, fh - 4));
          height = Math.max(4, Math.min(height, fh - top));
          if (span >= meta.width) {
            placeMini(rect, 0, meta.width, fw, top, height);
            rectB.hidden = true;
            return;
          }
          const start = wrapX(bounds.getWest(), meta.width);
          const end = start + span;
          if (end <= meta.width) {
            placeMini(rect, start, end, fw, top, height);
            rectB.hidden = true;
            return;
          }
          placeMini(rect, start, meta.width, fw, top, height);
          placeMini(rectB, 0, end - meta.width, fw, top, height);
        }

        function eventToWorld(event) {
          const box = frame.getBoundingClientRect();
          const u = (event.clientX - box.left) / box.width;
          const v = (event.clientY - box.top) / box.height;
          return {
            x: Math.min(meta.width, Math.max(0, u * meta.width)),
            y: Math.min(meta.height, Math.max(0, v * meta.height)),
          };
        }

        let drag = null;
        frame.addEventListener("pointerdown", function (event) {
          if (root.classList.contains("is-collapsed")) return;
          const world = eventToWorld(event);
          const center = map.getCenter();
          drag = {
            id: event.pointerId,
            sx: event.clientX,
            sy: event.clientY,
            start: world,
            center: { x: center.lng, y: center.lat },
            onRect: event.target === rect,
            moved: false,
          };
          frame.setPointerCapture(event.pointerId);
          event.preventDefault();
        });
        frame.addEventListener("pointermove", function (event) {
          if (!drag || event.pointerId !== drag.id) return;
          const dx = event.clientX - drag.sx;
          const dy = event.clientY - drag.sy;
          if (dx * dx + dy * dy > 9) drag.moved = true;
          if (!drag.moved) return;
          const world = eventToWorld(event);
          const nx = drag.center.x + (world.x - drag.start.x);
          const ny = drag.center.y + (world.y - drag.start.y);
          map.panTo([ny, nx], { animate: false });
        });
        function endDrag(event) {
          if (!drag || (event && event.pointerId !== drag.id)) return;
          const info = drag;
          drag = null;
          if (!info.moved && !info.onRect) {
            map.panTo([info.start.y, info.start.x], { animate: true });
          }
        }
        frame.addEventListener("pointerup", endDrag);
        frame.addEventListener("pointercancel", endDrag);
        map.on("move zoom resize", updateRect);
        image.addEventListener("load", updateRect);
        requestAnimationFrame(updateRect);
        return root;
      },
    });
    new Control().addTo(map);
  }

  function provinceAt(x, y) {
    const meta = state.meta;
    const lut = state.lut;
    if (meta && meta.wrap_x) return provinceAtWrapped(x, y);
    if (!lut || x < meta.hidden_west_of || y < 0 || x >= meta.width || y >= meta.height) return 0;
    const lx = Math.floor(x / meta.lookup_scale);
    const ly = Math.floor(y / meta.lookup_scale);
    if (lx < 0 || ly < 0 || lx >= meta.lookup_width || ly >= meta.lookup_height) return 0;
    if (lx * meta.lookup_scale < meta.hidden_west_of) return 0;
    const id = lut[ly * meta.lookup_width + lx] || 0;
    return state.provinces.has(id) ? id : 0;
  }

  function provinceAtWrapped(x, y) {
    const meta = state.meta;
    const lut = state.lut;
    x = wrapX(x, meta.width);
    if (!lut || y < 0 || y >= meta.height) return 0;
    const ly = Math.floor(y / meta.lookup_scale);
    const lx = tileX(Math.floor(x / meta.lookup_scale), meta.lookup_width);
    if (ly < 0 || ly >= meta.lookup_height) return 0;
    const id = lut[ly * meta.lookup_width + lx] || 0;
    if (!id || !state.provinces.has(id)) return 0;
    if (x < meta.hidden_west_of || lx * meta.lookup_scale < meta.hidden_west_of) {
      const fogState = (state.provinces.get(id) || {}).state;
      if (fogState !== "sighted" && fogState !== "charted" && fogState !== "explored") return 0;
    }
    return id;
  }

  function paintMask(canvas, ids, rgbaFor) {
    const lut = state.lut;
    const width = canvas.width;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const image = ctx.createImageData(width, canvas.height);
    const data = image.data;
    const flag = new Uint8Array(65536);
    ids.forEach(function (id) {
      if (id > 0 && id < flag.length) flag[id] = 1;
    });
    for (let i = 0; i < lut.length; i++) {
      const id = lut[i];
      if (!id || !flag[id]) continue;
      const color = rgbaFor(i, width);
      const offset = i * 4;
      data[offset] = color[0];
      data[offset + 1] = color[1];
      data[offset + 2] = color[2];
      data[offset + 3] = color[3];
    }
    ctx.putImageData(image, 0, 0);
  }

  function ensureOverlay(kind, canvas) {
    return new Promise(function (resolve) {
      canvas.toBlob(function (blob) {
        if (!blob) {
          resolve();
          return;
        }
        const url = URL.createObjectURL(blob);
        if (kind === "highlight") {
          if (!state.highlightLayer) {
            state.highlightLayer = L.imageOverlay(url, state.imageBounds, { interactive: false, opacity: state.mode === "terrain" ? 0 : 1, zIndex: 3 });
            state.highlightLayer.addTo(state.map);
          } else {
            state.highlightLayer.setUrl(url);
            if (!state.map.hasLayer(state.highlightLayer)) state.highlightLayer.addTo(state.map);
          }
          if (state.highlightUrl) URL.revokeObjectURL(state.highlightUrl);
          state.highlightUrl = url;
        } else {
          if (!state.claimLayer) {
            state.claimLayer = L.imageOverlay(url, state.imageBounds, { interactive: false, opacity: 1, zIndex: 2 });
          } else {
            state.claimLayer.setUrl(url);
          }
          if (state.claimUrl) URL.revokeObjectURL(state.claimUrl);
          state.claimUrl = url;
          syncClaimVisibility();
        }
        if (wraps()) syncImageCopies(kind);
        resolve();
      }, "image/png");
    });
  }

  function showHighlight(ids, rgb) {
    state.sectorHit = null;
    clearSectorHighlight();
    ids = (ids || []).filter(function (id) {
      return !isConcealed(id);
    });
    if (!state.lut || !ids.length) return;
    highlightCanvas.width = state.meta.lookup_width;
    highlightCanvas.height = state.meta.lookup_height;
    paintMask(highlightCanvas, ids, function () {
      return [rgb[0], rgb[1], rgb[2], 110];
    });
    ensureOverlay("highlight", highlightCanvas);
  }

  function clearHighlight() {
    state.activeNationId = null;
    state.sectorHit = null;
    clearSectorHighlight();
    if (state.highlightLayer && state.map.hasLayer(state.highlightLayer)) {
      state.map.removeLayer(state.highlightLayer);
    }
  }

  function paintClaims() {
    const ids = [];
    const claimed = new Set();
    state.claims.forEach(function (_name, id) {
      const nation = state.nationsById.get(Number(id));
      if (nation) claimed.add(nation.id);
    });
    state.provinces.forEach(function (prov, id) {
      if (!claimed.has(legalOwnerId(id, prov))) return;
      if (!isConcealed(id)) ids.push(id);
    });
    const claimSig = ids.join(",");
    if (claimSig === state.claimSig && state.claimLayer && state.map.hasLayer(state.claimLayer)) return;
    state.claimSig = claimSig;
    claimCanvas.width = state.meta.lookup_width;
    claimCanvas.height = state.meta.lookup_height;
    if (!ids.length) {
      if (state.claimLayer && state.map.hasLayer(state.claimLayer)) state.map.removeLayer(state.claimLayer);
      return;
    }
    const width = claimCanvas.width;
    paintMask(claimCanvas, ids, function (index) {
      const x = index % width;
      const y = (index / width) | 0;
      const stripe = ((x + y) & 7) < 3;
      return [188, 5, 1, stripe ? 150 : 40];
    });
    ensureOverlay("claims", claimCanvas);
  }

  function nationPoint(nation) {
    const feature = sectorIndex().get(nation.capital_province + "-A");
    if (feature) {
      const point = sectorMarkerPoint(feature);
      if (point) return point;
    }
    if (nation.capital_xy && nation.capital_xy.length === 2) return nation.capital_xy;
    const box = nation.bbox;
    return [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2];
  }

  function yieldLines(prov) {
    if (!window.NBYields || !prov) return null;
    return window.NBYields.linesFromMix(prov.mix);
  }

  function yieldHtml(prov) {
    const lines = yieldLines(prov);
    if (!lines) return "";
    return (
      '<p class="meta nb-yield">' +
      esc(lines.mine) +
      '</p><p class="meta nb-yield">' +
      esc(lines.lumber) +
      "</p>"
    );
  }

  function provinceFields(prov) {
    const mix = (prov.mix || [])
      .map(function (pair) {
        return labelTerrain(pair[0]) + " " + formatPct(pair[1]) + "%";
      })
      .join(", ");
    const water = prov.water ? labelWater(prov.water) : prov.coastal ? "Unknown" : "None";
    return (
      "<dl><dt>Terrain</dt><dd>" +
      esc(mix || labelTerrain(prov.terrain)) +
      "</dd><dt>River</dt><dd>" +
      (prov.river ? "Yes" : "No") +
      "</dd><dt>Coast</dt><dd>" +
      (prov.coastal ? "Yes" : "No") +
      "</dd><dt>Nearby water</dt><dd>" +
      esc(water) +
      "</dd></dl>" +
      yieldHtml(prov)
    );
  }

  function provinceHoverHtml(id, prov) {
    const lines = yieldLines(prov);
    if (!lines) return "";
    return (
      '<div class="nb-hover"><p class="nb-hover-title">' +
      esc(provinceTitle(id)) +
      "</p><p>" +
      esc(lines.mine) +
      "</p><p>" +
      esc(lines.lumber) +
      "</p></div>"
    );
  }

  function closeProvinceTip() {
    if (state.provinceTip && state.map && state.map.hasLayer(state.provinceTip)) {
      state.map.removeLayer(state.provinceTip);
    }
    state.provinceTipId = null;
  }

  function onMapHover(event) {
    if (!state.map || !state.meta || !state.lut || !window.NBYields) return;
    const hit = event.containerPoint && placeHitAt(event.containerPoint);
    if (hit && hit.title) {
      if (!state.provinceTip) {
        state.provinceTip = L.tooltip({
          className: "nb-tip nb-province-tip",
          direction: "top",
          offset: [0, -12],
          opacity: 1,
          sticky: true,
        });
      }
      if (state.provinceTipId !== hit.title) {
        state.provinceTip.setContent(esc(hit.title));
        state.provinceTipId = hit.title;
      }
      state.provinceTip.setLatLng(event.latlng);
      if (!state.map.hasLayer(state.provinceTip)) state.provinceTip.addTo(state.map);
      return;
    }
    if (state.popupOpen) {
      closeProvinceTip();
      return;
    }
    const x = event.latlng.lng;
    const y = event.latlng.lat;
    if (x < state.meta.hidden_west_of || concealedSeaAt(x, y)) {
      closeProvinceTip();
      return;
    }
    const id = provinceAt(x, y);
    if (!id || isConcealed(id)) {
      closeProvinceTip();
      return;
    }
    const prov = state.provinces.get(id);
    const html = prov ? provinceHoverHtml(id, prov) : "";
    if (!html) {
      closeProvinceTip();
      return;
    }
    if (!state.provinceTip) {
      state.provinceTip = L.tooltip({
        className: "nb-tip nb-province-tip",
        direction: "top",
        offset: [0, -12],
        opacity: 1,
        sticky: true,
      });
    }
    if (state.provinceTipId !== id) {
      state.provinceTip.setContent(html);
      state.provinceTipId = id;
    }
    state.provinceTip.setLatLng(event.latlng);
    if (!state.map.hasLayer(state.provinceTip)) state.provinceTip.addTo(state.map);
  }

  function claimOf(nation) {
    if (!nation) return null;
    return state.claims.get(String(nation.id)) || null;
  }

  function loadCapitalNames(text) {
    const names = new Map();
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line) return;
        const parts = line.split(",");
        if (parts.length < 4 || parts[3].trim().toLowerCase() !== "capital") return;
        const province = Number(parts[1]);
        const name = parts[2].trim();
        if (!isFinite(province) || !name) return;
        names.set(province, name);
      });
    return names;
  }

  function loadSettlementRows(text) {
    const rows = [];
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line) return;
        const parts = line.split(",");
        if (parts.length < 6) return;
        const province = Number(parts[1]);
        const name = parts[2].trim();
        const type = parts[3].trim().toLowerCase();
        const sector = parts[5].trim();
        if (!isFinite(province) || !name || !sector) return;
        rows.push({ province: province, name: name, type: type, sector: sector });
      });
    return rows;
  }

  function loadBuildings(text) {
    const rows = [];
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line.trim()) return;
        const parts = line.split(",");
        if (parts.length < 6) return;
        const nation = parts[0].trim();
        const province = Number(parts[1]);
        const sector = parts[2].trim();
        const building = parts[3].trim().toLowerCase();
        const cycle = Number(parts[4]);
        const status = parts[5].trim().toLowerCase();
        if (!nation || !isFinite(province) || !sector || building !== "fort") return;
        rows.push({
          nation: nation,
          province: province,
          sector: sector,
          building: building,
          cycle: isFinite(cycle) ? cycle : 0,
          status: status === "building" ? "building" : "done",
        });
      });
    return rows;
  }

  function loadAlliances(text) {
    const rows = [];
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line.trim()) return;
        const parts = line.split(",");
        if (parts.length < 3) return;
        const bloc = parts[0].trim();
        const nation = parts[1].trim();
        const role = parts[2].trim().toLowerCase();
        if (!bloc || !nation) return;
        const accept = window.NB_FILL && window.NB_FILL.acceptedAllianceRole;
        if (accept) {
          if (!accept(role)) return;
        } else if (role !== "leader" && role !== "ally" && role !== "vassal" && role !== "tributary" && role !== "protectorate") {
          return;
        }
        rows.push({ bloc: bloc, nation: nation, role: role });
      });
    return rows;
  }

  const ALLIANCE_COLORS = ["#2f6fbe", "#c45c26", "#1f8a70", "#8a4baf", "#b08900", "#a33b55", "#3d6b9a", "#6b7c3a", "#9a5b3c", "#3f6f8a"];

  function allianceColor(bloc) {
    let hash = 0;
    const text = String(bloc || "");
    for (let i = 0; i < text.length; i++) hash = (hash * 33 + text.charCodeAt(i)) >>> 0;
    return ALLIANCE_COLORS[hash % ALLIANCE_COLORS.length];
  }

  function currentAlliances() {
    if (state.historyView) return state.historyView.alliances || [];
    return state.alliances || [];
  }

  function dropPoliticsCache() {
    const alliances = currentAlliances();
    const renames = state.historyView ? state.historyView.renames : null;
    if (state.politicsAlliances === alliances && state.politicsRenames === renames) return false;
    state.politicsAlliances = alliances;
    state.politicsRenames = renames;
    state.nationNameMap = null;
    state.allianceById = null;
    state.allianceLeaders = null;
    state.colorById = null;
    return true;
  }

  function nationNameIndex() {
    dropPoliticsCache();
    if (state.nationNameMap) return state.nationNameMap;
    const map = new Map();
    state.nations.forEach(function (nation) {
      if (nation.short_name && !map.has(nation.short_name)) map.set(nation.short_name, nation);
    });
    state.nations.forEach(function (nation) {
      function add(name) {
        if (!name || map.has(name)) return;
        map.set(name, nation);
      }
      add(String(nation.name || ""));
      add(String(nation.name || "").replace(/\s*\([^)]*\)\s*$/, ""));
      (nation.former_names || []).forEach(function (name) {
        add(String(name));
      });
    });
    const renames = (state.historyView && state.historyView.renames) || {};
    Object.keys(renames).forEach(function (id) {
      const name = renames[id];
      if (!name || map.has(name)) return;
      const nation = state.nationsById.get(Number(id));
      if (nation) map.set(name, nation);
    });
    if (!map.has("Telith") && map.has("Valenia")) map.set("Telith", map.get("Valenia"));
    state.nationNameMap = map;
    return map;
  }

  function allianceIndex() {
    dropPoliticsCache();
    if (state.allianceById) return state.allianceById;
    const byId = new Map();
    const leaders = new Map();
    const api = window.NB_FILL;
    if (api && api.indexMemberships) {
      const built = api.indexMemberships(currentAlliances(), function (row) {
        const named = nationByName(row.nation);
        return named ? named.id : null;
      });
      Object.keys(built.byKey).forEach(function (key) {
        byId.set(Number(key), built.byKey[key]);
      });
      Object.keys(built.leaders).forEach(function (bloc) {
        const name = built.leaders[bloc];
        leaders.set(bloc, { name: name, nation: nationByName(name) });
      });
    }
    state.allianceById = byId;
    state.allianceLeaders = leaders;
    return byId;
  }

  function membershipsOf(nation) {
    if (!nation) return [];
    return allianceIndex().get(nation.id) || [];
  }

  function leaderEntry(bloc) {
    allianceIndex();
    return (state.allianceLeaders && state.allianceLeaders.get(bloc)) || null;
  }

  // A subject is still integrating: vassal, tributary, and protectorate keep
  // the leader's colour with stripes, including when the nation is also in
  // another bloc. Land the leader already owns, including an annexed nation,
  // stays solid.
  function unionLeader(nation) {
    const api = window.NB_FILL;
    const subject = api && api.subjectMembership ? api.subjectMembership(membershipsOf(nation)) : null;
    if (!subject) return null;
    const entry = leaderEntry(subject.bloc);
    const leader = entry && entry.nation;
    if (!leader || leader.id === nation.id) return null;
    return leader;
  }

  function allianceLine(nation) {
    const rows = membershipsOf(nation);
    if (!rows.length) return "";
    const api = window.NB_FILL;
    return rows
      .map(function (row) {
        let leaderName = "";
        if (row.role !== "leader") {
          const entry = leaderEntry(row.bloc);
          if (entry && entry.name && entry.name !== row.nation) leaderName = entry.name;
        }
        const phrase = api && api.allianceRolePhrase ? api.allianceRolePhrase(row.role, leaderName) : row.role;
        return '<p class="meta">' + esc(row.bloc) + " · " + esc(phrase) + "</p>";
      })
      .join("");
  }

  function allianceLegendItems() {
    const byBloc = {};
    const order = [];
    (currentAlliances() || []).forEach(function (row) {
      if (!row || !row.bloc) return;
      if (!byBloc[row.bloc]) {
        byBloc[row.bloc] = { leader: null };
        order.push(row.bloc);
      }
      if (row.role === "leader") byBloc[row.bloc].leader = row.nation;
    });
    return order
      .map(function (bloc) {
        const leader = byBloc[bloc].leader;
        return (
          '<li><i class="swatch" style="background:' +
          allianceColor(bloc) +
          '"></i>' +
          esc(bloc) +
          (leader ? " — led by " + esc(leader) : "") +
          "</li>"
        );
      })
      .join("");
  }

  function syncAllianceLegend() {
    const list = document.getElementById("legend-alliances");
    if (list) list.innerHTML = allianceLegendItems();
  }

  function nationByName(name) {
    const want = String(name || "").trim();
    if (!want) return null;
    return nationNameIndex().get(want) || null;
  }

  function capitalPlaceName(nation) {
    if (!nation) return "";
    const named = state.capitalNames && state.capitalNames.get(nation.capital_province);
    return named || nation.short_name;
  }

  function displayShortName(nation) {
    if (!nation) return "";
    const view = state.historyView;
    if (view && view.renames && view.renames[nation.id]) return view.renames[nation.id];
    return nation.short_name;
  }

  function nationLabel(nation) {
    if (!nation) return "";
    const claim = claimOf(nation);
    if (!claim) return displayShortName(nation);
    return displayShortName(nation) + " (" + claim.short + ")";
  }

  function buildLedger() {
    if (state.slotsData) return Promise.resolve(state.slotsData);
    if (state.buildLedgerPromise) return state.buildLedgerPromise;
    state.buildLedgerPromise = loadJson("data/province_slots.json", null, true).then(function (data) {
      state.slotsData = data;
      return data;
    });
    return state.buildLedgerPromise;
  }

  function settlementWords(level) {
    if (level === "city" || level === "town" || level === "village") return level;
    if (level == null || level === "") return "";
    return String(level);
  }

  function limitNumbers(spec) {
    let built = null;
    let max = null;
    if (spec && typeof spec === "object") {
      if (spec.built != null && spec.built !== "" && isFinite(Number(spec.built))) built = Number(spec.built);
      if (spec.max != null && spec.max !== "" && isFinite(Number(spec.max))) max = Number(spec.max);
    } else if (spec != null && spec !== "" && isFinite(Number(spec))) {
      max = Number(spec);
    }
    return { built: built, max: max };
  }

  function slotsMount(id) {
    const prov = state.provinces.get(id);
    if (!provinceIsPublic(id, prov) || isConcealed(id)) return "";
    scheduleBuildSlots(id);
    return '<div class="nb-build" data-build="' + id + '">Loading building limits…</div>';
  }

  function scheduleBuildSlots(id) {
    const prov = state.provinces.get(id);
    if (!provinceIsPublic(id, prov) || isConcealed(id)) return;
    window.setTimeout(function () {
      fillBuildSlots(id);
    }, 0);
  }

  function fillBuildSlots(id) {
    buildLedger().then(function (data) {
      const node = document.querySelector('.nb-build[data-build="' + id + '"]');
      if (!node) return;
      const prov = state.provinces.get(id);
      if (!provinceIsPublic(id, prov) || isConcealed(id)) {
        node.remove();
        return;
      }
      if (!data) {
        node.textContent = "Building limits could not be loaded.";
        return;
      }
      const row = data.provinces && data.provinces[String(id)];
      if (!row) {
        node.remove();
        return;
      }
      const largest = settlementWords(row.largest_settlement);
      const limits = row.limits && typeof row.limits === "object" ? row.limits : null;
      let html = "";
      if (largest) html += '<p class="meta">Largest settlement: ' + esc(largest) + "</p>";
      const types = limits ? Object.keys(limits) : [];
      if (types.length) {
        html += "<ul>";
        types.forEach(function (type) {
          const count = limitNumbers(limits[type]);
          if (count.built != null) count.built = builtAtView(id, type, count.built);
          if (count.built == null && count.max == null) return;
          let line = esc(String(type));
          if (count.built != null && count.max != null) line += " " + count.built + "/" + count.max;
          else if (count.max != null) line += " up to " + count.max;
          else line += " " + count.built;
          html += "<li>" + line + "</li>";
        });
        html += "</ul>";
      }
      if (!html) {
        node.remove();
        return;
      }
      const viewLabel = state.historyView && state.historyView.label;
      const cycle = data.meta && data.meta.cycle != null ? data.meta.cycle : "";
      const asof = viewLabel || (cycle !== "" ? "Cycle " + cycle : "");
      if (asof) html += '<p class="meta nb-asof">Building limits as of ' + esc(asof) + "</p>";
      node.innerHTML = html;
    });
  }

  function loadProvinceNames(text) {
    const names = new Map();
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line.trim()) return;
        const comma = line.indexOf(",");
        if (comma < 1) return;
        const id = Number(line.slice(0, comma).trim());
        const name = line.slice(comma + 1).trim();
        if (!isFinite(id) || !name) return;
        names.set(id, name);
      });
    return names;
  }

  function loadFlags(data) {
    const flags = new Map();
    if (!data || typeof data !== "object") return flags;
    Object.keys(data).forEach(function (key) {
      const src = String(data[key] || "");
      if (!src || src.indexOf("..") >= 0) return;
      flags.set(String(key), src);
    });
    return flags;
  }

  function flagSrc(nation) {
    if (!nation || !state.flags) return "";
    return state.flags.get(String(nation.id)) || "";
  }

  function flagHtml(nation) {
    const src = flagSrc(nation);
    if (!src) return "";
    return '<img class="nb-flag" alt="" width="36" height="24" loading="lazy" decoding="async" src="' + esc(src) + '">';
  }

  function subtitleHtml(nation) {
    if (!nation || !nation.subtitle) return "";
    return '<p class="nb-subtitle">' + esc(nation.subtitle) + "</p>";
  }

  function provinceTitle(id) {
    const named = state.provinceNames && state.provinceNames.get(Number(id));
    return named ? named + " (Province " + id + ")" : "Province " + id;
  }

  function religionLine(provinceId, prov) {
    if (!state.overlays.religion) return "";
    const row = religionOfProvince(provinceId, prov);
    if (!row) return "";
    const details = state.religionDetails && state.religionDetails[row.name];
    let html = '<p class="meta">Religion: ' + esc(row.name) + "</p>";
    if (details) {
      if (details.perk) html += '<p class="meta">Perk: ' + esc(details.perk) + "</p>";
      if (details.debuff) html += '<p class="meta">Debuff: ' + esc(details.debuff) + "</p>";
    }
    return html;
  }

  function appliedProvinceIds(nationId) {
    const rows = [];
    state.provinces.forEach(function (prov, id) {
      if (!provinceIsPublic(id, prov) || isConcealed(id)) return;
      const owner = legalOwnerId(id, prov);
      const occ = occupationOf(id);
      rows.push({ id: id, owner: owner, occupier: occ ? occ.occupier : null });
    });
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const extras = window.NB_FILL && window.NB_FILL.confederationHoldings ? window.NB_FILL.confederationHoldings(cycle) : [];
    if (window.NB_FILL && window.NB_FILL.territoryIds) {
      return window.NB_FILL.territoryIds({ nationId: nationId, rows: rows, extras: extras });
    }
    return [];
  }

  function appliedArea(ids) {
    let area = 0;
    (ids || []).forEach(function (id) {
      const prov = state.provinces.get(id);
      const value = prov && prov.area_km2;
      if (value != null && isFinite(Number(value))) area += Number(value);
    });
    return area;
  }

  function territoryLine(nation) {
    const ids = appliedProvinceIds(nation.id);
    const count = ids.length;
    const cycle = state.historyView && state.historyView.cycle != null ? state.historyView.cycle : null;
    let text = count + (count === 1 ? " province" : " provinces") + " · " + fmtArea(appliedArea(ids));
    if (cycle != null) text += " · Cycle " + cycle;
    return text;
  }

  function confederationLine(nation) {
    if (!nation || !window.NB_FILL || !window.NB_FILL.confederationHoldings) return "";
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const rows = window.NB_FILL.confederationHoldings(cycle).filter(function (row) {
      return row.partner === nation.id;
    });
    if (!rows.length) return "";
    const names = rows.map(function (row) {
      return row.hall;
    });
    return '<p class="meta">' + esc(names.join(" and ") + " confederation") + "</p>";
  }

  function nationHtml(nation, provinceId) {
    const shownId = state.provinces.has(provinceId) ? provinceId : nation.capital_province;
    const prov = state.provinces.get(shownId);
    const claim = claimOf(nation);
    const named = capitalPlaceName(nation);
    const distinct = named && named.toLowerCase() !== nation.short_name.toLowerCase();
    const capitalLine = (distinct ? esc(named) + " · " : "") + "Province " + nation.capital_province;
    return (
      '<div class="nb-pop"><h2>' +
      flagHtml(nation) +
      '<i style="background:' +
      esc(nationColor(nation.id)) +
      '"></i>' +
      esc(nationLabel(nation)) +
      "</h2>" +
      subtitleHtml(nation) +
      '<p class="tier">' +
      esc(labelTier(nation.tier)) +
      "</p>" +
      allianceLine(nation) +
      confederationLine(nation) +
      religionLine(shownId, prov) +
      '<p class="meta">' +
      territoryLine(nation) +
      '</p><p class="meta">Capital: ' +
      capitalLine +
      "</p>" +
(claim ? '<div class="claim">Claimed by ' + esc(claim.player) + "</div>" : "") +
      colonyLine(provinceId) +
      occupationSentence(provinceId) +
      revoltSentence(provinceId) +
      eventSentence(provinceId) +
      (prov
        ? '<hr><p class="meta">' +
          esc(provinceTitle(shownId)) +
          " · " +
          fmtArea(prov.area_km2) +
          "</p>" +
          provinceFields(prov)
        : "") +
      slotsMount(shownId) +
      "</div>"
    );
  }

  function unclaimedHtml(id, prov) {
    return (
      '<div class="nb-pop"><h2>Unclaimed</h2><p class="meta">' +
      esc(provinceTitle(id)) +
      " · " +
      fmtArea(prov.area_km2) +
      "</p>" +
      colonyLine(id) +
      occupationSentence(id) +
      revoltSentence(id) +
      eventSentence(id) +
      provinceFields(prov) +
      slotsMount(id) +
      "</div>"
    );
  }

  function turnNation(provinceId) {
    const id = Number(provinceId);
    if (!id) return null;
    const prov = state.provinces.get(id);
    const owner = legalOwnerId(id, prov);
    if (owner == null || owner === "") return null;
    return state.nationsById.get(Number(owner)) || null;
  }

  function hideFlagCard() {
    state.flagProvinceId = null;
    const card = document.getElementById("flag-card");
    if (!card) return;
    card.hidden = true;
    card.classList.remove("is-expanded");
  }

  function placeFlagCard() {
    const card = document.getElementById("flag-card");
    if (!card || card.hidden) return;
    const phone = window.matchMedia("(max-width: 720px)").matches;
    const top = phone ? "calc(var(--header-h) + 78px)" : "calc(var(--header-h) + 96px)";
    const spots = [
      { left: "max(12px, env(safe-area-inset-left))", right: "auto", top: top, bottom: "auto" },
      { left: "auto", right: "max(12px, env(safe-area-inset-right))", top: top, bottom: "auto" },
      { left: "max(12px, env(safe-area-inset-left))", right: "auto", top: "auto", bottom: "calc(92px + env(safe-area-inset-bottom))" },
      { left: "auto", right: "max(12px, env(safe-area-inset-right))", top: "auto", bottom: "calc(92px + env(safe-area-inset-bottom))" },
    ];
    function apply(spot) {
      card.style.left = spot.left;
      card.style.right = spot.right;
      card.style.top = spot.top;
      card.style.bottom = spot.bottom;
    }
    const pop = document.querySelector(".leaflet-popup");
    if (!pop) {
      apply(spots[0]);
      return;
    }
    const box = pop.getBoundingClientRect();
    const popup = { left: box.left - 10, right: box.right + 10, top: box.top - 10, bottom: box.bottom + 10 };
    let best = spots[0];
    let bestArea = Infinity;
    spots.forEach(function (spot) {
      apply(spot);
      const rect = card.getBoundingClientRect();
      const width = Math.min(rect.right, popup.right) - Math.max(rect.left, popup.left);
      const height = Math.min(rect.bottom, popup.bottom) - Math.max(rect.top, popup.top);
      const area = width > 0 && height > 0 ? width * height : 0;
      if (area < bestArea) {
        bestArea = area;
        best = spot;
      }
    });
    apply(best);
  }

  function showFlagCard(nation, provinceId) {
    if (arguments.length > 1) state.flagProvinceId = provinceId ? Number(provinceId) : null;
    const src = flagSrc(nation);
    if (!src) {
      const card = document.getElementById("flag-card");
      if (card) {
        card.hidden = true;
        card.classList.remove("is-expanded");
      }
      return;
    }
    let card = document.getElementById("flag-card");
    if (!card) {
      card = document.createElement("aside");
      card.id = "flag-card";
      card.className = "nb-flag-card";
      card.setAttribute("aria-label", "Nation flag");
      card.innerHTML = '<button type="button" class="nb-flag-card-close" aria-label="Close flag">×</button><img alt=""><p></p>';
      card.addEventListener("click", function (event) {
        if (event.target.closest(".nb-flag-card-close")) {
          hideFlagCard();
          return;
        }
        if (window.matchMedia("(max-width: 720px)").matches) card.classList.toggle("is-expanded");
        placeFlagCard();
      });
      document.body.appendChild(card);
    }
    const same = card.getAttribute("data-nation") === String(nation.id) && !card.hidden;
    card.setAttribute("data-nation", String(nation.id));
    const img = card.querySelector("img");
    if (img.getAttribute("src") !== src) img.setAttribute("src", src);
    img.alt = "";
    card.querySelector("p").textContent = nationLabel(nation);
    if (!same) card.classList.remove("is-expanded");
    card.hidden = false;
    window.requestAnimationFrame(placeFlagCard);
    window.setTimeout(placeFlagCard, 280);
  }

  function refreshFlagCard() {
    if (state.flagProvinceId) {
      showFlagCard(turnNation(state.flagProvinceId), state.flagProvinceId);
      return;
    }
    const card = document.getElementById("flag-card");
    if (!card || card.hidden) return;
    const nation = state.nationsById.get(Number(card.getAttribute("data-nation")));
    if (!nation || !flagSrc(nation)) {
      hideFlagCard();
      return;
    }
    card.querySelector("p").textContent = nationLabel(nation);
  }

  function openPlacePopup(latlng, html, nationId, provinceId) {
    openPopup(latlng, html);
    const fromTurn = provinceId ? turnNation(provinceId) : null;
    const fallback = nationId == null || nationId === "" ? null : state.nationsById.get(Number(nationId));
    showFlagCard(fromTurn || fallback, provinceId || null);
  }

  function openPopup(latlng, html) {
    const pad = headerOffset();
    const maxWidth = Math.min(340, Math.max(220, window.innerWidth - 40));
    L.popup({
      className: "nb-popup",
      maxWidth: maxWidth,
      autoPanPaddingTopLeft: L.point(16, pad + 12),
      autoPanPaddingBottomRight: L.point(16, 78),
    })
      .setLatLng(latlng)
      .setContent(html)
      .openOn(state.map);
  }

  function setNationHash(nation) {
    if (nation) {
      const next = "#nation=" + encodeURIComponent(displayShortName(nation));
      if (location.hash !== next) history.replaceState(null, "", next);
    } else if (location.hash.indexOf("#nation=") === 0) {
      history.replaceState(null, "", location.pathname + location.search);
    }
  }

  function flyToBox(box, maxZoom) {
    const bounds = L.latLngBounds([box[1], box[0]], [box[3], box[2]]);
    const mini = document.querySelector(".nb-minimap");
    const right = mini && !mini.classList.contains("is-collapsed") ? mini.offsetWidth + 24 : 20;
    state.map.fitBounds(bounds, {
      paddingTopLeft: [20, headerOffset() + 12],
      paddingBottomRight: [right, 84],
      maxZoom: maxZoom,
      animate: true,
    });
  }

  function flyToNation(nation) {
    flyToBox(nation.bbox, 5);
  }

  function provinceIsPublic(id, prov) {
    if (!prov || !state.meta) return false;
    if (state.meta.wrap_x && prov.state && prov.state !== "hidden") return state.provinces.has(id);
    if (prov.bbox && prov.bbox[0] < state.meta.hidden_west_of) return false;
    if (prov.xy && prov.xy[0] < state.meta.hidden_west_of) return false;
    return state.provinces.has(id);
  }

  function provinceFill(prov) {
    if (prov.nation_id && state.nationsById.has(prov.nation_id)) {
      return hexToRgb(nationColor(prov.nation_id));
    }
    return [230, 230, 234];
  }

  function selectProvince(id, options) {
    options = options || {};
    const prov = state.provinces.get(id);
    if (!provinceIsPublic(id, prov) || !prov.bbox || !prov.xy || isConcealed(id)) return;
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const partnerNation = state.nationsById.get(236);
    const confed = window.NB_FILL && window.NB_FILL.confederationFill
      ? window.NB_FILL.confederationFill({
          cycle: cycle,
          provinceId: id,
          partnerColor: partnerNation ? partnerNation.color : null,
        })
      : null;
    if (confed && confed.partnerId && state.nationsById.has(confed.partnerId)) {
      selectNation(state.nationsById.get(confed.partnerId), {
        fly: false,
        popup: !!options.popup,
        provinceId: id,
        latlng: L.latLng(prov.xy[1], prov.xy[0]),
        hash: options.hash,
      });
      if (options.fly) flyToBox(prov.bbox, 6);
      return;
    }
    const colony = colonyOf(id);
    const owner = legalOwnerId(id, prov);
    const nation = colony
      ? state.nationsById.get(colony.owner)
      : owner && state.nationsById.get(owner);
    showHighlight([id], nation ? hexToRgb(nationColor(nation.id)) : provinceFill(prov));
    setNationHash(null);
    if (options.fly) flyToBox(prov.bbox, 6);
    if (options.popup) {
      const latlng = L.latLng(prov.xy[1], prov.xy[0]);
      openPopup(latlng, nation ? nationHtml(nation, id) : unclaimedHtml(id, prov));
      showFlagCard(nation, id);
    }
  }

  function refreshProvinceLabels() {
    const map = state.map;
    if (!map || !state.labelLayer) return;
    state.labelLayer.clearLayers();
    const enabled = state.overlays.ids && map.getZoom() >= (CFG.provinceLabelMinZoom || 5);
    if (!enabled) {
      if (map.hasLayer(state.labelLayer)) map.removeLayer(state.labelLayer);
      return;
    }
    if (!map.hasLayer(state.labelLayer)) state.labelLayer.addTo(map);
    const bounds = map.getBounds();
    const west = bounds.getWest();
    const east = bounds.getEast();
    const south = bounds.getSouth();
    const north = bounds.getNorth();
    let drawn = 0;
    state.provinces.forEach(function (prov, id) {
      if (drawn >= 180) return;
      if (!provinceIsPublic(id, prov) || !prov.xy || !prov.bbox) return;
      const box = prov.bbox;
      if (box[2] < west || box[0] > east || box[3] < south || box[1] > north) return;
      const label = String(id);
      const width = Math.max(22, label.length * 8 + 8);
      const marker = L.marker([prov.xy[1], prov.xy[0]], {
        icon: L.divIcon({
          className: "prov-id-label",
          html: "<span>" + label + "</span>",
          iconSize: [width, 16],
          iconAnchor: [Math.round(width / 2), 8],
        }),
        interactive: false,
        keyboard: false,
      });
      marker.addTo(state.labelLayer);
      drawn += 1;
    });
    const works = (state.historyView && state.historyView.works) || [];
    works.forEach(function (work) {
      if (drawn >= 180) return;
      const box = work.bbox;
      if (!box || box[2] < west || box[0] > east || box[3] < south || box[1] > north) return;
      const label = String(work.id);
      const width = Math.max(22, label.length * 8 + 8);
      L.marker([work.centroid[1], work.centroid[0]], {
        icon: L.divIcon({
          className: "prov-id-label",
          html: "<span>" + label + "</span>",
          iconSize: [width, 16],
          iconAnchor: [Math.round(width / 2), 8],
        }),
        interactive: false,
        keyboard: false,
      }).addTo(state.labelLayer);
      drawn += 1;
    });
  }

  function selectNation(nation, options) {
    options = options || {};
    state.activeNationId = nation.id;
    showHighlight(appliedProvinceIds(nation.id), hexToRgb(nationColor(nation.id)));
    if (options.hash !== false) setNationHash(nation);
    if (options.fly) flyToNation(nation);
    if (options.popup) {
      const xy = options.latlng
        ? [options.latlng.lng, options.latlng.lat]
        : nationPoint(nation);
      const latlng = options.latlng || L.latLng(xy[1], xy[0]);
      const provinceId = options.provinceId || provinceAt(latlng.lng, latlng.lat) || nation.capital_province;
      openPopup(latlng, nationHtml(nation, provinceId));
      const owner = turnNation(provinceId);
      showFlagCard(owner || nation, provinceId);
    }
  }

  function nationAliases(nation) {
    const names = [nation.short_name, displayShortName(nation), nation.name, capitalPlaceName(nation)].concat(nation.former_names || []);
    const claim = claimOf(nation);
    if (claim) names.push(claim.short, claim.player, nationLabel(nation));
    return names;
  }

  function findNation(token) {
    let raw = token;
    try {
      raw = decodeURIComponent(token);
    } catch (err) {
      raw = token;
    }
    raw = String(raw || "").trim();
    if (!raw) return null;
    if (/^\d+$/.test(raw) && state.nationsById.has(Number(raw))) return state.nationsById.get(Number(raw));
    const query = raw.toLowerCase();
    return (
      state.nations.find(function (nation) {
        return nationAliases(nation).some(function (name) {
          return String(name).toLowerCase() === query;
        });
      }) || null
    );
  }

  function nationFromHash() {
    const match = location.hash.match(/^#nation=(.+)$/);
    if (!match) return null;
    return findNation(match[1]);
  }

  function openHash(fly) {
    const nation = nationFromHash();
    if (!nation) return;
    const input = document.getElementById("nation-search");
    input.value = nationLabel(nation);
    selectNation(nation, { fly: fly !== false, popup: true, hash: false });
  }

  function setupSearch() {
    const input = document.getElementById("nation-search");
    const results = document.getElementById("search-results");
    let active = 0;
    let current = [];

    function hide() {
      results.hidden = true;
      results.innerHTML = "";
      current = [];
    }

    function render(list) {
      results.innerHTML = "";
      current = list;
      active = 0;
      if (!list.length) {
        results.hidden = true;
        return;
      }
      list.forEach(function (entry, index) {
        const item = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        if (entry.kind === "province") {
          button.textContent = entry.title ? entry.title + " (Province " + entry.id + ")" : "Province " + entry.id;
          const tier = document.createElement("span");
          tier.className = "tier";
tier.textContent = provinceSearchLabel(entry.id, entry.prov);
          button.appendChild(tier);
        } else if (entry.kind === "work") {
          button.textContent = entry.work.id + " · " + entry.work.name;
          const tier = document.createElement("span");
          tier.className = "tier";
          tier.textContent = workTypeLabel(entry.work.type);
          button.appendChild(tier);
        } else {
          const capital = capitalPlaceName(entry.nation);
          const distinct = capital && capital.toLowerCase() !== entry.nation.short_name.toLowerCase();
          button.textContent = distinct ? capital + " · " + nationLabel(entry.nation) : nationLabel(entry.nation);
          const tier = document.createElement("span");
          tier.className = "tier";
          tier.textContent = labelTier(entry.nation.tier);
          button.appendChild(tier);
          if (state.claims.has(String(entry.nation.id))) {
            const taken = document.createElement("span");
            taken.className = "taken";
            taken.textContent = "Taken";
            button.appendChild(taken);
          }
          const src = flagSrc(entry.nation);
          if (src) {
            const flag = document.createElement("img");
            flag.className = "nb-flag";
            flag.alt = "";
            flag.width = 36;
            flag.height = 24;
            flag.loading = "lazy";
            flag.decoding = "async";
            flag.src = src;
            button.insertBefore(flag, button.firstChild);
          }
        }
        if (index === 0) button.classList.add("is-active");
        button.addEventListener("click", function () {
          choose(entry);
        });
        item.appendChild(button);
        results.appendChild(item);
      });
      results.hidden = false;
    }

    function move(delta) {
      if (!current.length) return;
      active = (active + delta + current.length) % current.length;
      Array.prototype.forEach.call(results.querySelectorAll("button"), function (button, index) {
        button.classList.toggle("is-active", index === active);
      });
      const chosen = results.querySelectorAll("button")[active];
      if (chosen) chosen.scrollIntoView({ block: "nearest" });
    }

    function choose(entry) {
      hide();
      if (entry.kind === "province") {
        input.value = entry.title || String(entry.id);
        selectProvince(entry.id, { fly: true, popup: true });
        return;
      }
if (entry.kind === "work") {
        input.value = String(entry.work.id);
        showWork(entry.work, entry.index);
        return;
      }
      input.value = nationLabel(entry.nation);
      selectNation(entry.nation, { fly: true, popup: true, provinceId: entry.nation.capital_province });
    }

    input.addEventListener("input", function () {
      const query = input.value.trim().toLowerCase();
      if (!query) {
        hide();
        return;
      }
      const items = [];
      if (/^\d+$/.test(query)) {
        const id = Number(query);
        if (id >= window.NB_HISTORY.WORK_ID_MIN) {
          const found = findWorkAny(id);
          if (found) items.push({ kind: "work", work: found.work, index: found.index });
        } else {
          if (state.nationsById.has(id)) items.push({ kind: "nation", nation: state.nationsById.get(id) });
          const prov = state.provinces.get(id);
          if (provinceIsPublic(id, prov) && !isConcealed(id)) items.push({ kind: "province", id: id, prov: prov });
        }
      }
      const pinned = [];
      const starts = [];
      const rest = [];
      state.nations.forEach(function (nation) {
        const name = nation.short_name.toLowerCase();
        const aliases = nationAliases(nation).map(function (alias) {
          return String(alias).toLowerCase();
        });
        const id = String(nation.id);
        if (id === query) return;
        if (!aliases.some(function (alias) { return alias.includes(query); })) return;
        const entry = { kind: "nation", nation: nation };
        const exactFormer = (nation.former_names || []).some(function (alias) {
          return String(alias).toLowerCase() === query;
        });
        if (exactFormer || name === query) pinned.push(entry);
        else if (name.startsWith(query) || aliases.some(function (alias) { return alias.startsWith(query); })) starts.push(entry);
        else rest.push(entry);
      });
      if (state.provinceNames) {
        state.provinceNames.forEach(function (name, id) {
          const prov = state.provinces.get(id);
          if (!provinceIsPublic(id, prov) || isConcealed(id)) return;
          const lower = String(name).toLowerCase();
          if (!lower.includes(query)) return;
          const entry = { kind: "province", id: id, prov: prov, title: name };
          if (lower === query) pinned.push(entry);
          else if (lower.startsWith(query)) starts.push(entry);
          else rest.push(entry);
        });
      }
      render(items.concat(pinned, starts, rest).slice(0, 8));
    });

    input.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        move(1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        move(-1);
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (current[active]) choose(current[active]);
        else if (current[0]) choose(current[0]);
      } else if (event.key === "Escape") {
        hide();
      }
    });

    document.addEventListener("click", function (event) {
      if (!event.target.closest(".search")) hide();
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "/" && document.activeElement !== input) {
        event.preventDefault();
        input.focus();
      }
    });
  }

  function setupInfo() {
    const panel = document.getElementById("info");
    const button = document.getElementById("info-toggle");
    if (window.matchMedia("(max-width: 720px)").matches) {
      panel.classList.add("is-collapsed");
      button.setAttribute("aria-expanded", "false");
    }
    button.addEventListener("click", function () {
      const collapsed = panel.classList.toggle("is-collapsed");
      button.setAttribute("aria-expanded", String(!collapsed));
    });
  }

  function onMapClick(event) {
    const hit = event.containerPoint && placeHitAt(event.containerPoint);
    if (hit && hit.onClick) {
      hit.onClick(event);
      return;
    }
    const meta = state.meta;
    let x = event.latlng.lng;
    const y = event.latlng.lat;
    const popupAt = event.latlng;
    if (meta.wrap_x) {
      x = wrapX(x, meta.width);
      if (isUncharted(x, y)) {
        clearHighlight();
        setNationHash(null);
        hideFlagCard();
        openPopup(popupAt, unchartedHtml());
        return;
      }
    } else if (x < meta.hidden_west_of) {
      clearHighlight();
      setNationHash(null);
      hideFlagCard();
      openPopup(event.latlng, unexploredHtml(true));
      return;
    }
    if (concealedSeaAt(x, y)) {
      clearHighlight();
      setNationHash(null);
      hideFlagCard();
      openPopup(event.latlng, unexploredHtml(false));
      return;
    }
    const id = state.lut ? provinceAt(x, y) : 0;
    if (id && isConcealed(id)) {
      clearHighlight();
      setNationHash(null);
      hideFlagCard();
      openPopup(event.latlng, unexploredHtml(false));
      return;
    }
    const work = workAt(x, y);
    if (work) {
      clearHighlight();
      setNationHash(null);
      hideFlagCard();
      openPopup(event.latlng, workHtml(work));
      return;
    }
    const sector = sectorAt(x, y);
    if (sector) {
      selectSector(sector, popupAt);
      return;
    }
    if (!id) {
      hideFlagCard();
      state.map.closePopup();
      return;
    }
    const prov = state.provinces.get(id);
    if (meta.wrap_x && prov && (prov.state === "sighted" || prov.state === "charted")) {
      clearHighlight();
      setNationHash(null);
      hideFlagCard();
      showHighlight([id], prov.state === "sighted" ? [196, 180, 138] : [196, 180, 138]);
      openPopup(popupAt, revealHtml(id, prov));
      return;
    }
    const colony = colonyOf(id);
    if (colony) {
      state.activeNationId = null;
      setNationHash(null);
      const nation = state.nationsById.get(colony.owner);
      showHighlight([id], nation ? hexToRgb(nationColor(nation.id)) : [230, 230, 234]);
      openPopup(event.latlng, nation ? nationHtml(nation, id) : unclaimedHtml(id, prov));
      showFlagCard(nation, id);
      return;
    }
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const partnerNation = state.nationsById.get(236);
    const confed = window.NB_FILL && window.NB_FILL.confederationFill
      ? window.NB_FILL.confederationFill({
          cycle: cycle,
          provinceId: id,
          partnerColor: partnerNation ? partnerNation.color : null,
        })
      : null;
    if (confed && confed.partnerId && state.nationsById.has(confed.partnerId)) {
      selectNation(state.nationsById.get(confed.partnerId), { fly: false, popup: true, latlng: event.latlng, provinceId: id });
      return;
    }
    const ownerId = legalOwnerId(id, prov);
    const nation = ownerId && state.nationsById.get(ownerId);
    if (nation) {
      selectNation(nation, { fly: false, popup: true, latlng: event.latlng, provinceId: id });
      return;
    }
    state.activeNationId = null;
    setNationHash(null);
    hideFlagCard();
    showHighlight([id], [230, 230, 234]);
    openPopup(event.latlng, unclaimedHtml(id, prov));
  }

  function indexWorld(world) {
    state.nations = (world.nations || []).slice().sort(function (a, b) {
      return a.short_name.localeCompare(b.short_name);
    });
    state.nationsById = new Map();
    state.nations.forEach(function (nation) {
      state.nationsById.set(nation.id, nation);
    });
    state.provinces = new Map();
    Object.keys(world.provinces || {}).forEach(function (key) {
      state.provinces.set(Number(key), world.provinces[key]);
    });
  }

  function playerShort(value) {
    const text = String(value || "").trim();
    const stripped = text.replace(/\s*\([^)]*\)\s*$/, "").trim();
    return stripped || text;
  }

  function normalizeClaims(raw) {
    const out = new Map();
    if (!raw || typeof raw !== "object") return out;
    Object.keys(raw).forEach(function (key) {
      const value = raw[key];
      let player = "";
      let shortName = "";
      if (typeof value === "string") {
        player = value.trim();
      } else if (value && typeof value === "object") {
        player = String(value.player || value.name || "").trim();
        shortName = String(value.short || "").trim();
      }
      if (!player) return;
      if (!shortName) shortName = playerShort(player);
      out.set(String(key), { player: player, short: shortName });
    });
    return out;
  }

  function applyClaims() {
    if (state.claimMarkers) {
      state.map.removeLayer(state.claimMarkers);
    }
    state.claimMarkers = L.layerGroup();
    state.nations.forEach(function (nation) {
const claim = claimOf(nation);
      if (!claim || isConcealed(nation.capital_province)) return;
      const xy = nationPoint(nation);
      const markerX = wraps() ? presentX(xy[0]) : xy[0];
      const label = nationLabel(nation);
      const width = Math.max(48, Math.ceil(label.length * 7.4) + 18);
      const marker = L.marker([xy[1], markerX], {
        icon: L.divIcon({
          className: "claim-marker",
          html: "<span>" + esc(label) + "</span>",
          iconSize: [width, 18],
          iconAnchor: [Math.round(width / 2), 9],
        }),
        keyboard: true,
        title: "Claimed by " + claim.player,
        zIndexOffset: 400,
      });
      marker.bindTooltip("Claimed by " + claim.player, { direction: "top", className: "nb-tip" });
      marker.on("click", function (event) {
        L.DomEvent.stopPropagation(event);
        selectNation(nation, { fly: false, popup: true, latlng: event.latlng, provinceId: nation.capital_province });
      });
      marker.addTo(state.claimMarkers);
    });
    paintClaims();
    syncClaimVisibility();
    rebuildMarks();
  }

  function installHatchPattern() {
    const svg = document.querySelector(".leaflet-marks-pane svg");
    if (!svg || svg.querySelector("#nb-claim-hatch")) return;
    const ns = "http://www.w3.org/2000/svg";
    const defs = document.createElementNS(ns, "defs");
    const pattern = document.createElementNS(ns, "pattern");
    pattern.setAttribute("id", "nb-claim-hatch");
    pattern.setAttribute("patternUnits", "userSpaceOnUse");
    pattern.setAttribute("width", "8");
    pattern.setAttribute("height", "8");
    pattern.setAttribute("patternTransform", "rotate(45)");
    const wash = document.createElementNS(ns, "rect");
    wash.setAttribute("width", "8");
    wash.setAttribute("height", "8");
    wash.setAttribute("fill", "rgba(188,5,1,0.16)");
    const stripe = document.createElementNS(ns, "path");
    stripe.setAttribute("d", "M0 0 H8");
    stripe.setAttribute("stroke", "#BC0501");
    stripe.setAttribute("stroke-width", "3");
    pattern.appendChild(wash);
    pattern.appendChild(stripe);
    defs.appendChild(pattern);
    svg.insertBefore(defs, svg.firstChild);
  }

  function rebuildMarks() {
    const map = state.map;
    if (!map) return;
    if (state.markLayer) {
      map.removeLayer(state.markLayer);
      state.markLayer = null;
    }
    if (!state.flatCollection) return;
    const claimed = new Set();
    state.claims.forEach(function (_name, id) {
      const nation = state.nationsById.get(Number(id));
      if (nation) claimed.add(nation.id);
    });
    if (!claimed.size) return;
    const features = [];
    state.flatCollection.features.forEach(function (feature) {
      const props = feature.properties || {};
      const owner = legalOwnerId(props.id);
      if (props.kind === "province" && claimed.has(owner) && !isConcealed(props.id)) {
        features.push({ type: "Feature", properties: { role: "claim" }, geometry: feature.geometry });
      }
    });
    if (!features.length) return;
    state.markLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "marks",
        renderer: state.marksRenderer,
        smoothFactor: 0,
        interactive: false,
        bubblingMouseEvents: false,
        style: function () {
          return {
            stroke: false,
            fill: true,
            fillColor: "url(#nb-claim-hatch)",
            fillOpacity: 1,
            interactive: false,
          };
        },
      }
    );
    if (state.overlays.claims) state.markLayer.addTo(map);
  }

  function kindLabel(kind) {
    if (kind === "capital") return "Capital";
    if (kind === "city") return "City";
    if (kind === "town") return "Town";
    if (kind === "village") return "Village";
    if (kind === "road") return "Road";
    if (kind === "port") return "Port";
    if (kind === "shipyard") return "Shipyard";
    if (kind === "fort") return "Fort";
    if (kind === "market") return "Market";
    if (kind === "farm") return "Farm";
    if (kind === "mine") return "Mine";
    if (kind === "lumber" || kind === "lumber_camp") return "Lumber camp";
    if (kind === "trade_route") return "Trade route";
    if (kind === "supply_route") return "Supply route";
    return kind ? String(kind) : "Place";
  }

  function infraTypeOf(value) {
    const text = String(value || "").toLowerCase().replace(/[\s-]+/g, "_");
    if (text === "lumber_camp" || text === "lumbercamp") return "lumber";
    if (text === "harbour") return "port";
    return text;
  }

  function infraMinZoom(type) {
    if (type === "capital") return 4;
    if (type === "city") return 5;
    if (type === "fort" || type === "shipyard") return 5;
    if (type === "village") return 7;
    return 6;
  }

  function infraDateVisible(entry) {
    if (!entry) return false;
    const hasCycle = entry.cycle != null && entry.cycle !== "";
    const hasRound = entry.round != null && entry.round !== "";
    if (!hasCycle && !hasRound) return true;
    const view = state.historyView || { cycle: 0, round: null };
    const cycle = hasCycle ? Number(entry.cycle) : 0;
    if (!isFinite(cycle)) return true;
    if (view.cycle > cycle) return true;
    if (view.cycle < cycle) return false;
    if (!hasRound) return true;
    const round = Number(entry.round);
    if (!isFinite(round)) return true;
    const current = view.round == null ? 0 : view.round;
    return current >= round;
  }

  function infraSvg(type) {
    const ink = "#0B1A4A";
    const paper = "#E6E6EA";
    const tan = "#c4a574";
    const red = "#BC0501";
    const common = 'viewBox="0 0 20 20" aria-hidden="true"';
    if (type === "capital") {
      return '<svg ' + common + ' width="18" height="18"><path fill="' + paper + '" stroke="' + ink + '" stroke-width="1" d="M10 1.3 12.5 7.1 18.7 7.6 13.7 11.6 15.2 17.8 10 14.5 4.8 17.8 6.3 11.6 1.3 7.6 7.5 7.1Z"/></svg>';
    }
    if (type === "city") {
      return '<svg ' + common + ' width="16" height="16"><circle cx="10" cy="10" r="8" fill="' + paper + '" stroke="' + ink + '" stroke-width="1.2"/><path fill="' + ink + '" d="M10 4.2 11.2 7.4 14.6 7.6 11.9 9.7 12.7 13 10 11.2 7.3 13 8.1 9.7 5.4 7.6 8.8 7.4Z"/></svg>';
    }
    if (type === "town") {
      return '<svg ' + common + ' width="14" height="14"><path fill="' + paper + '" stroke="' + ink + '" stroke-width="1.1" d="M3 9.2 10 3.4 17 9.2V17H3Z"/><path fill="' + tan + '" stroke="' + ink + '" stroke-width="1" d="M8 17v-4h4v4"/></svg>';
    }
    if (type === "village") {
      return '<svg ' + common + ' width="10" height="10"><path fill="' + paper + '" stroke="' + ink + '" stroke-width="1.6" d="M3.2 11.4 10 5.2 16.8 11.4V16.6H3.2Z"/></svg>';
    }
    if (type === "fort") {
      return '<svg ' + common + ' width="16" height="16"><path fill="' + paper + '" stroke="' + red + '" stroke-width="1.2" d="M3 7h2V4h2v3h2V4h2v3h2V4h2v3h2v10H3Z"/></svg>';
    }
    if (type === "port") {
      return '<svg ' + common + ' width="16" height="16"><circle cx="10" cy="10" r="8.2" fill="' + ink + '" stroke="' + paper + '" stroke-width="1"/><circle cx="10" cy="5.2" r="1.5" fill="none" stroke="' + paper + '" stroke-width="1.2"/><path fill="none" stroke="' + paper + '" stroke-width="1.3" stroke-linecap="round" d="M10 6.8v7.2M6.8 11.6c1.3 1.8 5.1 1.8 6.4 0M5 10.2h10"/></svg>';
    }
    if (type === "shipyard") {
      return '<svg ' + common + ' width="16" height="16"><path fill="' + tan + '" stroke="' + ink + '" stroke-width="1.1" d="M3 13 10 5l7 8Z"/><path fill="none" stroke="' + ink + '" stroke-width="1.1" d="M2 16h16M10 5v11"/></svg>';
    }
    if (type === "market") {
      return '<svg ' + common + ' width="14" height="14"><path fill="' + red + '" d="M3 8 10 3l7 5H3Z"/><path fill="' + tan + '" stroke="' + ink + '" stroke-width="1" d="M4 8h12v8H4Z"/></svg>';
    }
    if (type === "farm") {
      return '<svg ' + common + ' width="14" height="14"><path fill="none" stroke="' + tan + '" stroke-width="1.4" stroke-linecap="round" d="M6 17V8M10 17V6M14 17V9"/><path fill="' + tan + '" d="M6 8c-2-1-2.5-3.5-1-5 2 1 2.2 3.2 1 5Zm4-2c-2-1-2.5-3.5-1-5 2 1 2.2 3.2 1 5Zm4 3c-2-1-2.5-3.5-1-5 2 1 2.2 3.2 1 5Z"/></svg>';
    }
    if (type === "mine") {
      return '<svg ' + common + ' width="14" height="14"><path fill="none" stroke="' + paper + '" stroke-width="1.6" stroke-linecap="round" d="M4 16 13 5M13 5l3 1M13 5l-1 3"/><path fill="' + tan + '" stroke="' + ink + '" stroke-width="1" d="M3 12h6l2 5H5Z"/></svg>';
    }
    return '<svg ' + common + ' width="14" height="14"><path fill="' + tan + '" stroke="' + ink + '" stroke-width="1" d="M10 3 16 12H4Z"/><path fill="' + ink + '" d="M9 12h2v5H9Z"/></svg>';
  }

  function infraNationText(entry) {
    if (!entry || entry.nation == null || entry.nation === "") {
      return entry && entry.type && entry.type !== "road" ? "Unclaimed" : "";
    }
    const nation = state.nationsById.get(Number(entry.nation));
    return nation ? nationLabel(nation) : "";
  }

  function infraHtml(entry) {
    const type = entry.type || "road";
    const name = entry.name || kindLabel(type);
    const nation = infraNationText(entry);
    const nationLine = nation ? '<p class="meta">' + esc(nation) + "</p>" : "";
    const province = entry.province ? '<p class="meta">Province ' + entry.province + "</p>" : "";
    return (
      '<div class="nb-pop"><h2>' +
      esc(name) +
      '</h2><p class="tier">' +
      esc(kindLabel(type)) +
      "</p>" +
      nationLine +
      province +
      "</div>"
    );
  }

  function pointConcealed(x, y) {
    const meta = state.meta;
    if (!meta || x == null || y == null) return true;
    if (meta.wrap_x) {
      x = wrapX(x, meta.width);
      if (y < 0 || y > meta.height) return true;
      if (concealedSeaAt(x, y)) return true;
      if (isUncharted(x, y)) return true;
      const wrappedId = provinceAt(x, y);
      return !!(wrappedId && isConcealed(wrappedId));
    }
    if (x < meta.hidden_west_of || y < 0 || x > meta.width || y > meta.height) return true;
    if (concealedSeaAt(x, y)) return true;
    const id = provinceAt(x, y);
    return !!(id && isConcealed(id));
  }

  function segmentConcealed(a, b) {
    const steps = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / 48));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      if (pointConcealed(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)) return true;
    }
    return false;
  }

  function catalogPlace(row) {
    if (!row) return null;
    const type = infraTypeOf(row.type || row.kind);
    if (!type || type === "road") return null;
    const province = row.province == null || row.province === "" ? null : Number(row.province);
    const x = row.x == null || row.x === "" ? null : Number(row.x);
    const y = row.y == null || row.y === "" ? null : Number(row.y);
    const id = row.id != null && row.id !== "" ? String(row.id) : type + "-" + (province != null ? province : x + "x" + y);
    let nation = null;
    if (row.nation != null && row.nation !== "") {
      const parsed = Number(row.nation);
      if (isFinite(parsed)) nation = parsed;
    }
    return {
      id: id,
      type: type,
      name: row.name ? String(row.name) : "",
      province: isFinite(province) ? province : null,
      nation: nation,
      x: isFinite(x) ? x : null,
      y: isFinite(y) ? y : null,
      cycle: row.cycle,
      round: row.round,
    };
  }

  function catalogRoad(row) {
    if (!row) return null;
    const provinces = [];
    (row.provinces || []).forEach(function (id) {
      const n = Number(id);
      if (isFinite(n)) provinces.push(n);
    });
    const points = [];
    (row.points || row.coordinates || []).forEach(function (pt) {
      if (!pt || pt.length < 2) return;
      const x = Number(pt[0]);
      const y = Number(pt[1]);
      if (isFinite(x) && isFinite(y)) points.push([x, y]);
    });
    if (provinces.length < 2 && points.length < 2) return null;
    const id = row.id != null && row.id !== "" ? String(row.id) : "road-" + (provinces.join("-") || points.length);
    let nation = null;
    if (row.nation != null && row.nation !== "") {
      const parsed = Number(row.nation);
      if (isFinite(parsed)) nation = parsed;
    }
    return {
      id: id,
      name: row.name ? String(row.name) : "",
      nation: nation,
      provinces: provinces,
      points: points,
      cycle: row.cycle,
      round: row.round,
    };
  }

  function placePoint(place) {
    const meta = state.meta;
    if (place.province != null) {
      const prov = state.provinces.get(place.province);
      if (!provinceIsPublic(place.province, prov) || isConcealed(place.province)) return null;
    }
    let x = place.x;
    let y = place.y;
    if (x == null || y == null) {
      const prov = place.province != null ? state.provinces.get(place.province) : null;
      if (!prov || !prov.xy) return null;
      x = prov.xy[0];
      y = prov.xy[1];
    }
    if (!meta || y < 0 || y > meta.height || x < 0 || x > meta.width) return null;
    if (!meta.wrap_x && x < meta.hidden_west_of) return null;
    if (pointConcealed(x, y)) return null;
    return [x, y];
  }

  function roadEndIndex() {
    const sig = String(state.infraStamp || 0);
    if (state.roadEndIndex && state.roadEndIndexSig === sig) return state.roadEndIndex;
    const byProvince = new Map();
    settlementMarkerList().forEach(function (marker) {
      if (marker.type !== "city" && marker.type !== "town" && marker.type !== "capital") return;
      let list = byProvince.get(marker.province);
      if (!list) {
        list = [];
        byProvince.set(marker.province, list);
      }
      list.push(marker);
    });
    state.roadEndIndex = byProvince;
    state.roadEndIndexSig = sig;
    return byProvince;
  }

  function nearestRoadMarker(x, y, provinceId, nation) {
    const list = roadEndIndex().get(provinceId);
    if (!list) return null;
    let best = null;
    let bestD = Infinity;
    for (let i = 0; i < list.length; i++) {
      const marker = list[i];
      if (nation != null && marker.nation != null && Number(marker.nation) !== Number(nation)) continue;
      const dist = Math.hypot(marker.x - x, marker.y - y);
      if (dist < bestD) {
        bestD = dist;
        best = marker;
      }
    }
    return best ? { marker: best, dist: bestD } : null;
  }

  function segmentInNation(a, b, nation) {
    const dist = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (dist < 0.5) return true;
    const steps = Math.max(1, Math.ceil(dist / 2));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const x = a[0] + (b[0] - a[0]) * t;
      const y = a[1] + (b[1] - a[1]) * t;
      if (pointConcealed(x, y)) return false;
      const pid = provinceAt(x, y);
      if (!pid) return false;
      const prov = state.provinces.get(pid);
      const owner = prov && prov.nation_id != null && prov.nation_id !== "" ? prov.nation_id : null;
      if (nation == null) {
        if (owner != null) return false;
      } else if (Number(owner) !== Number(nation)) {
        return false;
      }
    }
    return true;
  }

  // Pull an end onto the city, town, or capital in its province when that
  // segment stays on the nation's land. Ends already on the marker stay put.
  function anchorRoadEnd(stops, index, provinceId, nation, limit) {
    const found = nearestRoadMarker(stops[index][0], stops[index][1], provinceId, nation);
    if (!found || found.dist > limit || found.dist <= 0.5) return;
    const neighbor = stops[index === 0 ? 1 : stops.length - 2];
    const next = [found.marker.x, found.marker.y];
    if (!segmentInNation(neighbor, next, nation)) return;
    stops[index] = next;
  }

  function roadPoints(road) {
    const stops = [];
    let provinceEnds = null;
    if (road.provinces && road.provinces.length >= 2) {
      provinceEnds = [road.provinces[0], road.provinces[road.provinces.length - 1]];
      for (let i = 0; i < road.provinces.length; i++) {
        const id = road.provinces[i];
        const prov = state.provinces.get(id);
        if (!provinceIsPublic(id, prov) || !prov.xy || isConcealed(id)) return null;
        stops.push([prov.xy[0], prov.xy[1]]);
      }
    } else if (road.points && road.points.length >= 2) {
      road.points.forEach(function (pt) {
        stops.push(pt);
      });
    } else {
      return null;
    }
    if (stops.length >= 2) {
      const nation = road.nation == null || road.nation === "" ? null : road.nation;
      if (provinceEnds) {
        anchorRoadEnd(stops, 0, provinceEnds[0], nation, 400);
        anchorRoadEnd(stops, stops.length - 1, provinceEnds[1], nation, 400);
      } else {
        const startProvince = provinceAt(stops[0][0], stops[0][1]);
        const endProvince = provinceAt(stops[stops.length - 1][0], stops[stops.length - 1][1]);
        if (startProvince) anchorRoadEnd(stops, 0, startProvince, nation, 120);
        if (endProvince) anchorRoadEnd(stops, stops.length - 1, endProvince, nation, 120);
      }
    }
    for (let i = 0; i < stops.length; i++) {
      if (pointConcealed(stops[i][0], stops[i][1])) return null;
      if (i > 0 && segmentConcealed(stops[i - 1], stops[i])) return null;
    }
    return stops;
  }

  function ringBox(ring) {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (let i = 0; i < ring.length; i++) {
      const x = ring[i][0];
      const y = ring[i][1];
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    }
    return [minX, minY, maxX, maxY];
  }

  function indexFlatParts(collection) {
    const sheets = [];
    const provinces = [];
    const lines = [];
    collection.features.forEach(function (feature) {
      const props = feature.properties || {};
      const geom = feature.geometry;
      if (!geom) return;
      if (props.kind === "sea" || props.kind === "fog") {
        const ring = geom.type === "Polygon" ? geom.coordinates[0] : geom.coordinates[0][0];
        sheets.push({ feature: feature, box: ringBox(ring) });
        return;
      }
      if (props.kind === "province") {
        const prov = props.id && state.provinces.get(props.id);
        const box = prov && prov.bbox ? prov.bbox : ringBox(geom.type === "Polygon" ? geom.coordinates[0] : geom.coordinates[0][0]);
        provinces.push({ feature: feature, box: box });
        return;
      }
      const parts = geom.type === "MultiLineString" ? geom.coordinates : geom.type === "LineString" ? [geom.coordinates] : [];
      parts.forEach(function (line) {
        if (!line || line.length < 2) return;
        lines.push({ props: props, line: line, box: ringBox(line) });
      });
    });
    return { sheets: sheets, provinces: provinces, lines: lines };
  }

  function flatWanted() {
    if (!state.map || state.mode === "terrain") return false;
    return flatFade(state.map.getZoom()) > 0.02;
  }

  function visibleFlatFeatures(grown) {
    const parts = state.flatParts;
    const raw = [];
    function add(feature, box) {
      if (outsideView(box[0], box[1], box[2], box[3], grown)) return;
      raw.push(feature);
    }
    parts.sheets.forEach(function (item) { add(item.feature, item.box); });
    parts.provinces.forEach(function (item) { add(item.feature, item.box); });
    parts.lines.forEach(function (item) {
      if (outsideView(item.box[0], item.box[1], item.box[2], item.box[3], grown)) return;
      raw.push({
        type: "Feature",
        properties: item.props,
        geometry: { type: "LineString", coordinates: item.line },
      });
    });
    return wrappedFeatures(raw);
  }

  // The flat board is only the shapes in view. The full sheet is tens of
  // thousands of points and was redrawn on every pan at max zoom.
  function paintVisibleFlat() {
    const map = state.map;
    if (!map || !state.flatParts || state.flatPainting) return;
    state.flatPainting = true;
    let built = false;
    try {
      built = paintVisibleFlatBody(map) === true;
    } finally {
      state.flatPainting = false;
    }
    if (built) applyMode();
  }

  function paintVisibleFlatBody(map) {
    if (!flatWanted()) {
      if (state.flatLayer) {
        map.removeLayer(state.flatLayer);
        state.flatLayer = null;
      }
      if (state.borderLayer) {
        map.removeLayer(state.borderLayer);
        state.borderLayer = null;
      }
      state.flatById = new Map();
      state.borderById = new Map();
      state.flatPad = null;
      return;
    }
    const view = map.getBounds();
    const sig = viewShifts().join(",");
    if (state.flatPad && state.flatPad.sig === sig && padHolds(state.flatPad, view) && state.flatLayer) return;
    const grown = view.pad(0.85);
    const placed = { type: "FeatureCollection", features: visibleFlatFeatures(grown) };
    if (state.flatLayer) map.removeLayer(state.flatLayer);
    state.flatLayer = L.geoJSON(placed, {
      pane: "flat",
      renderer: state.flatRenderer,
      smoothFactor: 0,
      interactive: false,
      bubblingMouseEvents: false,
      style: function (feature) { return flatStyle(feature, false); },
    });
    if (state.borderLayer) map.removeLayer(state.borderLayer);
    state.borderLayer = L.geoJSON(placed, {
      pane: "flatBorders",
      renderer: state.borderRenderer,
      smoothFactor: 0,
      interactive: false,
      bubblingMouseEvents: false,
      style: function (feature) { return flatStyle(feature, true); },
    });
    state.flatBorderOn = state.overlays.borders;
    state.flatById = new Map();
    state.flatLayer.eachLayer(function (layer) {
      const id = layer.feature && layer.feature.properties && layer.feature.properties.id;
      if (id && !state.flatById.has(id)) state.flatById.set(id, layer);
    });
    state.borderById = new Map();
    state.borderLayer.eachLayer(function (layer) {
      const id = layer.feature && layer.feature.properties && layer.feature.properties.id;
      if (id && !state.borderById.has(id)) state.borderById.set(id, layer);
    });
    state.flatLayer.addTo(map);
    if (state.overlays.borders) state.borderLayer.addTo(map);
    state.flatPad = { sig: sig, bounds: grown };
    state.flatShiftSig = sig;
    return true;
  }

  function applyFlat(collection) {
    if (!collection || collection.type !== "FeatureCollection" || !collection.features || !state.map) return;
    state.flatCollection = collection;
    state.fogRings = [];
    collection.features.forEach(function (feature) {
      const props = (feature && feature.properties) || {};
      if (props.kind === "fog" && feature.geometry && feature.geometry.coordinates) {
        if (feature.geometry.type === "Polygon") state.fogRings.push(feature.geometry.coordinates);
        else if (feature.geometry.type === "MultiPolygon") {
          feature.geometry.coordinates.forEach(function (poly) {
            state.fogRings.push(poly);
          });
        }
      }
    });
    state.fogStamp = (state.fogStamp || 0) + 1;
    state.waterMask = null;
    state.waterMaskKey = "";
    state.flatParts = indexFlatParts(collection);
    state.bakedProvinces = new Map();
    collection.features.forEach(function (feature) {
      const props = (feature && feature.properties) || {};
      if (props.kind !== "province" || props.id == null || !feature.geometry) return;
      state.bakedProvinces.set(Number(props.id), {
        geometry: feature.geometry,
        nation_id: props.nation_id == null || props.nation_id === "" ? 0 : Number(props.nation_id),
        color: props.color ? String(props.color) : "",
      });
    });
    state.provinceOutlines = null;
    state.flatPad = null;
    captureNationRings(collection);
    rebuildMarks();
    renderHistory();
    renderSectors();
    renderAlliances();
    renderReligions();
    restyleFlatForHistory();
    renderOwnerRecolor();
    renderOwnerSeams();
    renderUnionJuniors();
    renderConfederation();
    paintVisibleFlat();
    applyMode();
    if (wraps() && state.map) state.flatShiftSig = viewShifts().join(",");
  }

  function collectInfra() {
    const cacheKey = String(state.infraStamp || 0) + ":" + String(state.historyIndex || 0);
    if (state.infraCatalog && state.infraCatalogKey === cacheKey) return state.infraCatalog;
    const raw = state.infraRaw && !state.infraRaw.type ? state.infraRaw : { capitals: true, places: [], roads: [] };
    const showCapitals = raw.capitals !== false;
    const removed = {};
    const fromHistory = (state.historyView && state.historyView.infrastructure) || { places: [], roads: [], removed: [] };
    (fromHistory.removed || []).forEach(function (id) {
      removed[String(id)] = true;
    });
    const places = {};
    const roads = {};
    if (showCapitals) {
      state.nations.forEach(function (nation) {
        const id = "capital-" + nation.id;
        if (removed[id] || !nation.capital_xy || nation.capital_xy.length < 2) return;
        places[id] = {
          id: id,
          type: "capital",
          name: capitalPlaceName(nation),
          nation: nation.id,
          province: nation.capital_province,
          x: nation.capital_xy[0],
          y: nation.capital_xy[1],
          cycle: 0,
        };
      });
    }
    (raw.places || []).forEach(function (row) {
      const place = catalogPlace(row);
      if (!place || removed[place.id] || !infraDateVisible(place)) return;
      places[place.id] = place;
    });
    (raw.roads || []).forEach(function (row) {
      const road = catalogRoad(row);
      if (!road || removed[road.id] || !infraDateVisible(road)) return;
      roads[road.id] = road;
    });
    (fromHistory.places || []).forEach(function (place) {
      if (!place || removed[place.id] || !infraDateVisible(place)) return;
      places[place.id] = place;
    });
    (fromHistory.roads || []).forEach(function (road) {
      if (!road || removed[road.id] || !infraDateVisible(road)) return;
      roads[road.id] = road;
    });
    state.infraCatalog = { places: places, roads: roads };
    state.infraCatalogKey = cacheKey;
    return state.infraCatalog;
  }

  function viewRank() {
    const view = state.historyView || { cycle: 0 };
    return window.NB_HISTORY.rankOf(view.cycle, view.season);
  }

  function indexBuildingSeasons(doc) {
    const map = new Map();
    ((doc && doc.rows) || []).forEach(function (row) {
      if (!row || row.province == null || !row.type) return;
      const key = String(row.province);
      const list = map.get(key) || [];
      list.push({
        type: String(row.type),
        count: Number(row.count) || 0,
        rank: window.NB_HISTORY.rankOf(row.cycle, row.season),
      });
      map.set(key, list);
    });
    return map;
  }

  function builtAtView(provinceId, type, fallback) {
    const rows = state.buildingByProvince && state.buildingByProvince.get(String(provinceId));
    if (!rows) return fallback;
    let seen = false;
    let sum = 0;
    const rank = viewRank();
    rows.forEach(function (row) {
      if (row.type !== type) return;
      seen = true;
      if (row.rank <= rank) sum += row.count;
    });
    if (!seen || fallback == null) return seen ? sum : fallback;
    return Math.min(sum, fallback);
  }

  function buildingVisible(row) {
    const rows = state.buildingByProvince && state.buildingByProvince.get(String(row.province));
    if (rows) {
      const forts = rows.filter(function (item) {
        return item.type === "Fort";
      });
      if (forts.length) {
        const rank = viewRank();
        return forts.some(function (item) {
          return item.rank <= rank;
        });
      }
    }
    const cycle = Number(row.cycle);
    if (!isFinite(cycle)) return false;
    return window.NB_HISTORY.rankOf(cycle, "Winter") <= viewRank();
  }

  function ringsOf(geom) {
    if (!geom) return [];
    if (geom.type === "Polygon") return [geom.coordinates];
    if (geom.type === "MultiPolygon") return geom.coordinates;
    return [];
  }

  function pointInRing(x, y, ring) {
    let inside = false;
    const count = ring.length;
    if (count < 3) return false;
    let j = count - 1;
    for (let i = 0; i < count; i++) {
      const xi = ring[i][0];
      const yi = ring[i][1];
      const xj = ring[j][0];
      const yj = ring[j][1];
      if (yi > y !== yj > y) {
        const denom = yj - yi;
        if (denom !== 0 && x < ((xj - xi) * (y - yi)) / denom + xi) inside = !inside;
      }
      j = i;
    }
    return inside;
  }

  function geomContains(x, y, geom) {
    const parts = ringsOf(geom);
    for (let p = 0; p < parts.length; p++) {
      const rings = parts[p];
      if (!rings || !rings.length || !pointInRing(x, y, rings[0])) continue;
      let inHole = false;
      for (let h = 1; h < rings.length; h++) {
        if (pointInRing(x, y, rings[h])) {
          inHole = true;
          break;
        }
      }
      if (!inHole) return true;
    }
    return false;
  }

  function segmentDistance(x, y, ax, ay, bx, by) {
    const dx = bx - ax;
    const dy = by - ay;
    const span = dx * dx + dy * dy;
    if (span === 0) return Math.hypot(x - ax, y - ay);
    const along = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / span));
    return Math.hypot(x - (ax + along * dx), y - (ay + along * dy));
  }

  function boundaryDistance(x, y, geom) {
    let best = null;
    const parts = ringsOf(geom);
    for (let p = 0; p < parts.length; p++) {
      const rings = parts[p];
      for (let r = 0; r < rings.length; r++) {
        const ring = rings[r];
        for (let i = 0; i < ring.length - 1; i++) {
          const dist = segmentDistance(x, y, ring[i][0], ring[i][1], ring[i + 1][0], ring[i + 1][1]);
          if (best == null || dist < best) best = dist;
        }
      }
    }
    return best == null ? 0 : best;
  }

  function geomCentroid(geom) {
    let area = 0;
    let sx = 0;
    let sy = 0;
    const parts = ringsOf(geom);
    for (let p = 0; p < parts.length; p++) {
      const ring = parts[p][0];
      if (!ring) continue;
      for (let i = 0; i < ring.length - 1; i++) {
        const x1 = ring[i][0];
        const y1 = ring[i][1];
        const x2 = ring[i + 1][0];
        const y2 = ring[i + 1][1];
        const cross = x1 * y2 - x2 * y1;
        area += cross;
        sx += (x1 + x2) * cross;
        sy += (y1 + y2) * cross;
      }
    }
    if (Math.abs(area) < 1e-9) {
      const ring = parts[0] && parts[0][0];
      return ring ? [ring[0][0], ring[0][1]] : [0, 0];
    }
    area *= 0.5;
    return [sx / (6 * area), sy / (6 * area)];
  }

  function geomBounds(geom) {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    const parts = ringsOf(geom);
    for (let p = 0; p < parts.length; p++) {
      const rings = parts[p];
      for (let r = 0; r < rings.length; r++) {
        const ring = rings[r];
        for (let i = 0; i < ring.length; i++) {
          const x = ring[i][0];
          const y = ring[i][1];
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x > maxX) maxX = x;
          if (y > maxY) maxY = y;
        }
      }
    }
    return [minX, minY, maxX, maxY];
  }

  function sectorOnLand(x, y, provinceId) {
    return provinceAt(x, y) === provinceId;
  }

  function sectorPole(geom, provinceId) {
    const box = geomBounds(geom);
    const span = Math.max(box[2] - box[0], box[3] - box[1], 1);
    let step = span / 10;
    let best = null;
    let bestD = -1;
    let window = box;
    for (let pass = 0; pass < 5; pass++) {
      for (let x = window[0]; x <= window[2] + step * 0.01; x += step) {
        for (let y = window[1]; y <= window[3] + step * 0.01; y += step) {
          if (!geomContains(x, y, geom) || !sectorOnLand(x, y, provinceId)) continue;
          const dist = boundaryDistance(x, y, geom);
          if (dist > bestD) {
            bestD = dist;
            best = [x, y];
          }
        }
      }
      if (!best) break;
      step = Math.max(step / 3, 0.35);
      window = [best[0] - step * 4, best[1] - step * 4, best[0] + step * 4, best[1] + step * 4];
    }
    if (!best) return null;
    return { point: best, inradius: bestD };
  }

  function settlementMarkerList() {
    const sig = String(state.infraStamp || 0);
    if (state.settlementMarkers && state.settlementMarkerSig === sig) return state.settlementMarkers;
    const places = collectInfra().places;
    const byKey = new Map();
    Object.keys(places).forEach(function (id) {
      const place = places[id];
      if (!place || place.x == null || place.y == null) return;
      byKey.set(place.type + "|" + place.province + "|" + place.name, place);
    });
    const markers = [];
    (state.settlementRows || []).forEach(function (row) {
      let x = null;
      let y = null;
      let nation = null;
      if (row.type === "capital") {
        const owner = nationOwningCapital(row.province);
        if (!owner || !owner.capital_xy || owner.capital_xy.length < 2) return;
        x = owner.capital_xy[0];
        y = owner.capital_xy[1];
        nation = owner.id;
      } else {
        const place = byKey.get(row.type + "|" + row.province + "|" + row.name);
        if (!place) return;
        x = place.x;
        y = place.y;
        nation = place.nation;
      }
      markers.push({
        sector: row.sector,
        type: row.type,
        name: row.name,
        province: row.province,
        x: x,
        y: y,
        nation: nation,
      });
    });
    state.settlementMarkers = markers;
    state.settlementMarkerSig = sig;
    return markers;
  }

  function storedMarkerPoint(sectorId) {
    const markers = settlementMarkerList();
    for (let i = 0; i < markers.length; i++) {
      if (markers[i].sector === sectorId) return [markers[i].x, markers[i].y];
    }
    return null;
  }

  function sectorMarkerPoint(feature) {
    const id = feature.properties && feature.properties.id;
    if (!id) return null;
    const stored = storedMarkerPoint(id);
    if (stored) return stored;
    if (!state.sectorPoints) state.sectorPoints = new Map();
    if (state.sectorPoints.has(id)) return state.sectorPoints.get(id);
    const geom = feature.geometry;
    const provinceId = feature.properties.province;
    const pole = sectorPole(geom, provinceId);
    if (!pole) {
      state.sectorPoints.set(id, null);
      return null;
    }
    const centre = geomCentroid(geom);
    let chosen = pole.point;
    if (sectorOnLand(centre[0], centre[1], provinceId) && geomContains(centre[0], centre[1], geom)) {
      const clearance = boundaryDistance(centre[0], centre[1], geom);
      if (pole.inradius <= 0 || clearance >= 0.25 * pole.inradius) chosen = centre;
    }
    state.sectorPoints.set(id, chosen);
    return chosen;
  }

  function sectorIndex() {
    if (state.sectorById) return state.sectorById;
    const index = new Map();
    (state.sectorFeatures || []).forEach(function (feature) {
      const id = feature.properties && feature.properties.id;
      if (id) index.set(id, feature);
    });
    state.sectorById = index;
    return index;
  }

  function loadSectorLevels(data) {
    const levels = new Map();
    const provinces = data && data.provinces;
    if (!provinces) return levels;
    Object.keys(provinces).forEach(function (key) {
      const row = provinces[key];
      (row && row.sectors ? row.sectors : []).forEach(function (sector) {
        const level = sector && sector.level;
        if (level === "city" || level === "town" || level === "village" || level === "none") {
          levels.set(sector.sector, level);
        }
      });
    });
    return levels;
  }

  function nationOwningCapital(provinceId) {
    for (let i = 0; i < state.nations.length; i++) {
      if (state.nations[i].capital_province === provinceId) return state.nations[i];
    }
    return null;
  }

  function settlementLevel(feature) {
    const id = feature.properties.id;
    if (state.sectorLevels && state.sectorLevels.has(id)) return state.sectorLevels.get(id);
    if (feature.properties.letter !== "A") return "none";
    const nation = nationOwningCapital(feature.properties.province);
    if (nation) return nation.tier === "major" ? "city" : "town";
    return "village";
  }

  function settlementDisplayName(feature, level) {
    const id = feature.properties.id;
    const rows = state.settlementRows || [];
    let fallback = "";
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (row.sector !== id) continue;
      if (row.type === level) return row.name;
      if (row.type === "capital" && (level === "city" || level === "town")) return row.name;
      if (!fallback) fallback = row.name;
    }
    return fallback || kindLabel(level);
  }

  function iconImage(svg) {
    if (svg.indexOf("xmlns=") < 0) svg = svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ');
    let img = state.iconImages.get(svg);
    if (img) return img;
    img = new Image();
    img.src = "data:image/svg+xml;charset=UTF-8," + encodeURIComponent(svg);
    img.addEventListener("load", function () {
      (state.placeCanvases || []).forEach(function (layer) {
        if (layer._map) layer.redraw();
      });
    });
    state.iconImages.set(svg, img);
    return img;
  }

  function placeHitAt(point) {
    if (!point) return null;
    const layers = state.placeCanvases || [];
    for (let i = layers.length - 1; i >= 0; i--) {
      const hits = layers[i]._hits || [];
      for (let h = hits.length - 1; h >= 0; h--) {
        const hit = hits[h];
        if (point.x >= hit.left && point.x <= hit.left + hit.w && point.y >= hit.top && point.y <= hit.top + hit.h) return hit;
      }
    }
    return null;
  }

  // One canvas for the icons in view. The same SVG artwork is drawn, without a DOM node per place.
  function addIconCanvas(group, items) {
    if (!items.length) return;
    items.sort(function (a, b) {
      return a.z - b.z;
    });
    const Layer = L.Layer.extend({
      onAdd: function (map) {
        // zoom-hide: Leaflet hides this for the CSS zoom animation. A scaled
        // bitmap drifts off the land, especially at non-integer device pixels.
        this._canvas = L.DomUtil.create("canvas", "leaflet-zoom-hide nb-place-canvas");
        this._canvas.style.pointerEvents = "none";
        map.getPane("markerPane").appendChild(this._canvas);
        state.placeCanvases.push(this);
        map.on("moveend zoomend viewreset resize", this.redraw, this);
        map.on("zoomanim", this._hideForZoom, this);
        map.on("zoom", this._hidePinch, this);
        this.redraw();
      },
      onRemove: function (map) {
        map.off("moveend zoomend viewreset resize", this.redraw, this);
        map.off("zoomanim", this._hideForZoom, this);
        map.off("zoom", this._hidePinch, this);
        const list = state.placeCanvases;
        const index = list.indexOf(this);
        if (index >= 0) list.splice(index, 1);
        if (this._canvas && this._canvas.parentNode) this._canvas.parentNode.removeChild(this._canvas);
      },
      _hideForZoom: function () {
        if (this._canvas) this._canvas.style.visibility = "hidden";
      },
      _hidePinch: function (event) {
        if (event && event.pinch) this._hideForZoom();
      },
      redraw: function () {
        const map = this._map;
        const canvas = this._canvas;
        if (!map || !canvas) return;
        const size = map.getSize();
        // CSS pixels, not device pixels. A retina backing store plus a zoom
        // transform was scaling the icons off the land and repainting a huge layer.
        canvas.width = Math.max(1, size.x);
        canvas.height = Math.max(1, size.y);
        canvas.style.width = size.x + "px";
        canvas.style.height = size.y + "px";
        canvas.style.transition = "none";
        canvas.style.transform = "none";
        L.DomUtil.setPosition(canvas, map.containerPointToLayerPoint([0, 0]));
        canvas.style.visibility = "";
        const ctx = canvas.getContext("2d");
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, size.x, size.y);
        const hits = [];
        for (let i = 0; i < items.length; i++) {
          const item = items[i];
          const lng = wraps() ? presentX(item.x) : item.x;
          const pt = map.latLngToContainerPoint([item.y, lng]);
          const left = pt.x - item.anchorX;
          const top = pt.y - item.anchorY;
          if (left > size.x || top > size.y || left + item.size < 0 || top + item.size < 0) continue;
          if (item.image.complete && item.image.naturalWidth) ctx.drawImage(item.image, left, top, item.size, item.size);
          hits.push({ left: left, top: top, w: item.size, h: item.size, title: item.title, onClick: item.onClick });
        }
        this._hits = hits;
      },
    });
    new Layer().addTo(group);
  }

  function ledgerIcons(grown, zoom, villages) {
    const index = sectorIndex();
    const items = [];
    settlementMarkerList().forEach(function (marker) {
      const level = marker.type === "capital" ? "capital" : marker.type;
      if (villages) {
        if (level !== "village") return;
      } else if (level !== "city" && level !== "town" && level !== "capital") {
        return;
      }
      if (zoom < infraMinZoom(level)) return;
      const feature = index.get(marker.sector);
      const box = feature && feature.properties && feature.properties.bbox;
      if (box && outsideView(box[0], box[1], box[2], box[3], grown)) return;
      const provinceId = marker.province;
      if (isConcealed(provinceId)) return;
      const point = [marker.x, marker.y];
      if (!pointSeen(point[0], point[1], grown)) return;
      if (pointConcealed(point[0], point[1])) return;
      const size = level === "capital" ? 18 : level === "city" ? 16 : level === "town" ? 14 : 10;
      const name = marker.name;
      const nationId = marker.nation;
      const iconType = level === "capital" ? "capital" : level;
      items.push({
        x: point[0],
        y: point[1],
        size: size,
        anchorX: size / 2,
        anchorY: size / 2,
        z: level === "capital" ? 260 : level === "village" ? 120 : 180,
        title: name,
        image: iconImage(infraSvg(iconType)),
        onClick: function (event) {
          const html =
            level === "village"
              ? villageHtml({ name: name, nation: nationId, province: provinceId })
              : infraHtml({ type: iconType, name: name, nation: nationId, province: provinceId });
          openPlacePopup(event.latlng, html, nationId, provinceId);
        },
      });
    });
    return items;
  }

  function sectorAnchors() {
    const sig = String(state.infraStamp || 0);
    if (state.sectorAnchors && state.sectorAnchorSig === sig) return state.sectorAnchors;
    const anchors = new Map();
    const index = sectorIndex();
    (state.buildings || []).forEach(function (row) {
      if (anchors.has(row.sector)) return;
      const feature = index.get(row.sector);
      if (!feature) return;
      const point = sectorMarkerPoint(feature);
      if (!point) return;
      anchors.set(row.sector, { x: point[0], y: point[1], rank: 0, province: feature.properties.province });
    });
    state.sectorAnchors = anchors;
    state.sectorAnchorSig = sig;
    return anchors;
  }

  function fortSvg(scaffold) {
    const ink = "#0B1A4A";
    const paper = "#E6E6EA";
    const tan = "#c4a574";
    const common = 'viewBox="0 0 20 20" aria-hidden="true"';
    if (scaffold) {
      return (
        '<svg ' +
        common +
        ' width="12" height="12"><path fill="none" stroke="' +
        tan +
        '" stroke-width="1.5" stroke-dasharray="2 1.4" d="M6 5h1.6V2.4H9.2V5h1.6V2.4h1.6V5h1.6V2.4H16v12.2H6Z"/><path fill="none" stroke="' +
        ink +
        '" stroke-width="1.1" stroke-dasharray="1.4 1.3" d="M8.4 17.2v-3.4h3.2v3.4"/></svg>'
      );
    }
    return (
      '<svg ' +
      common +
      ' width="12" height="12"><path fill="' +
      paper +
      '" stroke="' +
      ink +
      '" stroke-width="1.3" d="M5.2 6.2h2V3h2v3.2h2V3h2v3.2h2V3h2v3.2h1.6V17H5.2Z"/><path fill="' +
      tan +
      '" stroke="' +
      ink +
      '" stroke-width="1" d="M8.6 17v-3.6h2.8V17"/></svg>'
    );
  }

  function fortHtml(row) {
    const nation = nationByName(row.nation);
    const nationText = nation ? nationLabel(nation) : row.nation;
    return (
      '<div class="nb-pop"><h2>Fort</h2><p class="meta">' +
      esc(nationText) +
      '</p><p class="meta">' +
      esc(row.sector) +
      "</p></div>"
    );
  }

  function fortIcons(grown, zoom) {
    if (zoom < 6) return [];
    const anchors = sectorAnchors();
    const used = {};
    const items = [];
    (state.buildings || []).forEach(function (row) {
      if (!buildingVisible(row)) return;
      const anchor = anchors.get(row.sector);
      if (!anchor) return;
      if (isConcealed(row.province) || isConcealed(anchor.province)) return;
      if (pointConcealed(anchor.x, anchor.y)) return;
      if (!pointSeen(anchor.x, anchor.y, grown)) return;
      const slot = used[row.sector] || 0;
      used[row.sector] = slot + 1;
      const scaffold = row.status === "building";
      const anchorX = -10 - slot * 14;
      items.push({
        x: anchor.x,
        y: anchor.y,
        size: 12,
        anchorX: anchorX,
        anchorY: 12,
        z: 480,
        title: "Fort",
        image: iconImage(fortSvg(scaffold)),
        onClick: function (event) {
          openPopup(event.latlng, fortHtml(row));
        },
      });
    });
    return items;
  }

  function renderInfra() {
    const map = state.map;
    if (!map) return;
    const zoom = map.getZoom();
    const band = zoom < 4 ? 0 : zoom < 5 ? 4 : zoom < 6 ? 5 : 6;
    const view = map.getBounds();
    const pad = state.infraPad;
    if (
      pad &&
      state.infraLayer &&
      pad.band === band &&
      pad.history === state.historyIndex &&
      pad.stamp === state.infraStamp &&
      padHolds(pad, view)
    ) {
      return;
    }
    const grown = view.pad(0.22);
    state.infraPad = {
      band: band,
      history: state.historyIndex,
      stamp: state.infraStamp || 0,
      bounds: grown,
    };
    if (state.infraLayer && map.hasLayer(state.infraLayer)) map.removeLayer(state.infraLayer);
    const group = L.layerGroup();
    const items = collectInfra();
    if (zoom >= infraMinZoom("road")) {
      Object.keys(items.roads).forEach(function (id) {
        const road = items.roads[id];
        if (road.points && road.points.length >= 2) {
          let minX = Infinity;
          let minY = Infinity;
          let maxX = -Infinity;
          let maxY = -Infinity;
          for (let i = 0; i < road.points.length; i++) {
            const x = road.points[i][0];
            const y = road.points[i][1];
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
          }
          if (outsideView(minX, minY, maxX, maxY, grown)) return;
        }
        const stops = roadPoints(road);
        if (!stops) return;
        const drawnStops = wraps() ? presentPath(stops) : stops;
        const line = L.polyline(
          drawnStops.map(function (pt) {
            return [pt[1], pt[0]];
          }),
          {
            pane: "infra",
            renderer: state.infraRenderer,
            color: "#c4a574",
            weight: 1.75,
            opacity: 0.95,
            dashArray: "7 5",
            lineCap: "butt",
            lineJoin: "round",
            interactive: true,
          }
        );
        line.on("click", function (event) {
          L.DomEvent.stopPropagation(event);
          openPopup(event.latlng, infraHtml({ type: "road", name: road.name || "Road", nation: road.nation }));
        });
        line.addTo(group);
      });
    }
    const icons = [];
    Object.keys(items.places).forEach(function (id) {
      const place = items.places[id];
      if (place.type === "village" || place.type === "city" || place.type === "town" || place.type === "capital") return;
      if (zoom < infraMinZoom(place.type)) return;
      const xy = placePoint(place);
      if (!xy || !pointSeen(xy[0], xy[1], grown)) return;
      const size = place.type === "capital" ? 18 : place.type === "city" || place.type === "fort" || place.type === "port" || place.type === "shipyard" ? 16 : 14;
      const anchorY = place.type === "capital" ? 0 : size / 2;
      icons.push({
        x: xy[0],
        y: xy[1],
        size: size,
        anchorX: size / 2,
        anchorY: anchorY,
        z: place.type === "capital" ? 260 : 180,
        title: place.name || kindLabel(place.type),
        image: iconImage(infraSvg(place.type)),
        onClick: function (event) {
          openPlacePopup(event.latlng, infraHtml(place), place.nation, place.province);
        },
      });
    });
    ledgerIcons(grown, zoom, false).forEach(function (item) {
      icons.push(item);
    });
    fortIcons(grown, zoom).forEach(function (item) {
      icons.push(item);
    });
    addIconCanvas(group, icons);
    state.infraLayer = group;
    syncInfraVisibility();
  }

  function villageHtml(entry) {
    const name = entry.name || "Village";
    const nation = infraNationText(entry) || "Unclaimed";
    return '<div class="nb-pop"><h2>' + esc(name) + '</h2><p class="tier">Village</p><p class="meta">' + esc(nation) + "</p></div>";
  }

  function renderVillages() {
    const map = state.map;
    if (!map) return;
    if (!state.overlays.sectors || map.getZoom() < 7) {
      dropLayer(state.villageLayer);
      state.villageLayer = null;
      state.villagePad = null;
      return;
    }
    const view = map.getBounds();
    const sig = String(state.historyIndex || 0) + ":" + String(state.infraStamp || 0);
    const pad = state.villagePad;
    if (pad && pad.sig === sig && state.villageLayer && padHolds(pad, view)) return;
    dropLayer(state.villageLayer);
    const grown = view.pad(0.22);
    const group = L.layerGroup();
    addIconCanvas(group, ledgerIcons(grown, map.getZoom(), true));
    state.villageLayer = group;
    state.villagePad = { sig: sig, bounds: grown, empty: !group.getLayers().length };
    if (!state.villagePad.empty) group.addTo(map);
  }

  function applyInfra(collection) {
    if (collection) {
      state.infraRaw = collection;
      // A new infrastructure file can move ports and roads. A history tick
      // passes no collection: keep the route cache and only restamp the layer.
      state.tradeGeom = null;
      state.tradePad = null;
      if (state.tradeGeomCache) state.tradeGeomCache.clear();
    }
    state.infraStamp = (state.infraStamp || 0) + 1;
    state.infraPad = null;
    state.infraCatalog = null;
    renderInfra();
    renderVillages();
  }

  function tradeEndpoint(value) {
    if (!value) return null;
    const nation = Number(value.nation != null ? value.nation : value.nation_id);
    const settlement = value.settlement != null ? value.settlement : value.name;
    if (!isFinite(nation) || settlement == null || String(settlement).trim() === "") return null;
    return { nation: nation, settlement: String(settlement) };
  }

  function catalogRoute(row) {
    if (!row || row.public !== true) return null;
    const kind = String(row.kind || "").toLowerCase();
    const status = String(row.status || "").toLowerCase();
    if (kind !== "land" && kind !== "sea") return null;
    if (status !== "active" && status !== "disrupted") return null;
    const from = tradeEndpoint(row.from);
    const to = tradeEndpoint(row.to);
    if (!from || !to) return null;
    const goods = row.goods == null ? "" : String(row.goods);
    if (!goods.trim()) return null;
    const id = row.id != null && row.id !== "" ? String(row.id) : kind + "-" + from.nation + "-" + to.nation + "-" + from.settlement;
    return {
      id: id,
      from: from,
      to: to,
      kind: kind,
      goods: goods,
      status: status,
      public: true,
      cycle: row.cycle,
      round: row.round,
    };
  }

  function collectTrade() {
    const raw = state.tradeRaw || { routes: [] };
    const fromHistory = (state.historyView && state.historyView.trade) || { routes: [], removed: [] };
    const removed = {};
    (fromHistory.removed || []).forEach(function (id) {
      removed[String(id)] = true;
    });
    const routes = {};
    (raw.routes || []).forEach(function (row) {
      const route = catalogRoute(row);
      if (!route || removed[route.id] || !infraDateVisible(route)) return;
      routes[route.id] = route;
    });
    (fromHistory.routes || []).forEach(function (route) {
      if (!route || route.public !== true || removed[route.id] || !infraDateVisible(route)) return;
      routes[route.id] = route;
    });
    return routes;
  }

  function placeCatalog() {
    const items = collectInfra();
    if (state.placeCatalogKey === state.infraCatalogKey && state.placeByName && state.portByNation) return;
    const byName = new Map();
    const portByNation = new Map();
    Object.keys(items.places).forEach(function (id) {
      const place = items.places[id];
      const nation = Number(place.nation);
      const name = String(place.name || "").trim().toLowerCase();
      if (name) byName.set(nation + "|" + name, place);
      if (place.type === "port") portByNation.set(nation, place);
    });
    state.placeByName = byName;
    state.portByNation = portByNation;
    state.placeCatalogKey = state.infraCatalogKey;
  }

  function findSettlement(endpoint) {
    const want = String(endpoint.settlement || "").trim().toLowerCase();
    const nation = Number(endpoint.nation);
    if (!want || !isFinite(nation)) return null;
    placeCatalog();
    return state.placeByName.get(nation + "|" + want) || null;
  }

  function findPort(nationId) {
    placeCatalog();
    return state.portByNation.get(Number(nationId)) || null;
  }

  function resolveTradeEnd(endpoint, kind) {
    if (!endpoint) return null;
    let place = findSettlement(endpoint);
    if (kind === "sea" && (!place || place.type !== "port")) place = findPort(endpoint.nation);
    if (!place) return null;
    const xy = placePoint(place);
    return xy ? { place: place, xy: xy } : null;
  }

  // Open water and known land, one byte per lookup cell. Route search used to
  // test fog polygons and wrap the x index on every visited cell.
  function ensureWaterMask() {
    const lut = state.lut;
    const meta = state.meta;
    if (!lut || !meta) return null;
    const key = String(state.fogStamp || 0) + ":" + lut.length;
    if (state.waterMask && state.waterMaskKey === key) return state.waterMask;
    const w = meta.lookup_width;
    const h = meta.lookup_height;
    const scale = meta.lookup_scale;
    const wrap = !!meta.wrap_x;
    const boxes = [];
    if (wrap) {
      (state.fogRings || []).forEach(function (rings) {
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        rings.forEach(function (ring) {
          for (let i = 0; i < ring.length; i++) {
            const x = ring[i][0];
            const y = ring[i][1];
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
          }
        });
        if (minX !== Infinity) boxes.push([minX, minY, maxX, maxY, rings]);
      });
    }
    function inFog(x, y) {
      for (let i = 0; i < boxes.length; i++) {
        const box = boxes[i];
        if (x < box[0] || y < box[1] || x > box[2] || y > box[3]) continue;
        if (window.NB_HISTORY && window.NB_HISTORY.pointInRings(x, y, box[4])) return true;
      }
      return false;
    }
    const mask = new Uint8Array(lut.length);
    for (let ly = 0; ly < h; ly++) {
      const y = ly * scale + scale / 2;
      if (y < 0 || y > meta.height) continue;
      const row = ly * w;
      for (let lx = 0; lx < w; lx++) {
        if ((lut[row + lx] || 0) !== 0) continue;
        const x = lx * scale + scale / 2;
        if (!wrap) {
          if (lx * scale < meta.hidden_west_of || x > meta.width) continue;
        } else if (boxes.length && inFog(x, y)) continue;
        mask[row + lx] = 1;
      }
    }
    state.waterMask = mask;
    state.waterMaskKey = key;
    return mask;
  }

  function ensureLandMask() {
    const lut = state.lut;
    const meta = state.meta;
    if (!lut || !meta) return null;
    if (state.landMask && state.landMask.length === lut.length) return state.landMask;
    const w = meta.lookup_width;
    const scale = meta.lookup_scale;
    const wrap = !!meta.wrap_x;
    const mask = new Uint8Array(lut.length);
    for (let i = 0; i < lut.length; i++) {
      const id = lut[i] || 0;
      if (!id || !state.provinces.has(id)) continue;
      if (!wrap && (i % w) * scale < meta.hidden_west_of) continue;
      mask[i] = 1;
    }
    state.landMask = mask;
    return mask;
  }

  function landCell(lx, ly) {
    const meta = state.meta;
    const lut = state.lut;
    if (!meta || !lut) return false;
    const h = meta.lookup_height;
    const w = meta.lookup_width;
    if (ly < 0 || ly >= h) return false;
    if (lx < 0 || lx >= w) {
      if (!meta.wrap_x) return false;
      lx = tileX(lx, w);
    } else if (!meta.wrap_x && lx * meta.lookup_scale < meta.hidden_west_of) return false;
    const mask = ensureLandMask();
    const index = ly * w + lx;
    if (!mask || mask[index] !== 1) return false;
    return !isConcealed(lut[index]);
  }

  function seaCell(lx, ly) {
    const meta = state.meta;
    const lut = state.lut;
    if (!meta || !lut) return false;
    const h = meta.lookup_height;
    const w = meta.lookup_width;
    if (ly < 0 || ly >= h) return false;
    if (lx < 0 || lx >= w) {
      if (!meta.wrap_x) return false;
      lx = tileX(lx, w);
    } else if (!meta.wrap_x && lx * meta.lookup_scale < meta.hidden_west_of) return false;
    const mask = ensureWaterMask();
    if (!mask || mask[ly * w + lx] !== 1) return false;
    const seas = state.historyView && state.historyView.concealedSeas;
    if (!seas || !seas.length) return true;
    const scale = meta.lookup_scale;
    return !concealedSeaAt(lx * scale + scale / 2, ly * scale + scale / 2);
  }

  function nearestCell(lx, ly, walk, radius) {
    if (walk(lx, ly)) return [lx, ly];
    for (let r = 1; r <= radius; r++) {
      for (let dy = -r; dy <= r; dy++) {
        for (let dx = -r; dx <= r; dx++) {
          if (Math.max(Math.abs(dx), Math.abs(dy)) !== r) continue;
          if (walk(lx + dx, ly + dy)) return [lx + dx, ly + dy];
        }
      }
    }
    return null;
  }

  function segmentSamples(a, b) {
    const dist = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const steps = Math.max(1, Math.ceil(dist / 2));
    const out = [];
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
    }
    return out;
  }

  function segmentOnSurface(a, b, walk) {
    const scale = state.meta.lookup_scale;
    const samples = segmentSamples(a, b);
    for (let i = 0; i < samples.length; i++) {
      if (!walk(Math.floor(samples[i][0] / scale), Math.floor(samples[i][1] / scale))) return false;
    }
    return true;
  }

  function surfaceKind(x, y) {
    const scale = state.meta.lookup_scale;
    const lx = Math.floor(x / scale);
    const ly = Math.floor(y / scale);
    if (pointConcealed(x, y)) return "hide";
    if (seaCell(lx, ly)) return "sea";
    if (landCell(lx, ly)) return "land";
    return "bad";
  }

  function pathAllowed(points, mode) {
    if (!points || points.length < 2 || !state.meta) return false;
    for (let i = 1; i < points.length; i++) {
      const flags = segmentSamples(points[i - 1], points[i]).map(function (pt) {
        return surfaceKind(pt[0], pt[1]);
      });
      if (flags.some(function (flag) { return flag === "hide" || flag === "bad"; })) return false;
      if (mode === "land") {
        if (flags.some(function (flag) { return flag !== "land"; })) return false;
        continue;
      }
      const first = i === 1;
      const last = i === points.length - 1;
      if (!first && !last) {
        if (flags.some(function (flag) { return flag !== "sea"; })) return false;
        continue;
      }
      if (first) {
        const seaAt = flags.indexOf("sea");
        if (seaAt < 0) return false;
        if (flags.slice(0, seaAt).some(function (flag) { return flag !== "land"; })) return false;
        if (flags.slice(seaAt).some(function (flag) { return flag !== "sea"; })) return false;
      } else {
        let lastSea = -1;
        flags.forEach(function (flag, index) {
          if (flag === "sea") lastSea = index;
        });
        if (lastSea < 0) return false;
        if (flags.slice(0, lastSea + 1).some(function (flag) { return flag !== "sea"; })) return false;
        if (flags.slice(lastSea + 1).some(function (flag) { return flag !== "land"; })) return false;
      }
    }
    return true;
  }

  function perpDist(point, a, b) {
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const len = Math.hypot(dx, dy);
    if (len < 1e-6) return Math.hypot(point[0] - a[0], point[1] - a[1]);
    return Math.abs((point[0] - a[0]) * dy - (point[1] - a[1]) * dx) / len;
  }

  function simplifySurface(points, tolerance, walk) {
    if (!points || points.length < 3) return points ? points.slice() : [];
    const keep = new Uint8Array(points.length);
    keep[0] = 1;
    keep[points.length - 1] = 1;
    const stack = [[0, points.length - 1]];
    while (stack.length) {
      const span = stack.pop();
      const start = span[0];
      const end = span[1];
      let maxD = 0;
      let index = -1;
      for (let i = start + 1; i < end; i++) {
        const dist = perpDist(points[i], points[start], points[end]);
        if (dist > maxD) {
          maxD = dist;
          index = i;
        }
      }
      const shortcut = maxD <= tolerance && segmentOnSurface(points[start], points[end], walk);
      if (!shortcut && index !== -1) {
        keep[index] = 1;
        if (index - start > 1) stack.push([start, index]);
        if (end - index > 1) stack.push([index, end]);
      }
    }
    const out = [];
    for (let i = 0; i < points.length; i++) if (keep[i]) out.push(points[i]);
    return out;
  }

  function bfsCells(start, goal, walk, pad, mask) {
    const meta = state.meta;
    const westCell = meta.wrap_x ? 0 : Math.ceil(meta.hidden_west_of / meta.lookup_scale);
    const minX = Math.max(westCell, Math.min(start[0], goal[0]) - pad);
    const maxX = Math.min(meta.lookup_width - 1, Math.max(start[0], goal[0]) + pad);
    const minY = Math.max(0, Math.min(start[1], goal[1]) - pad);
    const maxY = Math.min(meta.lookup_height - 1, Math.max(start[1], goal[1]) + pad);
    if (start[0] < minX || goal[0] < minX || start[0] > maxX || goal[0] > maxX) return null;
    if (start[1] < minY || goal[1] < minY || start[1] > maxY || goal[1] > maxY) return null;
    const spanX = maxX - minX + 1;
    const spanY = maxY - minY + 1;
    const count = spanX * spanY;
    if (count < 1 || count > 450000) return null;
    const parent = new Int32Array(count);
    parent.fill(-1);
    function at(x, y) {
      return (y - minY) * spanX + (x - minX);
    }
    const gridW = meta.lookup_width;
    const gridH = meta.lookup_height;
    function open(x, y) {
      if (mask) return y >= 0 && x >= 0 && y < gridH && x < gridW && mask[y * gridW + x] === 1;
      return walk(x, y);
    }
    const source = at(start[0], start[1]);
    parent[source] = source;
    const qx = new Int32Array(count);
    const qy = new Int32Array(count);
    let head = 0;
    let tail = 0;
    qx[tail] = start[0];
    qy[tail] = start[1];
    tail += 1;
    const dirs = [
      [1, 0],
      [-1, 0],
      [0, 1],
      [0, -1],
      [1, 1],
      [1, -1],
      [-1, 1],
      [-1, -1],
    ];
    let found = false;
    while (head < tail) {
      const x = qx[head];
      const y = qy[head];
      head += 1;
      if (x === goal[0] && y === goal[1]) {
        found = true;
        break;
      }
      for (let d = 0; d < dirs.length; d++) {
        const nx = x + dirs[d][0];
        const ny = y + dirs[d][1];
        if (nx < minX || ny < minY || nx > maxX || ny > maxY) continue;
        if (!open(nx, ny)) continue;
        if (dirs[d][0] && dirs[d][1] && (!open(x + dirs[d][0], y) || !open(x, y + dirs[d][1]))) continue;
        const next = at(nx, ny);
        if (parent[next] !== -1) continue;
        parent[next] = at(x, y);
        qx[tail] = nx;
        qy[tail] = ny;
        tail += 1;
      }
    }
    if (!found) return null;
    const cells = [];
    let cur = at(goal[0], goal[1]);
    let guard = 0;
    while (guard < count) {
      cells.push([minX + (cur % spanX), minY + Math.floor(cur / spanX)]);
      if (cur === source) break;
      cur = parent[cur];
      if (cur < 0) return null;
      guard += 1;
    }
    if (cur !== source) return null;
    cells.reverse();
    return cells;
  }

  function surfacePath(ax, ay, bx, by, mode) {
    const meta = state.meta;
    if (!meta || !state.lut) return null;
    const scale = meta.lookup_scale;
    const walk = mode === "sea" ? seaCell : landCell;
    let mask = null;
    if (mode === "sea") {
      const seas = state.historyView && state.historyView.concealedSeas;
      if (!seas || !seas.length) mask = ensureWaterMask();
    } else {
      const hidden = state.historyView && state.historyView.concealedProvinces;
      if (!hidden || !Object.keys(hidden).length) mask = ensureLandMask();
    }
    const radius = mode === "sea" ? 8 : 6;
    const start = nearestCell(Math.floor(ax / scale), Math.floor(ay / scale), walk, radius);
    const goal = nearestCell(Math.floor(bx / scale), Math.floor(by / scale), walk, radius);
    if (!start || !goal) return null;
    const sep = Math.hypot(goal[0] - start[0], goal[1] - start[1]);
    let pad = Math.max(40, Math.ceil(sep));
    let cells = null;
    for (let attempt = 0; attempt < 3 && !cells; attempt++) {
      cells = bfsCells(start, goal, walk, pad, mask);
      pad *= 2;
    }
    if (!cells || !cells.length) return null;
    let points = cells.map(function (cell) {
      return [cell[0] * scale + scale / 2, cell[1] * scale + scale / 2];
    });
    points = simplifySurface(points, 10, walk);
    if (mode === "sea") points = [[ax, ay]].concat(points, [[bx, by]]);
    else {
      if (Math.hypot(points[0][0] - ax, points[0][1] - ay) > 0.5) {
        if (!segmentOnSurface([ax, ay], points[0], walk)) return null;
        points.unshift([ax, ay]);
      }
      const last = points[points.length - 1];
      if (Math.hypot(last[0] - bx, last[1] - by) > 0.5) {
        if (!segmentOnSurface(last, [bx, by], walk)) return null;
        points.push([bx, by]);
      }
    }
    return pathAllowed(points, mode) ? points : null;
  }

  function buildRoadGraph() {
    const items = collectInfra();
    const nodes = new Map();
    function ensure(x, y) {
      const key = Math.round(x) + "," + Math.round(y);
      let node = nodes.get(key);
      if (!node) {
        node = { key: key, x: x, y: y, edges: [] };
        nodes.set(key, node);
      }
      return node;
    }
    Object.keys(items.roads).forEach(function (id) {
      const stops = roadPoints(items.roads[id]);
      if (!stops || stops.length < 2) return;
      const a = ensure(stops[0][0], stops[0][1]);
      const b = ensure(stops[stops.length - 1][0], stops[stops.length - 1][1]);
      if (a === b) return;
      let length = 0;
      for (let i = 1; i < stops.length; i++) {
        length += Math.hypot(stops[i][0] - stops[i - 1][0], stops[i][1] - stops[i - 1][1]);
      }
      a.edges.push({ to: b, points: stops, length: length });
      const reversed = stops.slice().reverse();
      b.edges.push({ to: a, points: reversed, length: length });
    });
    const parent = new Map();
    function find(key) {
      let root = parent.get(key);
      if (root == null) {
        parent.set(key, key);
        root = key;
      }
      if (root !== key) {
        root = find(root);
        parent.set(key, root);
      }
      return root;
    }
    function unite(a, b) {
      const ra = find(a);
      const rb = find(b);
      if (ra !== rb) parent.set(ra, rb);
    }
    nodes.forEach(function (node) {
      find(node.key);
      node.edges.forEach(function (edge) {
        unite(node.key, edge.to.key);
      });
    });
    return { nodes: nodes, find: find };
  }

  function snapNode(nodes, x, y, maxDist) {
    let best = null;
    let bestD = maxDist;
    nodes.forEach(function (node) {
      const dist = Math.hypot(node.x - x, node.y - y);
      if (dist <= bestD) {
        best = node;
        bestD = dist;
      }
    });
    return best;
  }

  function dijkstra(start) {
    const dist = new Map();
    const prev = new Map();
    dist.set(start.key, 0);
    const heap = [];
    function push(node, weight) {
      heap.push({ node: node, d: weight });
      let i = heap.length - 1;
      while (i > 0) {
        const parentIndex = (i - 1) >> 1;
        if (heap[parentIndex].d <= heap[i].d) break;
        const tmp = heap[parentIndex];
        heap[parentIndex] = heap[i];
        heap[i] = tmp;
        i = parentIndex;
      }
    }
    function pop() {
      const top = heap[0];
      const last = heap.pop();
      if (heap.length && last) {
        heap[0] = last;
        let i = 0;
        for (;;) {
          const left = i * 2 + 1;
          const right = left + 1;
          let small = i;
          if (left < heap.length && heap[left].d < heap[small].d) small = left;
          if (right < heap.length && heap[right].d < heap[small].d) small = right;
          if (small === i) break;
          const tmp = heap[small];
          heap[small] = heap[i];
          heap[i] = tmp;
          i = small;
        }
      }
      return top;
    }
    push(start, 0);
    while (heap.length) {
      const cur = pop();
      if (cur.d !== dist.get(cur.node.key)) continue;
      cur.node.edges.forEach(function (edge) {
        const next = cur.d + edge.length;
        const old = dist.get(edge.to.key);
        if (old == null || next < old) {
          dist.set(edge.to.key, next);
          prev.set(edge.to.key, { from: cur.node.key, points: edge.points });
          push(edge.to, next);
        }
      });
    }
    return { dist: dist, prev: prev };
  }

  function roadPath(start, goal) {
    if (!start || !goal) return null;
    if (start.key === goal.key) return [[start.x, start.y]];
    const found = dijkstra(start);
    if (!found.prev.has(goal.key)) return null;
    const parts = [];
    let key = goal.key;
    let guard = 0;
    while (key !== start.key && guard < 100000) {
      const step = found.prev.get(key);
      if (!step) return null;
      parts.push(step.points);
      key = step.from;
      guard += 1;
    }
    if (key !== start.key) return null;
    parts.reverse();
    const out = [];
    parts.forEach(function (pts) {
      for (let i = 0; i < pts.length; i++) {
        if (i === 0 && out.length) continue;
        out.push(pts[i]);
      }
    });
    return out.length >= 2 ? out : null;
  }

  function concatPaths(parts) {
    const out = [];
    parts.forEach(function (pts) {
      if (!pts) return;
      for (let i = 0; i < pts.length; i++) {
        if (out.length && Math.hypot(out[out.length - 1][0] - pts[i][0], out[out.length - 1][1] - pts[i][1]) < 0.5) continue;
        out.push(pts[i]);
      }
    });
    return out.length >= 2 ? out : null;
  }

  function routeHidden(points) {
    for (let i = 0; i < points.length; i++) {
      if (pointConcealed(points[i][0], points[i][1])) return true;
      if (i > 0 && segmentConcealed(points[i - 1], points[i])) return true;
    }
    return false;
  }

  function anchorEnds(points, a, b) {
    if (!points || points.length < 2) return points;
    const out = points.slice();
    if (Math.hypot(out[0][0] - a[0], out[0][1] - a[1]) > 1 && Math.hypot(out[0][0] - a[0], out[0][1] - a[1]) <= 36 && segmentOnSurface(a, out[0], landCell)) out.unshift(a);
    const last = out[out.length - 1];
    if (Math.hypot(last[0] - b[0], last[1] - b[1]) > 1 && Math.hypot(last[0] - b[0], last[1] - b[1]) <= 36 && segmentOnSurface(last, b, landCell)) out.push(b);
    return out;
  }

  function borderStitch(graph, snapA, snapB, a, b) {
    const rootA = graph.find(snapA.key);
    const rootB = graph.find(snapB.key);
    const listA = [];
    const listB = [];
    graph.nodes.forEach(function (node) {
      const root = graph.find(node.key);
      if (root === rootA) listA.push(node);
      else if (root === rootB) listB.push(node);
    });
    if (!listA.length || !listB.length) return null;
    const pairs = [];
    function consider(na, nb) {
      const gap = Math.hypot(na.x - nb.x, na.y - nb.y);
      pairs.push({ a: na, b: nb, gap: gap });
    }
    if (listA.length * listB.length <= 20000) {
      for (let i = 0; i < listA.length; i++) {
        for (let j = 0; j < listB.length; j++) consider(listA[i], listB[j]);
      }
    } else {
      function nearest(list, x, y, limit) {
        return list
          .slice()
          .sort(function (p, q) {
            return Math.hypot(p.x - x, p.y - y) - Math.hypot(q.x - x, q.y - y);
          })
          .slice(0, limit);
      }
      [
        [nearest(listA, b[0], b[1], 16), nearest(listB, b[0], b[1], 16)],
        [nearest(listA, a[0], a[1], 16), nearest(listB, a[0], a[1], 16)],
      ].forEach(function (pair) {
        pair[0].forEach(function (na) {
          pair[1].forEach(function (nb) {
            consider(na, nb);
          });
        });
      });
    }
    pairs.sort(function (p, q) {
      return p.gap - q.gap;
    });
    const seen = {};
    const picked = [];
    const minGap = pairs.length ? pairs[0].gap : 0;
    for (let i = 0; i < pairs.length && picked.length < 8; i++) {
      if (pairs[i].gap > minGap * 1.35 + 16) break;
      const key = pairs[i].a.key + ">" + pairs[i].b.key;
      if (seen[key]) continue;
      seen[key] = true;
      picked.push(pairs[i]);
    }
    const distA = dijkstra(snapA).dist;
    const distB = dijkstra(snapB).dist;
    let best = null;
    for (let i = 0; i < picked.length; i++) {
      const hop = surfacePath(picked[i].a.x, picked[i].a.y, picked[i].b.x, picked[i].b.y, "land");
      if (!hop) continue;
      let hopLen = 0;
      for (let k = 1; k < hop.length; k++) hopLen += Math.hypot(hop[k][0] - hop[k - 1][0], hop[k][1] - hop[k - 1][1]);
      const alongA = distA.get(picked[i].a.key);
      const alongB = distB.get(picked[i].b.key);
      if (alongA == null || alongB == null) continue;
      const score = alongA + hopLen + alongB;
      if (!best || score < best.score) best = { pair: picked[i], hop: hop, score: score };
    }
    if (!best) return null;
    const left = roadPath(snapA, best.pair.a);
    const right = roadPath(best.pair.b, snapB);
    if (!left || !right) return null;
    return concatPaths([left, best.hop, right]);
  }

  function landRoutePoints(a, b, graph) {
    const snapA = graph ? snapNode(graph.nodes, a[0], a[1], 32) : null;
    const snapB = graph ? snapNode(graph.nodes, b[0], b[1], 32) : null;
    if (snapA && snapB) {
      let along = null;
      if (graph.find(snapA.key) === graph.find(snapB.key)) along = roadPath(snapA, snapB);
      else along = borderStitch(graph, snapA, snapB, a, b);
      if (along) {
        const anchored = anchorEnds(along, a, b);
        if (anchored && !routeHidden(anchored)) return anchored;
      }
    }
    return surfacePath(a[0], a[1], b[0], b[1], "land");
  }

  function concealmentKey() {
    const view = state.historyView;
    if (!view) return "";
    const provinces = Object.keys(view.concealedProvinces || {}).sort().join(",");
    const seas = (view.concealedSeas || [])
      .map(function (sea) {
        return sea.id;
      })
      .sort()
      .join(",");
    return provinces + "|" + seas;
  }

  // Paths depend on the ports, roads, and fog that are actually visible, not
  // on the slider index. Most turns share one geometry.
  function tradeContentSig() {
    const items = collectInfra();
    const routes = collectTrade();
    const ids = Object.keys(routes).sort();
    let sig = "f" + String(state.fogStamp || 0) + "|c" + concealmentKey();
    const placeIds = Object.keys(items.places).sort();
    for (let i = 0; i < placeIds.length; i++) {
      const place = items.places[placeIds[i]];
      sig += "|p" + place.id + ":" + place.type + ":" + place.x + ":" + place.y + ":" + place.name + ":" + place.nation;
    }
    const roadIds = Object.keys(items.roads).sort();
    for (let i = 0; i < roadIds.length; i++) {
      const road = items.roads[roadIds[i]];
      const pts = road.points || [];
      const provinces = road.provinces || [];
      sig += "|r" + road.id + ":" + provinces.join(".");
      if (pts.length) {
        const a = pts[0];
        const b = pts[pts.length - 1];
        sig += ":" + pts.length + ":" + a[0] + "," + a[1] + ":" + b[0] + "," + b[1];
      }
    }
    for (let i = 0; i < ids.length; i++) {
      const route = routes[ids[i]];
      sig +=
        "|t" +
        route.id +
        ":" +
        route.kind +
        ":" +
        route.status +
        ":" +
        route.from.nation +
        ":" +
        route.from.settlement +
        ":" +
        route.to.nation +
        ":" +
        route.to.settlement;
    }
    return sig;
  }

  function tradeGeometry() {
    const sig = tradeContentSig();
    if (state.tradeGeom && state.tradeGeomSig === sig) return state.tradeGeom;
    if (!state.tradeGeomCache) state.tradeGeomCache = new Map();
    const cached = state.tradeGeomCache.get(sig);
    if (cached) {
      state.tradeGeom = cached;
      state.tradeGeomSig = sig;
      return cached;
    }
    const routes = collectTrade();
    const ids = Object.keys(routes);
    const lines = [];
    if (ids.length && state.lut) {
      let graph = null;
      ids.forEach(function (id) {
        const route = routes[id];
        const from = resolveTradeEnd(route.from, route.kind);
        const to = resolveTradeEnd(route.to, route.kind);
        if (!from || !to) return;
        let points = null;
        if (route.kind === "sea") points = surfacePath(from.xy[0], from.xy[1], to.xy[0], to.xy[1], "sea");
        else {
          if (!graph) graph = buildRoadGraph();
          points = landRoutePoints(from.xy, to.xy, graph);
        }
        if (!points || points.length < 2) return;
        lines.push({ route: route, points: points });
      });
    }
    state.tradeGeom = lines;
    state.tradeGeomSig = sig;
    state.tradeGeomCache.set(sig, lines);
    return lines;
  }

  function tradeStyle(route) {
    if (route.status === "disrupted") return { core: "#BC0501", glow: "#f6c1be", dash: "7 6" };
    if (route.kind === "sea") return { core: "#7ecbff", glow: "#d7f1ff", dash: null };
    return { core: "#e2b340", glow: "#fff1c2", dash: null };
  }

  function tradeHtml(route) {
    const fromNation = state.nationsById.get(Number(route.from.nation));
    const toNation = state.nationsById.get(Number(route.to.nation));
    const fromLabel = fromNation ? nationLabel(fromNation) : "Unclaimed";
    const toLabel = toNation ? nationLabel(toNation) : "Unclaimed";
    const title = route.from.settlement + " and " + route.to.settlement;
    const kind = route.kind === "sea" ? "Sea route" : "Land route";
    const status = route.status === "disrupted" ? "Disrupted" : "Active";
    return (
      '<div class="nb-pop"><h2>' +
      esc(title) +
      '</h2><p class="tier">' +
      esc(kind) +
      '</p><p class="meta">' +
      esc(fromLabel) +
      " and " +
      esc(toLabel) +
      '</p><p class="meta">' +
      esc(route.goods) +
      '</p><p class="meta">' +
      esc(status) +
      "</p></div>"
    );
  }

  function tradeLatLngs(points) {
    const drawn = wraps() ? presentPath(points) : points;
    return drawn.map(function (pt) {
      return [pt[1], pt[0]];
    });
  }

  function renderTrade() {
    const map = state.map;
    if (!map) return;
    if (!state.overlays.trade) {
      if (state.tradeLayer && map.hasLayer(state.tradeLayer)) map.removeLayer(state.tradeLayer);
      return;
    }
    const sig = tradeContentSig();
    const view = map.getBounds();
    const pad = state.tradePad;
    if (pad && state.tradeLayer && map.hasLayer(state.tradeLayer) && pad.sig === sig && padHolds(pad, view)) return;
    const grown = view.pad(0.22);
    const lines = tradeGeometry();
    state.tradePad = { sig: sig, bounds: grown };
    if (state.tradeLayer && map.hasLayer(state.tradeLayer)) map.removeLayer(state.tradeLayer);
    const group = L.layerGroup();
    lines.forEach(function (line) {
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (let i = 0; i < line.points.length; i++) {
        const x = line.points[i][0];
        const y = line.points[i][1];
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
      }
      if (outsideView(minX, minY, maxX, maxY, grown)) return;
      const style = tradeStyle(line.route);
      const latlngs = tradeLatLngs(line.points);
      const cls = "nb-trade nb-trade-" + line.route.kind + " nb-trade-" + line.route.status;
      function stroke(extra) {
        const options = {
          pane: "trade",
          renderer: state.tradeRenderer,
          color: extra.color,
          weight: extra.weight,
          opacity: extra.opacity,
          lineCap: "round",
          lineJoin: "round",
          smoothFactor: 1,
          interactive: !!extra.interactive,
          className: cls,
        };
        if (extra.dash) options.dashArray = extra.dash;
        return L.polyline(latlngs, options);
      }
      stroke({ color: style.glow, weight: 7, opacity: 0.4, dash: style.dash, interactive: false }).addTo(group);
      stroke({ color: style.core, weight: 2.25, opacity: 0.95, dash: style.dash, interactive: false }).addTo(group);
      const hit = stroke({ color: style.core, weight: 14, opacity: 0.02, dash: null, interactive: true });
      hit.on("click", function (event) {
        L.DomEvent.stopPropagation(event);
        openPopup(event.latlng, tradeHtml(line.route));
      });
      hit.addTo(group);
    });
    state.tradeLayer = group;
    group.addTo(map);
  }

  function renderRivers() {
    const map = state.map;
    if (!map) return;
    const features = (state.rivers && state.rivers.features) || [];
    if (!features.length) {
      dropLayer(state.riverLayer);
      state.riverLayer = null;
      state.riverPad = null;
      return;
    }
    const view = map.getBounds();
    const pad = state.riverPad;
    if (pad && state.riverLayer && padHolds(pad, view)) return;
    const grown = view.pad(0.22);
    dropLayer(state.riverLayer);
    const group = L.layerGroup();
    features.forEach(function (feature) {
      const coords = feature.geometry && feature.geometry.coordinates;
      if (!coords || coords.length < 2) return;
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (let i = 0; i < coords.length; i++) {
        const x = coords[i][0];
        const y = coords[i][1];
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
      }
      if (outsideView(minX, minY, maxX, maxY, grown)) return;
      const flow = Math.max(1, Number((feature.properties && feature.properties.flow) || 1));
      const mouth = Math.min(3.6, 0.95 + Math.log10(flow) * 0.72);
      const source = Math.max(0.75, mouth * 0.36);
      const slices = coords.length > 8 ? 3 : 1;
      const step = Math.ceil(coords.length / slices);
      for (let slice = 0; slice < slices; slice++) {
        const part = coords.slice(slice * step, Math.min(coords.length, (slice + 1) * step + 1));
        if (part.length < 2) continue;
        const along = slices === 1 ? 1 : slice / (slices - 1);
        L.polyline(
          part.map(function (pt) {
            return [pt[1], pt[0]];
          }),
          {
            pane: "rivers",
            renderer: state.riverRenderer,
            color: "#5f9fbe",
            weight: source + (mouth - source) * along,
            opacity: 0.92,
            lineCap: "round",
            lineJoin: "round",
            smoothFactor: 1,
            interactive: false,
          }
        ).addTo(group);
      }
    });
    state.riverLayer = group;
    state.riverPad = { bounds: grown };
    if (group.getLayers().length) group.addTo(map);
  }

  function applyTrade(collection) {
    if (collection) state.tradeRaw = collection;
    state.tradeStamp = (state.tradeStamp || 0) + 1;
    state.tradeGeom = null;
    state.tradePad = null;
    if (state.tradeGeomCache) state.tradeGeomCache.clear();
    renderTrade();
  }

  function loadLookup(meta) {
    return new Promise(function (resolve, reject) {
      const image = new Image();
      image.onload = function () {
        if (image.width !== meta.lookup_width || image.height !== meta.lookup_height) {
          reject(new Error("Province lookup size does not match the map."));
          return;
        }
        const canvas = document.createElement("canvas");
        canvas.width = image.width;
        canvas.height = image.height;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(image, 0, 0);
        const pixels = ctx.getImageData(0, 0, image.width, image.height).data;
        const lut = new Uint16Array(image.width * image.height);
        for (let i = 0, p = 0; i < pixels.length; i += 4, p++) {
          lut[p] = pixels[i] + (pixels[i + 1] << 8);
        }
        resolve(lut);
      };
      image.onerror = function () {
        reject(new Error("Province lookup failed to load."));
      };
      image.src = "data/lookup.png";
    });
  }

  function nationColor(id) {
    dropPoliticsCache();
    if (!state.colorById) state.colorById = new Map();
    if (state.colorById.has(id)) return state.colorById.get(id);
    const nation = id && state.nationsById.get(id);
    const color = nation ? safeColor((unionLeader(nation) || nation).color) : "#E6E6EA";
    state.colorById.set(id, color);
    return color;
  }

  function provinceFillColor(id) {
    const prov = id && state.provinces.get(id);
    if (!prov) return null;
    const owner = legalOwnerId(id, prov);
    if (owner == null) return null;
    return nationColor(owner);
  }

  function bakedRecord(id) {
    return state.bakedProvinces && state.bakedProvinces.get(Number(id));
  }

  function bakedProvinceColor(id) {
    const rec = bakedRecord(id);
    if (rec && rec.color) return String(rec.color).toLowerCase();
    const layer = state.flatById && state.flatById.get(id);
    const color = layer && layer.feature && layer.feature.properties && layer.feature.properties.color;
    return color ? String(color).toLowerCase() : "";
  }

  function lighten(color, amount) {
    const rgb = hexToRgb(color);
    const mixed = rgb.map(function (channel) {
      return Math.round(channel + (255 - channel) * amount);
    });
    return (
      "#" +
      mixed
        .map(function (channel) {
          return channel.toString(16).padStart(2, "0");
        })
        .join("")
    );
  }

  function fogColor() {
    if (state.fogColor) return state.fogColor;
    const features = state.flatCollection && state.flatCollection.features;
    if (features) {
      for (let i = 0; i < features.length; i++) {
        const props = features[i].properties || {};
        if (props.kind === "fog" && props.color) {
          state.fogColor = props.color;
          return state.fogColor;
        }
      }
    }
    return "#dac092";
  }

  function isConcealed(id) {
    const view = state.historyView;
    return !!(view && view.concealedProvinces && view.concealedProvinces[id]);
  }

  function hasOwnerOverride(id) {
    const view = state.historyView;
    return !!(view && view.owners && Object.prototype.hasOwnProperty.call(view.owners, id));
  }

  function legalOwnerId(id, prov) {
    prov = prov || state.provinces.get(id);
    // History transfers accumulate. A province that has never been listed
    // falls through to world.json, which stores the latest owner.
    if (hasOwnerOverride(id)) return state.historyView.owners[id];
    return prov && prov.nation_id ? prov.nation_id : null;
  }

  function ownNationColor(id) {
    const nation = id && state.nationsById.get(id);
    if (!nation) return "#E6E6EA";
    return safeColor(nation.color);
  }

  function paintSpec(id, prov) {
    prov = prov || state.provinces.get(id);
    const owner = legalOwnerId(id, prov);
    const zoom = state.map ? state.map.getZoom() : 0;
    const api = window.NB_FILL;
    if (!api) return null;
    return api.provincePaint({
      owner: owner,
      bakedNationId: bakedNationId(id),
      bakedColor: bakedProvinceColor(id),
      ownColor: owner == null ? null : ownNationColor(owner),
      paintColor: owner == null ? null : provinceFillColor(id),
      mode: state.mode,
      flat: flatAmount(zoom),
      politicalOpacity: politicalOpacity(zoom),
    });
  }

  function colonyOf(id) {
    const view = state.historyView;
    if (!view || !view.colonies) return null;
    return view.colonies[id] || null;
  }

  function occupationOf(id) {
    const rows = (state.historyView && state.historyView.occupations) || [];
    for (let i = 0; i < rows.length; i++) {
      if (rows[i].province === id) return rows[i];
    }
    return null;
  }

  function revoltOf(id) {
    const rows = (state.historyView && state.historyView.revolts) || [];
    return rows.indexOf(id) >= 0;
  }

  function revoltSentence(id) {
    if (!revoltOf(id) || isConcealed(id)) return "";
    return '<p class="claim">In revolt</p>';
  }

  function eventsOf(id) {
    const rows = (state.historyView && state.historyView.events) || [];
    return rows.filter(function (row) { return row.province === id; });
  }

  function eventSentence(id) {
    if (isConcealed(id)) return "";
    return eventsOf(id)
      .map(function (row) {
        return '<p class="claim">Event: ' + esc(row.title) + (row.text ? " \u2014 " + esc(row.text) : "") + "</p>";
      })
      .join("");
  }

  function historyLook(id) {
    if (!state.historyView || isConcealed(id)) {
      return isConcealed(id) ? { fog: true } : {};
    }
    const colony = colonyOf(id);
    if (colony) {
      const color = nationColor(colony.owner);
      return {
        fill: lighten(color, colony.stage === "outpost" ? 0.62 : 0.38),
        stroke: color,
        dash: "1 5",
        weight: 2,
      };
    }
    if (hasOwnerOverride(id)) {
      const owner = state.historyView.owners[id];
      // A vassal keeps its own colour. The overlord tint is a separate wash.
      return { fill: owner == null ? "#E6E6EA" : ownNationColor(owner) };
    }
    return {};
  }

  function colonyLine(id) {
    const colony = colonyOf(id);
    if (!colony) return "";
    const nation = state.nationsById.get(colony.owner);
    const stage = colony.stage === "colony" ? "Colony" : "Outpost";
    const name = nation ? nationLabel(nation) : "nation " + colony.owner;
    return '<p class="meta">' + esc(stage + " of " + name) + "</p>";
  }

  function occupationSentence(id) {
    const occ = occupationOf(id);
    if (!occ || isConcealed(id)) return "";
    const owner = legalOwnerId(id);
    const ownerNation = owner && state.nationsById.get(owner);
    const occupier = state.nationsById.get(occ.occupier);
    let text = "Owned by " + (ownerNation ? nationLabel(ownerNation) : "nobody");
    text += ", occupied by " + (occupier ? nationLabel(occupier) : "nation " + occ.occupier);
    if (occ.war) text += " (war: " + occ.war + ")";
    return '<p class="claim">' + esc(text) + "</p>";
  }

  function provinceSearchLabel(id, prov) {
    const colony = colonyOf(id);
    if (colony) return colony.stage === "colony" ? "Colony" : "Outpost";
    const owner = legalOwnerId(id, prov);
    const nation = owner && state.nationsById.get(owner);
    return nation ? nationLabel(nation) : "Unclaimed";
  }

  function workTypeLabel(type) {
    return type === "reclaimed" ? "Reclaimed land" : "Land bridge";
  }

  function workHtml(work) {
    const owner = work.owner && state.nationsById.get(work.owner);
    const building = work.status === "building";
    return (
      '<div class="nb-pop"><h2><i style="background:' +
      esc(nationColor(work.owner)) +
      '"></i>' +
      esc(work.name) +
      '</h2><p class="tier">' +
      esc(workTypeLabel(work.type)) +
      (building ? " · under construction" : "") +
      '</p><p class="meta">Province ' +
      work.id +
      '</p><p class="meta">Owned by ' +
      esc(owner ? nationLabel(owner) : work.owner ? "nation " + work.owner : "nobody") +
      "</p></div>"
    );
  }

  function markerHtml(marker) {
    const owner = marker.owner && state.nationsById.get(marker.owner);
    const kind = marker.kind === "army" ? "Army" : "Battle";
    return (
      '<div class="nb-pop"><h2>' +
      esc(marker.name) +
      '</h2><p class="tier">' +
      kind +
      "</p>" +
      (owner ? '<p class="meta">' + esc(nationLabel(owner)) + "</p>" : "") +
      (marker.text ? "<p>" + esc(marker.text) + "</p>" : "") +
      "</div>"
    );
  }

  function unexploredHtml(western) {
    const text = western ? "The western lands are unexplored." : "This part of the world is unexplored.";
    return '<div class="nb-pop"><h2>Unexplored</h2><p>' + text + "</p></div>";
  }

  function unchartedHtml() {
    return '<div class="nb-pop"><h2>Uncharted waters/lands</h2><p>This part of the world has not been revealed.</p></div>';
  }

  function fogCovers(x, y) {
    const rings = state.fogRings || [];
    if (!window.NB_HISTORY || !window.NB_HISTORY.pointInRings) return false;
    for (let i = 0; i < rings.length; i++) {
      if (window.NB_HISTORY.pointInRings(x, y, rings[i])) return true;
    }
    return false;
  }

  function isUncharted(x, y) {
    if (!state.meta) return false;
    if (provinceAt(x, y)) return false;
    if (x < state.meta.hidden_west_of) return true;
    return fogCovers(x, y);
  }

  function revealHtml(id, prov) {
    const sighted = prov.state === "sighted";
    const deposits = (prov.deposits || [])
      .map(function (deposit) {
        return esc(deposit.name || deposit.code) + (deposit.effect ? " (" + esc(deposit.effect) + ")" : "");
      })
      .join(", ");
    const terrain = sighted
      ? ""
      : "<p>" + esc((prov.mix || []).map(function (pair) { return labelTerrain(pair[0]) + " " + formatPct(pair[1]) + "%"; }).join(", ") || labelTerrain(prov.terrain)) + "</p>";
    const native = !sighted && prov.native_power ? '<p class="meta">Native power: ' + esc(prov.native_power) + "</p>" : "";
    const goods = deposits ? '<p class="meta">' + deposits + "</p>" : "";
    return (
      '<div class="nb-pop"><h2>' +
      (sighted ? "Sighted coast" : "Charted province " + id) +
      "</h2><p class=\"tier\">" +
      (sighted ? "Coastline only" : "Charted") +
      "</p>" +
      terrain +
      native +
      goods +
      "</div>"
    );
  }

  function workScreen(work) {
    const box = work && work.bbox;
    if (!state.map || !box) return { weight: 3.5, marker: true, minor: 0, major: 0 };
    const a = state.map.latLngToContainerPoint([box[1], box[0]]);
    const b = state.map.latLngToContainerPoint([box[3], box[2]]);
    const width = Math.abs(b.x - a.x);
    const height = Math.abs(b.y - a.y);
    const minor = Math.min(width, height);
    const major = Math.max(width, height);
    const thin = minor < 8;
    return {
      weight: thin ? 3.5 : 1.75,
      marker: thin && major < 18,
      minor: minor,
      major: major,
    };
  }

  function changeStyle(feature) {
    const props = feature.properties || {};
    if (state.mode === "terrain") return { stroke: false, fill: true, fillColor: props.owner == null ? "#E6E6EA" : nationColor(props.owner), fillOpacity: 0, opacity: 0, interactive: false };
    const cover = 1 - flatAmount(state.map ? state.map.getZoom() : 0);
    if (props.role === "colony") {
      const color = nationColor(props.owner);
      return {
        color: color,
        weight: 2,
        opacity: cover,
        dashArray: "1 5",
        lineCap: "butt",
        fill: true,
        fillColor: lighten(color, props.stage === "outpost" ? 0.62 : 0.38),
        fillOpacity: 0.74 * cover,
        interactive: false,
      };
    }
    const visible = cover > 0.03;
    return {
      color: "#16140f",
      weight: 1,
      opacity: visible ? 0.9 : 0,
      fill: true,
      fillColor: props.owner == null ? "#E6E6EA" : nationColor(props.owner),
      fillOpacity: visible ? 0.9 * cover : 0,
      interactive: false,
    };
  }

  function workStyle(feature) {
    const props = feature.properties || {};
    if (state.mode === "terrain") return { stroke: false, fill: true, fillColor: nationColor(props.owner), fillOpacity: 0, opacity: 0, interactive: false };
    const screen = workScreen(props);
    const building = props.status === "building";
    return {
      color: "#16140f",
      weight: screen.weight,
      opacity: 1,
      dashArray: building ? "6 5" : null,
      lineCap: "round",
      lineJoin: "round",
      fill: true,
      fillColor: nationColor(props.owner),
      fillOpacity: building ? 0.4 : 0.94,
      interactive: false,
    };
  }

  function occPatternId(ownerHex, occupierHex) {
    return "nb-occ-" + String(ownerHex).slice(1).toLowerCase() + "-" + String(occupierHex).slice(1).toLowerCase();
  }

  function installOccPatterns(pairs, svg) {
    svg = svg || document.querySelector(".leaflet-history-pane svg");
    if (!svg) return;
    const ns = "http://www.w3.org/2000/svg";
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(ns, "defs");
      svg.insertBefore(defs, svg.firstChild);
    }
    (pairs || []).forEach(function (pair) {
      const id = occPatternId(pair.owner, pair.occupier);
      if (svg.querySelector("#" + id)) return;
      const pattern = document.createElementNS(ns, "pattern");
      pattern.setAttribute("id", id);
      pattern.setAttribute("patternUnits", "userSpaceOnUse");
      pattern.setAttribute("width", "8");
      pattern.setAttribute("height", "8");
      pattern.setAttribute("patternTransform", "rotate(45)");
      const wash = document.createElementNS(ns, "rect");
      wash.setAttribute("width", "8");
      wash.setAttribute("height", "8");
      wash.setAttribute("fill", pair.owner);
      const stripe = document.createElementNS(ns, "path");
      stripe.setAttribute("d", "M0 0 H8");
      stripe.setAttribute("stroke", pair.occupier);
      stripe.setAttribute("stroke-width", "3");
      pattern.appendChild(wash);
      pattern.appendChild(stripe);
      defs.appendChild(pattern);
    });
  }

  function occStyle(feature) {
    const props = feature.properties || {};
    if (state.mode === "terrain") return { stroke: false, fill: true, fillColor: "url(#" + occPatternId(nationColor(props.owner), nationColor(props.occupier)) + ")", fillOpacity: 0, opacity: 0, interactive: false };
    const owner = nationColor(props.owner);
    const occupier = nationColor(props.occupier);
    return {
      stroke: true,
      color: occupier,
      weight: 2,
      opacity: 0.95,
      fill: true,
      fillColor: "url(#" + occPatternId(owner, occupier) + ")",
      fillOpacity: 0.6,
      interactive: false,
    };
  }

  function installRevoltPattern(svg) {
    svg = svg || document.querySelector(".leaflet-history-pane svg");
    if (!svg) return;
    if (svg.querySelector("#nb-revolt-hatch")) return;
    const ns = "http://www.w3.org/2000/svg";
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(ns, "defs");
      svg.insertBefore(defs, svg.firstChild);
    }
    const pattern = document.createElementNS(ns, "pattern");
    pattern.setAttribute("id", "nb-revolt-hatch");
    pattern.setAttribute("patternUnits", "userSpaceOnUse");
    pattern.setAttribute("width", "7");
    pattern.setAttribute("height", "7");
    const d1 = document.createElementNS(ns, "path");
    d1.setAttribute("d", "M0 0 L7 7");
    d1.setAttribute("stroke", "#57130d");
    d1.setAttribute("stroke-width", "1.7");
    const d2 = document.createElementNS(ns, "path");
    d2.setAttribute("d", "M0 7 L7 0");
    d2.setAttribute("stroke", "#57130d");
    d2.setAttribute("stroke-width", "1.7");
    pattern.appendChild(d1);
    pattern.appendChild(d2);
    defs.appendChild(pattern);
  }

  function installEventPattern(svg) {
    svg = svg || document.querySelector(".leaflet-history-pane svg");
    if (!svg) return;
    if (svg.querySelector("#nb-event-hatch")) return;
    const ns = "http://www.w3.org/2000/svg";
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(ns, "defs");
      svg.insertBefore(defs, svg.firstChild);
    }
    const pattern = document.createElementNS(ns, "pattern");
    pattern.setAttribute("id", "nb-event-hatch");
    pattern.setAttribute("patternUnits", "userSpaceOnUse");
    pattern.setAttribute("width", "7");
    pattern.setAttribute("height", "7");
    const d1 = document.createElementNS(ns, "path");
    d1.setAttribute("d", "M0 7 L7 0");
    d1.setAttribute("stroke", "#c9930a");
    d1.setAttribute("stroke-width", "1.7");
    pattern.appendChild(d1);
    defs.appendChild(pattern);
  }

  function eventStyle(feature) {
    if (state.mode === "terrain") return { stroke: false, fill: true, fillColor: "url(#nb-event-hatch)", fillOpacity: 0, opacity: 0, interactive: false };
    return {
      stroke: true,
      color: "#8a6108",
      weight: 2,
      opacity: 0.95,
      fill: true,
      fillColor: "url(#nb-event-hatch)",
      fillOpacity: 0.5,
      interactive: false,
    };
  }

  function revoltStyle(feature) {
    if (state.mode === "terrain") return { stroke: false, fill: true, fillColor: "url(#nb-revolt-hatch)", fillOpacity: 0, opacity: 0, interactive: false };
    return {
      stroke: true,
      color: "#57130d",
      weight: 2,
      opacity: 0.95,
      fill: true,
      fillColor: "url(#nb-revolt-hatch)",
      fillOpacity: 0.5,
      interactive: false,
    };
  }

  function dropLayer(layer) {
    if (layer && state.map && state.map.hasLayer(layer)) state.map.removeLayer(layer);
  }

  function provinceFeature(id, props) {
    const rec = bakedRecord(id);
    const prov = state.provinces.get(Number(id));
    if (rec && rec.geometry && provinceIsPublic(id, prov)) {
      return { type: "Feature", properties: props, geometry: rec.geometry };
    }
    const layer = state.flatById && state.flatById.get(id);
    if (!layer || !layer.feature || !provinceIsPublic(id, prov)) return null;
    return { type: "Feature", properties: props, geometry: layer.feature.geometry };
  }

  function markerHidden(marker) {
    if (concealedSeaAt(marker.x, marker.y)) return true;
    const id = state.lut ? provinceAt(marker.x, marker.y) : 0;
    return !!(id && isConcealed(id));
  }

  function loadSectorControl(text) {
    const rows = new Map();
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line) return;
        const parts = line.split(",");
        const id = (parts[0] || "").trim();
        if (!id || id === "sector_id") return;
        const raw = parts.length > 1 ? parts[1].trim() : "";
        const cycle = Number(parts[2]);
        const controller = raw === "" ? null : Number(raw);
        if (!rows.has(id)) rows.set(id, []);
        rows.get(id).push({ controller: Number.isFinite(controller) ? controller : null, cycle: Number.isFinite(cycle) ? cycle : 0 });
      });
    return rows;
  }

  function activeController(id, owner) {
    const list = (state.sectorRows && state.sectorRows.get(id)) || [];
    const rank = viewRank();
    let chosen = null;
    list.forEach(function (row) {
      const rowRank = row.cycle <= 0 ? window.NB_HISTORY.rankOf(0, null) : window.NB_HISTORY.rankOf(row.cycle, "Winter");
      if (rowRank > rank) return;
      if (!chosen || row.cycle >= chosen.cycle) chosen = row;
    });
    if (!chosen) return owner == null ? null : owner;
    return chosen.controller;
  }

  function sectorSummary() {
    const sig = String(state.historyIndex || 0) + ":" + String(state.sectorStamp || 0);
    if (state.sectorSummary && state.sectorSummarySig === sig) return state.sectorSummary;
    const byId = new Map();
    const byProvince = new Map();
    (state.sectorFeatures || []).forEach(function (feature) {
      const pid = Number(feature.properties.province);
      const prov = state.provinces.get(pid);
      if (!sectorFrontVisible(pid, prov)) return;
      const owner = legalOwnerId(pid, prov);
      const controller = activeController(feature.properties.id, owner);
      byId.set(feature.properties.id, { owner: owner, controller: controller, occupied: controller !== owner });
      let group = byProvince.get(pid);
      if (!group) {
        group = { owner: owner, counts: new Map() };
        byProvince.set(pid, group);
      }
      const key = controller == null ? "none" : String(controller);
      group.counts.set(key, (group.counts.get(key) || 0) + 1);
    });
    state.sectorSummary = { byId: byId, byProvince: byProvince };
    state.sectorSummarySig = sig;
    return state.sectorSummary;
  }

  function pointInRing(x, y, ring) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const yi = ring[i][1];
      const yj = ring[j][1];
      if (yi > y === yj > y) continue;
      const xi = ring[i][0];
      const xj = ring[j][0];
      if (x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  function pointInGeo(geom, x, y) {
    if (!geom) return false;
    const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.type === "MultiPolygon" ? geom.coordinates : [];
    for (let p = 0; p < polys.length; p++) {
      const rings = polys[p];
      if (!rings || !rings.length || !pointInRing(x, y, rings[0])) continue;
      let hole = false;
      for (let h = 1; h < rings.length; h++) {
        if (pointInRing(x, y, rings[h])) {
          hole = true;
          break;
        }
      }
      if (!hole) return true;
    }
    return false;
  }

  function sectorAt(x, y) {
    if (!state.overlays.sectors || !state.map || state.map.getZoom() < 6) return null;
    const summary = sectorSummary();
    const features = state.sectorFeatures || [];
    for (let i = 0; i < features.length; i++) {
      const feature = features[i];
      const box = feature.properties && feature.properties.bbox;
      if (!box || x < box[0] || x > box[2] || y < box[1] || y > box[3]) continue;
      if (!pointInGeo(feature.geometry, x, y)) continue;
      const info = summary.byId.get(feature.properties.id);
      if (!info) continue;
      return {
        id: feature.properties.id,
        province: feature.properties.province,
        owner: info.owner,
        controller: info.controller,
        occupied: info.occupied,
        feature: feature,
      };
    }
    return null;
  }

  function allianceMembers() {
    const members = new Map();
    const colors = {};
    const api = window.NB_FILL;
    allianceIndex().forEach(function (rows, id) {
      const row = api && api.paintMembership ? api.paintMembership(rows) : rows[rows.length - 1];
      if (!row) return;
      if (!colors[row.bloc]) colors[row.bloc] = allianceColor(row.bloc);
      members.set(id, { bloc: row.bloc, role: row.role, color: colors[row.bloc] });
    });
    return members;
  }

  function politicalCover() {
    const map = state.map;
    if (!map) return 0;
    if (state.mode !== "political" && state.mode !== "auto") return 0;
    return 1 - flatAmount(map.getZoom());
  }

  function installPoliticalHoles(layer) {
    layer._nbCreateTile = layer.createTile.bind(layer);
    const native = state.meta.native_zoom;
    const size = state.meta.tile_size;
    const cache = new Map();
    layer._nbHoleCache = cache;
    function outside(box, minX, minY, maxX, maxY, pad) {
      if (!box || box[0] === Infinity) return false;
      return box[2] + pad < minX || box[0] - pad > maxX || box[3] + pad < minY || box[1] - pad > maxY;
    }
    layer.createTile = function (coords, done) {
      if (state.meta && state.meta.wrap_x) {
        const counts = tileCounts(state.meta, Math.min(coords.z, state.meta.native_zoom));
        const copy = L.point(tileX(coords.x, counts.x), coords.y);
        copy.z = coords.z;
        coords = copy;
      }
      const groups = state.annexGroups;
      const sig = state.annexGeomSig || "";
      if (!groups || !groups.length) return layer._nbCreateTile(coords, done);
      const scale = Math.pow(2, coords.z - native);
      const ox = coords.x * size;
      const oy = coords.y * size;
      // Low zoom tiles are pre-filtered, so the old colour smears past the
      // vector coast. Cover that fringe, but only where the pixel still
      // matches the baked colour and is not inside another province.
      const radius = Math.max(4, Math.ceil(6 * scale));
      // One extra tile pixel covers the antialiased edge of the stroke.
      const pad = (radius + 2) / scale;
      const tileMinX = ox / scale;
      const tileMinY = oy / scale;
      const tileMaxX = (ox + size) / scale;
      const tileMaxY = (oy + size) / scale;
      const key = sig + "|" + coords.z + "/" + coords.x + "/" + coords.y;
      const cached = cache.get(key);
      if (cached) {
        cache.delete(key);
        cache.set(key, cached);
        const copy = document.createElement("canvas");
        copy.width = size;
        copy.height = size;
        copy.getContext("2d").drawImage(cached, 0, 0);
        Promise.resolve().then(function () {
          done(null, copy);
        });
        return copy;
      }
      let touching = false;
      for (let g = 0; g < groups.length; g++) {
        if (!outside(groups[g].bbox, tileMinX, tileMinY, tileMaxX, tileMaxY, pad)) {
          touching = true;
          break;
        }
      }
      if (!touching) return layer._nbCreateTile(coords, done);
      const canvas = document.createElement("canvas");
      canvas.width = size;
      canvas.height = size;
      const img = new Image();
      function trace(ctx, polys) {
        ctx.beginPath();
        polys.forEach(function (rings) {
          rings.forEach(function (ring) {
            for (let i = 0; i < ring.length; i++) {
              const x = ring[i][0] * scale - ox;
              const y = ring[i][1] * scale - oy;
              if (i) ctx.lineTo(x, y);
              else ctx.moveTo(x, y);
            }
            ctx.closePath();
          });
        });
      }
      img.onload = function () {
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(img, 0, 0, size, size);
        const image = ctx.getImageData(0, 0, size, size);
        const data = image.data;
        const outlines = provinceOutlines();
        const mask = document.createElement("canvas");
        mask.width = size;
        mask.height = size;
        const m = mask.getContext("2d", { willReadFrequently: true });
        for (let g = 0; g < groups.length; g++) {
          const group = groups[g];
          if (outside(group.bbox, tileMinX, tileMinY, tileMaxX, tileMaxY, pad)) continue;
          m.setTransform(1, 0, 0, 1, 0, 0);
          m.globalAlpha = 1;
          m.globalCompositeOperation = "source-over";
          m.clearRect(0, 0, size, size);
          trace(m, group.polys);
          m.fillStyle = "#ffffff";
          m.fill("evenodd");
          const interior = m.getImageData(0, 0, size, size).data;
          m.lineWidth = radius * 2;
          m.strokeStyle = "#ffffff";
          m.lineJoin = "round";
          m.stroke();
          m.globalCompositeOperation = "destination-out";
          m.beginPath();
          const near = group.bbox;
          for (let n = 0; n < outlines.length; n++) {
            const prov = outlines[n];
            if (group.ids[prov.id]) continue;
            const box = prov.bbox;
            if (box[2] < tileMinX || box[0] > tileMaxX || box[3] < tileMinY || box[1] > tileMaxY) continue;
            if (near && near[0] !== Infinity && (box[2] < near[0] - pad || box[0] > near[2] + pad || box[3] < near[1] - pad || box[1] > near[3] + pad)) continue;
            const polys = prov.polys;
            for (let p = 0; p < polys.length; p++) {
              const rings = polys[p];
              for (let r = 0; r < rings.length; r++) {
                const ring = rings[r];
                for (let i = 0; i < ring.length; i++) {
                  const x = ring[i][0] * scale - ox;
                  const y = ring[i][1] * scale - oy;
                  if (i) m.lineTo(x, y);
                  else m.moveTo(x, y);
                }
                m.closePath();
              }
            }
          }
          m.fill("evenodd");
          const halo = m.getImageData(0, 0, size, size).data;
          const fill = hexToRgb(group.fill);
          const baked = hexToRgb(group.baked);
          for (let p = 0, i = 0; p < size * size; p++, i += 4) {
            if (halo[i + 3] < 128) continue;
            const inside = interior[i + 3] > 128;
            if (!window.NB_FILL.recolorTilePixel(
              [data[i], data[i + 1], data[i + 2]],
              baked,
              inside,
              !inside
            )) continue;
            data[i] = fill[0];
            data[i + 1] = fill[1];
            data[i + 2] = fill[2];
            data[i + 3] = 255;
          }
        }
        ctx.putImageData(image, 0, 0);
        const stored = document.createElement("canvas");
        stored.width = size;
        stored.height = size;
        stored.getContext("2d").drawImage(canvas, 0, 0);
        cache.set(key, stored);
        if (cache.size > 80) cache.delete(cache.keys().next().value);
        done(null, canvas);
      };
      img.onerror = function () {
        done(null, canvas);
      };
      img.src = layer.getTileUrl(coords);
      return canvas;
    };
  }

  function provinceOutlines() {
    if (state.provinceOutlines) return state.provinceOutlines;
    const list = [];
    if (state.bakedProvinces && state.bakedProvinces.size) {
      state.bakedProvinces.forEach(function (rec, id) {
        const geom = rec.geometry;
        if (!geom) return;
        const polys = geom.type === "MultiPolygon" ? geom.coordinates : geom.type === "Polygon" ? [geom.coordinates] : [];
        if (!polys.length) return;
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        polys.forEach(function (rings) {
          (rings[0] || []).forEach(function (pt) {
            if (pt[0] < minX) minX = pt[0];
            if (pt[1] < minY) minY = pt[1];
            if (pt[0] > maxX) maxX = pt[0];
            if (pt[1] > maxY) maxY = pt[1];
          });
        });
        list.push({ id: Number(id), bbox: [minX, minY, maxX, maxY], polys: polys });
      });
    } else if (state.flatById) {
      state.flatById.forEach(function (layer, id) {
        const feature = layer.feature;
        const props = feature && feature.properties;
        if (!props || props.kind !== "province" || !feature.geometry) return;
        const geom = feature.geometry;
        const polys = geom.type === "MultiPolygon" ? geom.coordinates : geom.type === "Polygon" ? [geom.coordinates] : [];
        if (!polys.length) return;
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        polys.forEach(function (rings) {
          (rings[0] || []).forEach(function (pt) {
            if (pt[0] < minX) minX = pt[0];
            if (pt[1] < minY) minY = pt[1];
            if (pt[0] > maxX) maxX = pt[0];
            if (pt[1] > maxY) maxY = pt[1];
          });
        });
        list.push({ id: Number(id), bbox: [minX, minY, maxX, maxY], polys: polys });
      });
    }
    state.provinceOutlines = list;
    return list;
  }

  function rememberAnnexGeoms(plates) {
    const groups = {};
    const order = [];
    plates.forEach(function (feature) {
      const geometry = feature.geometry;
      const props = feature.properties || {};
      if (!geometry || !props.fill || !props.baked) return;
      const polys = geometry.type === "MultiPolygon" ? geometry.coordinates : geometry.type === "Polygon" ? [geometry.coordinates] : [];
      if (!polys.length) return;
      const key = props.fill.toLowerCase() + "|" + props.baked.toLowerCase();
      if (!groups[key]) {
        groups[key] = { fill: props.fill, baked: props.baked, polys: [], ids: {}, bbox: [Infinity, Infinity, -Infinity, -Infinity] };
        order.push(key);
      }
      const box = groups[key].bbox;
      polys.forEach(function (rings) {
        groups[key].polys.push(rings);
        rings.forEach(function (ring) {
          for (let i = 0; i < ring.length; i++) {
            const x = ring[i][0];
            const y = ring[i][1];
            if (x < box[0]) box[0] = x;
            if (y < box[1]) box[1] = y;
            if (x > box[2]) box[2] = x;
            if (y > box[3]) box[3] = y;
          }
        });
      });
      groups[key].ids[props.id] = true;
    });
    const sig = plates.map(function (feature) {
      return feature.properties.id + ":" + feature.properties.fill + ":" + feature.properties.baked;
    }).join(",");
    if (sig !== state.annexGeomSig) {
      const political = state.layers && state.layers.political;
      if (political && political._nbHoleCache) political._nbHoleCache.clear();
    }
    state.annexGroups = order.map(function (key) {
      return groups[key];
    });
    state.annexGeomSig = sig;
  }

  function syncAnnexTint() {
    const map = state.map;
    if (!map) return;
    // The political photo itself is recolored, including the low-zoom fringe.
    // A second tint on top would darken annexed land relative to older land.
    setOn(state.annexTintLayer, false);
    const sig = state.annexGeomSig || "";
    const layer = state.layers.political;
    if (sig !== state.holeSig && layer && map.hasLayer(layer)) {
      state.holeSig = sig;
      layer.redraw();
    } else if (sig !== state.holeSig) {
      state.holeSig = sig;
    }
  }

  function ownerRecolorStyle(feature) {
    const props = (feature && feature.properties) || {};
    const spec = paintSpec(props.id);
    const opacity = !spec ? 0 : props.role === "plate" ? spec.plateOpacity : spec.washOpacity;
    return {
      stroke: false,
      fill: true,
      fillColor: props.fill,
      fillOpacity: opacity,
      interactive: false,
    };
  }

  function syncOwnerRecolor() {
    const pane = state.map && state.map.getPane("vassal");
    if (!pane) return;
    // Opaque plates have to sit above the political photo at full strength.
    // Fading this pane with the political tint lets the previous nation's
    // paint show through. Terrain and depth hide the pane; the plate style
    // is also zero there.
    const show = state.mode === "political" || state.mode === "auto";
    pane.style.opacity = show ? "1" : "0";
    // Zoom changes every plate and wash by the same amount, so restyle only
    // when that amount changes. flyTo still reports each frame, but identical
    // frames no longer redraw the ownership canvas.
    const zoom = state.map.getZoom();
    const flat = flatAmount(zoom);
    const photo = 1 - flat;
    const plate = state.mode === "political" && flat < 0.98 ? 1 : 0;
    let wash = show ? politicalOpacity(zoom) * photo : 0;
    if (wash < 0) wash = 0;
    const key = state.mode + ":" + plate + ":" + wash;
    if (state.vassalLayer && key !== state.ownerOpacityKey) {
      state.ownerOpacityKey = key;
      state.vassalLayer.setStyle(ownerRecolorStyle);
    } else if (!state.vassalLayer) {
      state.ownerOpacityKey = key;
    }
    syncAnnexTint();
  }

  function syncUnionJuniors() {
    const map = state.map;
    const pane = map && map.getPane("junior");
    if (!pane) return;
    const flat = map ? flatAmount(map.getZoom()) : 0;
    let opacity = 0;
    if (state.mode === "political" || state.mode === "auto") opacity = Math.max(politicalOpacity(map ? map.getZoom() : 0) * (1 - flat), flat);
    else if (state.mode === "depth") opacity = flat;
    pane.style.opacity = opacity > 0.01 ? String(opacity) : "0";
  }

  function renderOwnerRecolor() {
    const map = state.map;
    if (!map) return;
    dropLayer(state.vassalLayer);
    dropLayer(state.annexTintLayer);
    state.vassalLayer = null;
    state.annexTintLayer = null;
    state.ownerOpacityKey = null;
    const hasBake = state.bakedProvinces && state.bakedProvinces.size;
    if (!window.NB_FILL || (!hasBake && !state.flatById)) {
      rememberAnnexGeoms([]);
      syncAnnexTint();
      return;
    }
    const plates = [];
    const washes = [];
    state.provinces.forEach(function (prov, id) {
      if (!provinceIsPublic(id, prov) || isConcealed(id) || colonyOf(id)) return;
      const spec = paintSpec(id, prov);
      if (!spec) return;
      if (spec.plate) {
        const plate = provinceFeature(id, { role: "plate", id: id, fill: spec.ownColor, baked: bakedProvinceColor(id) });
        if (plate) plates.push(plate);
      }
      if (spec.wash) {
        const wash = provinceFeature(id, { role: "wash", id: id, fill: spec.paintColor });
        if (wash) washes.push(wash);
      }
    });
    pushConfederationPlates(plates);
    rememberAnnexGeoms(plates);
    const features = plates.concat(washes);
    if (!features.length) {
      syncAnnexTint();
      return;
    }
    state.vassalLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "vassal",
        renderer: state.vassalRenderer,
        interactive: false,
        smoothFactor: 0,
        style: ownerRecolorStyle,
      }
    );
    state.vassalLayer.addTo(map);
    syncOwnerRecolor();
  }

  function captureNationRings(collection) {
    state.nationRings = [];
    const features = (collection && collection.features) || [];
    for (let i = 0; i < features.length; i++) {
      const feature = features[i];
      const props = feature.properties || {};
      if (props.kind !== "nation" || !feature.geometry) continue;
      state.nationRings = feature.geometry.coordinates || [];
    }
  }

  function bakedNationId(id) {
    const rec = bakedRecord(id);
    if (rec) return rec.nation_id || 0;
    const layer = state.flatById && state.flatById.get(id);
    const props = layer && layer.feature && layer.feature.properties;
    const nation = props && props.nation_id;
    return nation == null || nation === "" ? 0 : Number(nation);
  }

  // Sample one step either side of a baked nation line. Returns the two
  // province ids, or null when the segment is too short to have a side.
  function borderSides(ax, ay, bx, by) {
    const dx = bx - ax;
    const dy = by - ay;
    const len = Math.hypot(dx, dy);
    if (len < 0.5) return null;
    const nx = -dy / len;
    const ny = dx / len;
    const mx = (ax + bx) / 2;
    const my = (ay + by) / 2;
    const gap = 4;
    return [provinceAt(mx + nx * gap, my + ny * gap), provinceAt(mx - nx * gap, my - ny * gap)];
  }

  // A baked nation line whose two sides now belong to one owner. Coasts and
  // borders with a different nation stay. The width is in map pixels so the
  // stroke keeps covering the painted line as the zoom changes.
  function seamOwner(line) {
    let owner = null;
    let hits = 0;
    for (let s = 0; s < 3; s++) {
      const index = Math.min(line.length - 2, Math.max(0, Math.floor((line.length - 1) * (s + 1) / 4)));
      const p = line[index];
      const q = line[index + 1];
      const sides = borderSides(p[0], p[1], q[0], q[1]);
      if (!sides) continue;
      const left = sides[0];
      const right = sides[1];
      if (!left || !right || left === right) continue;
      if (isConcealed(left) || isConcealed(right)) return null;
      if (bakedNationId(left) === bakedNationId(right)) return null;
      const leftOwner = legalOwnerId(left);
      const rightOwner = legalOwnerId(right);
      if (leftOwner == null || leftOwner !== rightOwner) return null;
      if (owner == null) owner = leftOwner;
      else if (owner !== leftOwner) return null;
      hits++;
    }
    return hits ? owner : null;
  }

  function seamWeight() {
    const map = state.map;
    const native = state.meta && state.meta.native_zoom;
    if (!map || native == null) return 4;
    const z = Math.round(map.getZoom() * 2) / 2;
    return 5 * Math.pow(2, z - native);
  }

  function syncOwnerSeams() {
    const map = state.map;
    const pane = map && map.getPane("seam");
    if (!pane) return;
    let opacity = 0;
    if (state.mode === "political" || state.mode === "auto") opacity = 1;
    else if (state.mode === "depth") opacity = flatAmount(map.getZoom());
    pane.style.opacity = opacity > 0.01 ? String(opacity) : "0";
    if (!state.seamLayer) return;
    const weight = seamWeight();
    if (weight === state.seamWeightApplied) return;
    state.seamWeightApplied = weight;
    state.seamLayer.setStyle({ weight: weight });
  }

  function renderOwnerSeams() {
    const map = state.map;
    if (!map) return;
    dropLayer(state.seamLayer);
    state.seamLayer = null;
    const rings = state.nationRings || [];
    if (!rings.length || !state.lut || !state.flatById) return;
    const byColor = {};
    for (let i = 0; i < rings.length; i++) {
      const line = rings[i];
      if (!line || line.length < 2) continue;
      const owner = seamOwner(line);
      if (owner == null) continue;
      const color = nationColor(owner);
      if (!byColor[color]) byColor[color] = [];
      byColor[color].push(line);
    }
    const features = [];
    Object.keys(byColor).forEach(function (color) {
      features.push({
        type: "Feature",
        properties: { fill: color },
        geometry: { type: "MultiLineString", coordinates: byColor[color] },
      });
    });
    if (!features.length) return;
    state.seamLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "seam",
        renderer: state.seamRenderer,
        interactive: false,
        smoothFactor: 0,
        style: function (feature) {
          return {
            stroke: true,
            color: feature.properties.fill,
            weight: seamWeight(),
            opacity: 1,
            lineCap: "round",
            lineJoin: "round",
            fill: false,
            interactive: false,
          };
        },
      }
    );
    state.seamLayer.addTo(map);
    syncOwnerSeams();
  }

  function juniorPatternId(color) {
    return "nb-union-" + String(color || "").replace("#", "").toLowerCase();
  }

  function installJuniorPattern(color) {
    const svg = document.querySelector(".leaflet-junior-pane svg");
    if (!svg) return;
    const id = juniorPatternId(color);
    if (svg.querySelector("#" + id)) return;
    const ns = "http://www.w3.org/2000/svg";
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(ns, "defs");
      svg.insertBefore(defs, svg.firstChild);
    }
    const rgb = hexToRgb(color);
    const ink = rgb
      .map(function (channel) {
        return Math.round(channel * 0.45);
      })
      .join(",");
    const pattern = document.createElementNS(ns, "pattern");
    pattern.setAttribute("id", id);
    pattern.setAttribute("patternUnits", "userSpaceOnUse");
    pattern.setAttribute("width", "8");
    pattern.setAttribute("height", "8");
    pattern.setAttribute("patternTransform", "rotate(45)");
    const stripe = document.createElementNS(ns, "path");
    stripe.setAttribute("d", "M0 0 H8");
    stripe.setAttribute("stroke", "rgb(" + ink + ")");
    stripe.setAttribute("stroke-width", "3");
    pattern.appendChild(stripe);
    defs.appendChild(pattern);
  }

  function unionJuniorStyle(feature) {
    const color = feature.properties.fill;
    return {
      stroke: false,
      fill: true,
      fillColor: "url(#" + juniorPatternId(color) + ")",
      fillOpacity: 1,
      interactive: false,
    };
  }

  function pushConfederationPlates(plates) {
    if (!window.NB_FILL || !window.NB_FILL.confederationHoldings) return;
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const partner = state.nationsById.get(236);
    window.NB_FILL.confederationHoldings(cycle).forEach(function (row) {
      if (plates.some(function (feature) { return feature.properties && feature.properties.id === row.province; })) return;
      const paint = window.NB_FILL.confederationFill({
        cycle: cycle,
        provinceId: row.province,
        partnerColor: partner ? partner.color : null,
      });
      if (!paint) return;
      const baked = bakedProvinceColor(row.province) || "#8d8678";
      const plate = provinceFeature(row.province, { role: "plate", id: row.province, fill: paint.colors[0], baked: baked });
      if (plate) plates.push(plate);
    });
  }

  function confedPatternId(a, b) {
    return "nb-confed-" + String(a).replace("#", "").toLowerCase() + "-" + String(b).replace("#", "").toLowerCase();
  }

  function installConfedPatterns(pairs) {
    const svg = document.querySelector(".leaflet-history-pane svg");
    if (!svg) return;
    const ns = "http://www.w3.org/2000/svg";
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(ns, "defs");
      svg.insertBefore(defs, svg.firstChild);
    }
    pairs.forEach(function (pair) {
      const id = confedPatternId(pair[0], pair[1]);
      if (svg.querySelector("#" + id)) return;
      const pattern = document.createElementNS(ns, "pattern");
      pattern.setAttribute("id", id);
      pattern.setAttribute("patternUnits", "userSpaceOnUse");
      pattern.setAttribute("width", "8");
      pattern.setAttribute("height", "8");
      pattern.setAttribute("patternTransform", "rotate(45)");
      const wash = document.createElementNS(ns, "rect");
      wash.setAttribute("width", "8");
      wash.setAttribute("height", "8");
      wash.setAttribute("fill", pair[0]);
      const stripe = document.createElementNS(ns, "path");
      stripe.setAttribute("d", "M0 4 H8");
      stripe.setAttribute("stroke", pair[1]);
      stripe.setAttribute("stroke-width", "4");
      pattern.appendChild(wash);
      pattern.appendChild(stripe);
      defs.appendChild(pattern);
    });
  }

  function confederationOpacity() {
    if (!state.map) return 0;
    if (state.mode === "political") return 1;
    if (state.mode === "auto") return politicalOpacity(state.map.getZoom());
    return 0;
  }

  function confedStyle(feature) {
    const colors = feature.properties.colors || [];
    return {
      stroke: false,
      fill: true,
      fillColor: "url(#" + confedPatternId(colors[0], colors[1]) + ")",
      fillOpacity: confederationOpacity(),
      interactive: false,
    };
  }

  function syncConfederation() {
    if (!state.confedLayer) return;
    state.confedLayer.setStyle(confedStyle);
  }

  function renderConfederation() {
    const map = state.map;
    if (!map) return;
    dropLayer(state.confedLayer);
    state.confedLayer = null;
    if (!window.NB_FILL || !window.NB_FILL.confederationHoldings || !state.flatById) return;
    const cycle = state.historyView ? state.historyView.cycle : 0;
    const partner = state.nationsById.get(236);
    const features = [];
    const pairs = [];
    window.NB_FILL.confederationHoldings(cycle).forEach(function (row) {
      const paint = window.NB_FILL.confederationFill({
        cycle: cycle,
        provinceId: row.province,
        partnerColor: partner ? partner.color : null,
      });
      if (!paint) return;
      const feature = provinceFeature(row.province, { id: row.province, colors: paint.colors });
      if (!feature) return;
      features.push(feature);
      pairs.push(paint.colors);
    });
    const alliances = currentAlliances() || [];
    const byBloc = {};
    alliances.forEach(function (row) {
      if (!row || !row.bloc) return;
      if (!byBloc[row.bloc]) byBloc[row.bloc] = [];
      byBloc[row.bloc].push(row);
    });
    Object.keys(byBloc).forEach(function (bloc) {
      const members = byBloc[bloc];
      const api = window.NB_FILL;
      if (!api || !api.equalsConfederation || !api.equalsConfederation(members)) return;
      const colors = members.map(function (row) {
        const nation = nationByName(row.nation);
        return nation ? safeColor(nation.color) : null;
      }).filter(Boolean);
      if (colors.length < 2) return;
      members.forEach(function (row) {
        const nation = nationByName(row.nation);
        if (!nation) return;
        if (api.subjectMembership(membershipsOf(nation))) return;
        appliedProvinceIds(nation.id).forEach(function (id) {
          if (features.some(function (feature) { return feature.properties.id === id; })) return;
          const feature = provinceFeature(id, { id: id, colors: [colors[0], colors[1]] });
          if (feature) features.push(feature);
        });
      });
      pairs.push([colors[0], colors[1]]);
    });
    if (!features.length) return;
    state.confedLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "history",
        renderer: state.historyRenderer,
        interactive: false,
        smoothFactor: 0,
        style: confedStyle,
      }
    );
    state.confedLayer.addTo(map);
    installConfedPatterns(pairs);
    state.confedLayer.setStyle(confedStyle);
  }

  function renderUnionJuniors() {
    const map = state.map;
    if (!map) return;
    dropLayer(state.juniorLayer);
    state.juniorLayer = null;
    if (!state.bakedProvinces || !state.bakedProvinces.size) return;
    const features = [];
    const colors = [];
    state.provinces.forEach(function (prov, id) {
      if (!provinceIsPublic(id, prov) || isConcealed(id) || colonyOf(id)) return;
      const owner = legalOwnerId(id, prov);
      const nation = owner && state.nationsById.get(owner);
      if (!unionLeader(nation)) return;
      const fill = nationColor(owner);
      const feature = provinceFeature(id, { fill: fill });
      if (!feature) return;
      features.push(feature);
      if (colors.indexOf(fill) < 0) colors.push(fill);
    });
    if (!features.length) return;
    state.juniorLayer = L.geoJSON(
      { type: "FeatureCollection", features: wrappedFeatures(features) },
      {
        pane: "junior",
        renderer: state.juniorRenderer,
        interactive: false,
        smoothFactor: 0,
        style: unionJuniorStyle,
      }
    );
    state.juniorLayer.addTo(map);
    colors.forEach(installJuniorPattern);
    state.juniorLayer.setStyle(unionJuniorStyle);
    syncUnionJuniors();
  }

  function renderAlliances() {
    const map = state.map;
    if (!map) return;
    syncAllianceLegend();
    if (!state.overlays.alliances) {
      dropLayer(state.allianceLayer);
      state.allianceLayer = null;
      state.alliancePad = null;
      return;
    }
    const view = map.getBounds();
    const sig =
      String(state.historyIndex || 0) +
      ":" +
      (state.flatById ? "f" : "n") +
      ":" +
      (state.overlays.borders ? "b" : "o") +
      ":" +
      String((currentAlliances() || []).length);
    const pad = state.alliancePad;
    if (pad && pad.sig === sig && pad.bounds.contains(view) && (state.allianceLayer || pad.empty)) return;
    dropLayer(state.allianceLayer);
    const grown = view.pad(0.45);
    const members = allianceMembers();
    const features = [];
    if (members.size && state.flatById) {
      state.provinces.forEach(function (prov, id) {
        if (!provinceIsPublic(id, prov) || isConcealed(id)) return;
        if (prov.bbox && sectorOutside(prov.bbox, grown)) return;
        const owner = legalOwnerId(id, prov);
        const member = owner == null ? null : members.get(owner);
        if (!member) return;
        const feature = provinceFeature(id, { fill: member.color });
        if (feature) features.push(feature);
      });
    }
    const bounds = grown;
    if (!features.length) {
      state.allianceLayer = null;
      state.alliancePad = { sig: sig, bounds: bounds, empty: true };
      return;
    }
    const borders = state.overlays.borders;
    state.allianceLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "alliance",
        renderer: state.allianceRenderer,
        interactive: false,
        smoothFactor: 0,
        style: function (feature) {
          return {
            stroke: !!borders,
            color: "#16140f",
            weight: borders ? 1 : 0,
            opacity: 0.95,
            lineJoin: "round",
            fill: true,
            fillColor: feature.properties.fill,
            fillOpacity: 1,
            interactive: false,
          };
        },
      }
    );
    state.allianceLayer.addTo(map);
    state.alliancePad = { sig: sig, bounds: bounds, empty: false };
  }

  function loadReligions(text) {
    const nations = new Map();
    const provinces = new Map();
    String(text || "")
      .split(/\r?\n/)
      .forEach(function (line, index) {
        if (!index || !line.trim()) return;
        const parts = line.split(",");
        if (parts.length < 3) return;
        const target = parts[0].trim().toLowerCase();
        const id = Number(parts[1].trim());
        const name = parts[2].trim();
        const color = parts.length > 3 ? parts[3].trim() : "";
        if ((target !== "nation" && target !== "province") || !isFinite(id) || !name) return;
        const row = { name: name, color: color };
        if (target === "province") provinces.set(id, row);
        else nations.set(id, row);
      });
    return { nations: nations, provinces: provinces };
  }

  function religionColor(row) {
    const color = row && row.color;
    if (color && /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(color)) return color;
    return allianceColor(row && row.name);
  }

  function religionOfProvince(id, prov) {
    const table = state.religions;
    if (!table) return null;
    if (table.provinces && table.provinces.has(id)) return table.provinces.get(id);
    const owner = legalOwnerId(id, prov);
    if (owner != null && table.nations && table.nations.has(owner)) return table.nations.get(owner);
    return null;
  }

  function renderReligions() {
    const map = state.map;
    if (!map) return;
    if (!state.overlays.religion) {
      dropLayer(state.religionLayer);
      state.religionLayer = null;
      state.religionPad = null;
      return;
    }
    const view = map.getBounds();
    const sig =
      String(state.historyIndex || 0) +
      ":" +
      (state.flatById ? "f" : "n") +
      ":" +
      (state.overlays.borders ? "b" : "o");
    const pad = state.religionPad;
    if (pad && pad.sig === sig && pad.bounds.contains(view) && (state.religionLayer || pad.empty)) return;
    dropLayer(state.religionLayer);
    const grown = view.pad(0.45);
    const features = [];
    if (state.religions && state.flatById) {
      state.provinces.forEach(function (prov, id) {
        if (!provinceIsPublic(id, prov) || isConcealed(id)) return;
        if (prov.bbox && sectorOutside(prov.bbox, grown)) return;
        const row = religionOfProvince(id, prov);
        if (!row) return;
        const feature = provinceFeature(id, { fill: religionColor(row), religion: row.name });
        if (feature) features.push(feature);
      });
    }
    if (!features.length) {
      state.religionLayer = null;
      state.religionPad = { sig: sig, bounds: grown, empty: true };
      return;
    }
    const borders = state.overlays.borders;
    state.religionLayer = L.geoJSON(
      { type: "FeatureCollection", features: features },
      {
        pane: "religion",
        renderer: state.religionRenderer,
        interactive: false,
        smoothFactor: 0,
        style: function (feature) {
          return {
            stroke: !!borders,
            color: "#16140f",
            weight: borders ? 1 : 0,
            opacity: 0.95,
            lineJoin: "round",
            fill: true,
            fillColor: feature.properties.fill,
            fillOpacity: 0.72,
            interactive: false,
          };
        },
      }
    );
    state.religionLayer.addTo(map);
    state.religionPad = { sig: sig, bounds: grown, empty: false };
  }

  function sectorOutside(box, bounds) {
    return box[2] < bounds.getWest() || box[0] > bounds.getEast() || box[3] < bounds.getSouth() || box[1] > bounds.getNorth();
  }

  function sectorStyle(feature) {
    const props = feature.properties || {};
    if (props.role === "halo") {
      return {
        color: "#f6f0e2",
        weight: 3.2,
        opacity: 0.75,
        fill: false,
        interactive: false,
      };
    }
    if (props.role === "edge") {
      return {
        color: "#1a120c",
        weight: 1.35,
        opacity: 0.95,
        fill: false,
        interactive: false,
      };
    }
    if (props.occupied) {
      const style = occStyle(feature);
      style.interactive = props.scope !== "province";
      return style;
    }
    const flat = flatAmount(state.map ? state.map.getZoom() : 6);
    return {
      stroke: false,
      fill: true,
      fillColor: props.controller == null ? "#E6E6EA" : nationColor(props.controller),
      fillOpacity: state.mode === "terrain" ? 0 : flat > 0.85 ? 0 : 0.58,
      interactive: true,
    };
  }

  function sectorFrontVisible(pid, prov) {
    if (!provinceIsPublic(pid, prov) || isConcealed(pid)) return false;
    const fog = prov && prov.state;
    if (fog && fog !== "explored") return false;
    return true;
  }

  function sectorPlaceName(id) {
    const data = state.slotsData;
    const pid = String(id || "").split("-")[0];
    const row = data && data.provinces && data.provinces[pid];
    const sectors = row && row.sectors;
    if (!sectors) return "";
    for (let i = 0; i < sectors.length; i++) {
      const sector = sectors[i];
      if (sector && sector.sector === id && sector.name) return String(sector.name);
    }
    return "";
  }

  function sectorHtml(props) {
    const place = sectorPlaceName(props.id);
    const ownerNation = props.owner != null && state.nationsById.get(props.owner);
    const ctrlNation = props.controller != null && state.nationsById.get(props.controller);
    const ownerText = ownerNation ? nationLabel(ownerNation) : "Unclaimed";
    const holder = props.controller == null ? "Unclaimed" : ctrlNation ? nationLabel(ctrlNation) : "nation " + props.controller;
    return (
      '<div class="nb-pop"><h2>' +
      esc(place || props.id) +
      '</h2><p class="tier">Sector ' +
      esc(props.id) +
      '</p><p class="meta">Held by ' +
      esc(holder) +
      "</p>" +
      (props.occupied ? '<p class="meta">Owned by ' + esc(ownerText) + '</p><p class="claim">Occupied</p>' : "") +
      slotsMount(props.province || props.id) +
      "</div>"
    );
  }

  function sectorLatLng() {
    if (!wraps()) return null;
    return function (coord) {
      return L.latLng(coord[1], presentX(coord[0]));
    };
  }

  function clearSectorHighlight() {
    dropLayer(state.sectorHighlightLayer);
    state.sectorHighlightLayer = null;
  }

  function showSectorHighlight(feature, color) {
    const map = state.map;
    if (!map || !feature || !feature.geometry) return;
    clearSectorHighlight();
    const options = {
      pane: "sectorhit",
      interactive: false,
      smoothFactor: 0,
      style: {
        stroke: true,
        color: color || "#f6f0e2",
        weight: 3,
        opacity: 1,
        fill: true,
        fillColor: color || "#E6E6EA",
        fillOpacity: 0.45,
      },
    };
    const latLng = sectorLatLng();
    if (latLng) options.coordsToLatLng = latLng;
    state.sectorHighlightLayer = L.geoJSON(feature, options);
    state.sectorHighlightLayer.addTo(map);
  }

  function refreshSectorHighlight() {
    const hit = state.sectorHit;
    if (!hit || !hit.feature || !state.map) return;
    if (!state.overlays.sectors || state.map.getZoom() < 6) {
      state.sectorHit = null;
      clearSectorHighlight();
      return;
    }
    const known = hit.controller != null && state.nationsById.has(hit.controller);
    showSectorHighlight(hit.feature, known ? nationColor(hit.controller) : "#E6E6EA");
  }

  function selectSector(hit, latlng) {
    const props = {
      id: hit.id,
      province: hit.province,
      owner: hit.owner,
      controller: hit.controller,
      occupied: hit.occupied,
    };
    clearHighlight();
    state.sectorHit = {
      id: props.id,
      province: props.province,
      owner: props.owner,
      controller: props.controller,
      occupied: props.occupied,
      feature: hit.feature,
    };
    const known = props.controller != null && state.nationsById.has(props.controller);
    showSectorHighlight(hit.feature, known ? nationColor(props.controller) : "#E6E6EA");
    setNationHash(null);
    const holder = known ? state.nationsById.get(props.controller) : null;
    if (holder) showFlagCard(holder, props.province);
    else hideFlagCard();
    openPopup(latlng, sectorHtml(props));
  }

  function onSectorClick(feature, layer) {
    if (!feature || !feature.properties || feature.properties.scope === "province" || feature.properties.role === "edge" || feature.properties.role === "halo") return;
    layer.on("click", function (event) {
      L.DomEvent.stopPropagation(event);
      const icon = event.containerPoint && placeHitAt(event.containerPoint);
      if (icon && icon.onClick) {
        icon.onClick(event);
        return;
      }
      const props = feature.properties || {};
      selectSector(
        {
          id: props.id,
          province: props.province,
          owner: props.owner,
          controller: props.controller,
          occupied: props.occupied,
          feature: feature,
        },
        event.latlng
      );
    });
  }

  function renderSectors() {
    const map = state.map;
    if (!map) return;
    if (!state.overlays.sectors || !state.sectorFeatures) {
      dropLayer(state.sectorFillLayer);
      dropLayer(state.sectorLineLayer);
      dropLayer(state.sectorOccLayer);
      state.sectorFillLayer = null;
      state.sectorLineLayer = null;
      state.sectorOccLayer = null;
      state.sectorPad = null;
      state.sectorHit = null;
      clearSectorHighlight();
      return;
    }
    const zoom = map.getZoom();
    const parts = zoom >= 6;
    if (!parts) {
      state.sectorHit = null;
      clearSectorHighlight();
    }
    const view = map.getBounds();
    const flatBand = flatAmount(zoom) > 0.85 ? "s" : "t";
    const sig =
      (parts ? "p" : "w") +
      ":" +
      flatBand +
      ":" +
      (state.flatById ? "f" : "n") +
      ":" +
      String(state.historyIndex || 0) +
      ":" +
      String(state.sectorStamp || 0);
    const pad = state.sectorPad;
    if (pad && pad.sig === sig && padHolds(pad, view) && (state.sectorFillLayer || state.sectorLineLayer || state.sectorOccLayer || pad.empty)) return;
    const summary = sectorSummary();
    const grown = view.pad(0.22);
    const fills = [];
    const lines = [];
    const halos = [];
    const edges = [];
    const pairs = [];
    if (parts) {
      state.sectorFeatures.forEach(function (feature) {
        const box = feature.properties.bbox;
        if (!box || outsideView(box[0], box[1], box[2], box[3], grown)) return;
        const info = summary.byId.get(feature.properties.id);
        if (!info) return;
        fills.push({
          type: "Feature",
          properties: {
            id: feature.properties.id,
            province: feature.properties.province,
            owner: info.owner,
            occupier: info.controller,
            controller: info.controller,
            occupied: info.occupied,
          },
          geometry: feature.geometry,
        });
        halos.push({
          type: "Feature",
          properties: { role: "halo", id: feature.properties.id },
          geometry: feature.geometry,
        });
        edges.push({
          type: "Feature",
          properties: { role: "edge", id: feature.properties.id },
          geometry: feature.geometry,
        });
        if (info.occupied) pairs.push({ owner: nationColor(info.owner), occupier: nationColor(info.controller) });
      });
    } else {
      summary.byProvince.forEach(function (group, pid) {
        const keys = Array.from(group.counts.keys());
        const ownerKey = group.owner == null ? "none" : String(group.owner);
        if (keys.length === 1 && keys[0] === ownerKey) return;
        let occupier = null;
        let best = -1;
        keys.forEach(function (key) {
          if (key === ownerKey) return;
          const count = group.counts.get(key);
          if (count > best) {
            best = count;
            occupier = key === "none" ? null : Number(key);
          }
        });
        const feature = provinceFeature(pid, {
          scope: "province",
          id: pid,
          owner: group.owner,
          occupier: occupier,
          occupied: true,
        });
        if (!feature) return;
        fills.push(feature);
        pairs.push({ owner: nationColor(group.owner), occupier: nationColor(occupier) });
      });
    }
    halos.forEach(function (feature) {
      lines.push(feature);
    });
    edges.forEach(function (feature) {
      lines.push(feature);
    });
    const plain = [];
    const occupied = [];
    fills.forEach(function (feature) {
      if (feature.properties && feature.properties.occupied) occupied.push(feature);
      else plain.push(feature);
    });
    dropLayer(state.sectorFillLayer);
    dropLayer(state.sectorLineLayer);
    dropLayer(state.sectorOccLayer);
    state.sectorFillLayer = null;
    state.sectorLineLayer = null;
    state.sectorOccLayer = null;
    state.sectorPad = { sig: sig, bounds: grown, empty: !plain.length && !occupied.length && !lines.length };
    const latLng = wraps()
      ? function (coord) {
          return L.latLng(coord[1], presentX(coord[0]));
        }
      : null;
    if (plain.length) {
      const options = {
        pane: "sector",
        renderer: state.sectorFillRenderer,
        smoothFactor: 0,
        style: sectorStyle,
        onEachFeature: onSectorClick,
      };
      if (latLng) options.coordsToLatLng = latLng;
      state.sectorFillLayer = L.geoJSON({ type: "FeatureCollection", features: plain }, options);
      state.sectorFillLayer.addTo(map);
    }
    if (occupied.length) {
      const options = {
        pane: "sector",
        renderer: state.sectorRenderer,
        smoothFactor: 0,
        style: sectorStyle,
        onEachFeature: onSectorClick,
      };
      if (latLng) options.coordsToLatLng = latLng;
      state.sectorOccLayer = L.geoJSON({ type: "FeatureCollection", features: occupied }, options);
      state.sectorOccLayer.addTo(map);
      if (pairs.length) {
        installOccPatterns(pairs, document.querySelector(".leaflet-sector-pane svg"));
        state.sectorOccLayer.setStyle(sectorStyle);
      }
    }
    if (lines.length) {
      const options = {
        pane: "sectorline",
        renderer: state.sectorLineRenderer,
        smoothFactor: 0,
        interactive: false,
        style: sectorStyle,
      };
      if (latLng) options.coordsToLatLng = latLng;
      state.sectorLineLayer = L.geoJSON({ type: "FeatureCollection", features: lines }, options);
      state.sectorLineLayer.addTo(map);
    }
  }

  function renderHistory() {
    const map = state.map;
    if (!map) return;
    dropLayer(state.changeLayer);
    dropLayer(state.occLayer);
    dropLayer(state.revoltLayer);
    dropLayer(state.eventLayer);
    dropLayer(state.workLayer);
    dropLayer(state.workMarkers);
    dropLayer(state.fogLayer);
    dropLayer(state.battleLayer);
    state.changeLayer = null;
    state.occLayer = null;
    state.revoltLayer = null;
    state.eventLayer = null;
    state.workLayer = null;
    state.workMarkers = null;
    state.workMarkerKey = null;
    state.fogLayer = null;
    state.battleLayer = null;
    state.occPairs = [];
    const view = state.historyView;
    if (!view) return;

    const changes = [];
    Object.keys(view.colonies).forEach(function (key) {
      const colony = view.colonies[key];
      if (view.concealedProvinces[colony.province]) return;
      const feature = provinceFeature(colony.province, {
        role: "colony",
        id: colony.province,
        owner: colony.owner,
        stage: colony.stage,
      });
      if (feature) changes.push(feature);
    });
    Object.keys(view.owners).forEach(function (key) {
      const id = Number(key);
      if (view.colonies[id] || view.concealedProvinces[id]) return;
      const prov = state.provinces.get(id);
      const nextOwner = view.owners[id];
      // The photo already has the baked colour. Painting it again on the
      // history pane covers Auto terrain with a flat NPC fill whenever
      // world.json has moved on but this turn still shows the original owner.
      const worldOwner = prov && prov.nation_id ? prov.nation_id : null;
      if (!window.NB_FILL || !window.NB_FILL.shouldPaintHistoryOwnerFill(nextOwner, bakedNationId(id), worldOwner)) return;
      const feature = provinceFeature(id, { role: "transfer", id: id, owner: nextOwner });
      if (feature) changes.push(feature);
    });
    if (changes.length) {
      state.changeLayer = L.geoJSON(
        { type: "FeatureCollection", features: changes },
        {
          pane: "history",
          renderer: state.historyRenderer,
          smoothFactor: 0,
          interactive: false,
          style: changeStyle,
        }
      );
      state.changeLayer.addTo(map);
    }

    const occupations = [];
    view.occupations.forEach(function (occ) {
      if (view.concealedProvinces[occ.province]) return;
      const prov = state.provinces.get(occ.province);
      if (!provinceIsPublic(occ.province, prov)) return;
      const feature = provinceFeature(occ.province, {
        role: "occupation",
        id: occ.province,
        occupier: occ.occupier,
        owner: legalOwnerId(occ.province, prov),
      });
      if (!feature) return;
      occupations.push(feature);
      state.occPairs.push({
        owner: nationColor(feature.properties.owner),
        occupier: nationColor(occ.occupier),
      });
    });
    if (occupations.length) {
      state.occLayer = L.geoJSON(
        { type: "FeatureCollection", features: occupations },
        {
          pane: "history",
          renderer: state.historyRenderer,
          smoothFactor: 0,
          interactive: false,
          style: occStyle,
        }
      );
      if (state.overlays.occupied) state.occLayer.addTo(map);
      installOccPatterns(state.occPairs);
      state.occLayer.setStyle(occStyle);
    }

    const revoltFeatures = [];
    (view.revolts || []).forEach(function (id) {
      if (view.concealedProvinces[id]) return;
      const prov = state.provinces.get(id);
      if (!provinceIsPublic(id, prov)) return;
      const feature = provinceFeature(id, {
        role: "revolt",
        id: id,
        owner: legalOwnerId(id, prov),
      });
      if (feature) revoltFeatures.push(feature);
    });
    if (revoltFeatures.length) {
      state.revoltLayer = L.geoJSON(
        { type: "FeatureCollection", features: revoltFeatures },
        {
          pane: "history",
          renderer: state.historyRenderer,
          smoothFactor: 0,
          interactive: false,
          style: revoltStyle,
        }
      );
      if (state.overlays.revolts) state.revoltLayer.addTo(map);
      installRevoltPattern();
      state.revoltLayer.setStyle(revoltStyle);
    }

    const eventFeatures = [];
    (view.events || []).forEach(function (row) {
      const id = row.province;
      if (view.concealedProvinces[id]) return;
      const prov = state.provinces.get(id);
      if (!provinceIsPublic(id, prov)) return;
      const feature = provinceFeature(id, {
        role: "event",
        id: id,
        owner: legalOwnerId(id, prov),
      });
      if (feature) eventFeatures.push(feature);
    });
    if (eventFeatures.length) {
      state.eventLayer = L.geoJSON(
        { type: "FeatureCollection", features: eventFeatures },
        {
          pane: "history",
          renderer: state.historyRenderer,
          smoothFactor: 0,
          interactive: false,
          style: eventStyle,
        }
      );
      if (state.overlays.events) state.eventLayer.addTo(map);
      installEventPattern();
      state.eventLayer.setStyle(eventStyle);
    }

    if (view.works.length) {
      state.workLayer = L.geoJSON(
        {
          type: "FeatureCollection",
          features: view.works.map(function (work) {
            return {
              type: "Feature",
              properties: {
                role: "work",
                id: work.id,
                name: work.name,
                type: work.type,
                status: work.status,
                owner: work.owner,
                bbox: work.bbox,
              },
              geometry: { type: "Polygon", coordinates: work.rings },
            };
          }),
        },
        {
          pane: "history",
          renderer: state.historyRenderer,
          smoothFactor: 0,
          interactive: false,
          style: workStyle,
        }
      );
      state.workLayer.addTo(map);
    }

    const fogPolys = [];
    function pushFogGeom(geom) {
      if (!geom) return;
      if (geom.type === "Polygon") fogPolys.push(geom.coordinates);
      else if (geom.type === "MultiPolygon") {
        geom.coordinates.forEach(function (poly) {
          fogPolys.push(poly);
        });
      }
    }
    Object.keys(view.concealedProvinces).forEach(function (key) {
      const feature = provinceFeature(Number(key), { role: "fog" });
      if (feature) pushFogGeom(feature.geometry);
    });
    view.concealedSeas.forEach(function (sea) {
      pushFogGeom({ type: "Polygon", coordinates: sea.rings });
    });
    if (fogPolys.length) {
      const placedPolys = [];
      const shifts = wraps() ? viewShifts() : [0];
      const span = state.meta ? state.meta.width : 0;
      fogPolys.forEach(function (poly) {
        shifts.forEach(function (shift) {
          const dx = shift * span;
          placedPolys.push(dx ? poly.map(function (ring) { return shiftRing(ring, dx); }) : poly);
        });
      });
      const fogOptions = {
        pane: "fog",
        renderer: state.fogRenderer,
        smoothFactor: 0,
        interactive: false,
        style: function () {
          return { stroke: false, fill: true, fillColor: fogColor(), fillOpacity: 1, interactive: false };
        },
      };
      // One multipolygon, one canvas. The same fill covers every concealed shape, once.
      state.fogLayer = L.geoJSON(
        {
          type: "FeatureCollection",
          features: [
            {
              type: "Feature",
              properties: { role: "fog" },
              geometry: { type: "MultiPolygon", coordinates: placedPolys },
            },
          ],
        },
        fogOptions
      );
      state.fogLayer.addTo(map);
    }

    state.battleLayer = L.layerGroup();
    view.markers.forEach(function (marker) {
      if (markerHidden(marker)) return;
      const icon = L.divIcon({
        className: "nb-event nb-event-" + marker.kind,
        html: "<span>" + (marker.kind === "army" ? "Army" : "Battle") + "</span>",
        iconSize: marker.kind === "army" ? [52, 18] : [58, 18],
        iconAnchor: [26, 9],
      });
      const pin = L.marker([marker.y, marker.x], {
        icon: icon,
        keyboard: true,
        title: marker.name,
        zIndexOffset: 700,
      });
      pin.on("click", function (event) {
        L.DomEvent.stopPropagation(event);
        clearHighlight();
        setNationHash(null);
        openPopup(event.latlng, markerHtml(marker));
      });
      pin.addTo(state.battleLayer);
    });
    if (state.overlays.markers) state.battleLayer.addTo(map);
    refreshWorkMarkers();
  }

  function refreshWorkMarkers() {
    const map = state.map;
    if (!map) return;
    const works = (state.historyView && state.historyView.works) || [];
    const key = works
      .filter(function (work) {
        return workScreen(work).marker;
      })
      .map(function (work) {
        return work.id;
      })
      .join(",");
    if (key === state.workMarkerKey && (state.workMarkers || !key)) return;
    state.workMarkerKey = key;
    dropLayer(state.workMarkers);
    state.workMarkers = null;
    if (!key) return;
    const group = L.layerGroup();
    works.forEach(function (work) {
      if (!workScreen(work).marker) return;
      L.circleMarker([work.centroid[1], work.centroid[0]], {
        pane: "history",
        renderer: state.historyRenderer,
        radius: 5,
        weight: 2,
        color: "#16140f",
        fillColor: nationColor(work.owner),
        fillOpacity: work.status === "building" ? 0.45 : 1,
        interactive: false,
      }).addTo(group);
    });
    state.workMarkers = group.addTo(map);
  }

  function refreshHistoryZoom() {
    if (state.changeLayer) state.changeLayer.setStyle(changeStyle);
    if (state.workLayer) state.workLayer.setStyle(workStyle);
    if (state.occLayer) state.occLayer.setStyle(occStyle);
    if (state.occPairs && state.occPairs.length) installOccPatterns(state.occPairs);
    if (state.revoltLayer) {
      state.revoltLayer.setStyle(revoltStyle);
      installRevoltPattern();
    }
    if (state.eventLayer) {
      state.eventLayer.setStyle(eventStyle);
      installEventPattern();
    }
    refreshWorkMarkers();
  }

  function syncHistoryOverlays() {
    setOn(state.occLayer, !!state.overlays.occupied);
    setOn(state.revoltLayer, !!state.overlays.revolts);
    setOn(state.eventLayer, !!state.overlays.events);
    setOn(state.battleLayer, !!state.overlays.markers);
  }

  function restyleFlatForHistory() {
    if (!state.flatById) return;
    const next = new Set();
    const view = state.historyView;
    if (view) {
      Object.keys(view.owners).forEach(function (id) {
        next.add(Number(id));
      });
      Object.keys(view.colonies).forEach(function (id) {
        next.add(Number(id));
      });
      Object.keys(view.concealedProvinces).forEach(function (id) {
        next.add(Number(id));
      });
    }
    const prev = state.historyStyled || new Set();
    function paintFlat(id) {
      const layer = state.flatById.get(id);
      if (layer) layer.setStyle(flatStyle(layer.feature, false));
      const line = state.borderById && state.borderById.get(id);
      if (line) line.setStyle(flatStyle(line.feature, true));
    }
    prev.forEach(function (id) {
      if (next.has(id)) return;
      paintFlat(id);
    });
    next.forEach(paintFlat);
    state.historyStyled = next;
  }

  function pointSegDistance(px, py, ax, ay, bx, by) {
    const dx = bx - ax;
    const dy = by - ay;
    const len = dx * dx + dy * dy;
    if (!len) return Math.hypot(px - ax, py - ay);
    let t = ((px - ax) * dx + (py - ay) * dy) / len;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
  }

  function workAt(x, y) {
    const works = (state.historyView && state.historyView.works) || [];
    const history = window.NB_HISTORY;
    for (let i = works.length - 1; i >= 0; i--) {
      const box = works[i].bbox;
      if (x < box[0] || x > box[2] || y < box[1] || y > box[3]) continue;
      if (history.pointInRings(x, y, works[i].rings)) return works[i];
    }
    if (!state.map) return null;
    const click = state.map.latLngToContainerPoint([y, x]);
    for (let i = works.length - 1; i >= 0; i--) {
      const screen = workScreen(works[i]);
      if (screen.minor >= 12) continue;
      const ring = works[i].rings[0];
      for (let p = 0; p < ring.length - 1; p++) {
        const a = state.map.latLngToContainerPoint([ring[p][1], ring[p][0]]);
        const b = state.map.latLngToContainerPoint([ring[p + 1][1], ring[p + 1][0]]);
        if (pointSegDistance(click.x, click.y, a.x, a.y, b.x, b.y) <= 8) return works[i];
      }
      if (screen.marker) {
        const center = state.map.latLngToContainerPoint([works[i].centroid[1], works[i].centroid[0]]);
        if (Math.hypot(click.x - center.x, click.y - center.y) <= 12) return works[i];
      }
    }
    return null;
  }

  function concealedSeaAt(x, y) {
    const seas = (state.historyView && state.historyView.concealedSeas) || [];
    for (let i = seas.length - 1; i >= 0; i--) {
      const box = seas[i].bbox;
      if (x < box[0] || x > box[2] || y < box[1] || y > box[3]) continue;
      if (window.NB_HISTORY.pointInRings(x, y, seas[i].rings)) return seas[i];
    }
    return null;
  }

  function findWorkAny(id) {
    const west = state.meta ? state.meta.hidden_west_of : 3592;
    const index = window.NB_HISTORY.workIndex(state.historySnapshots, id, west);
    if (index < 0) return null;
    const folded = window.NB_HISTORY.fold(state.historySnapshots, index, west);
    const work = folded.works.find(function (item) {
      return item.id === id;
    });
    return work ? { work: work, index: index } : null;
  }

  function showWork(work, index) {
    const visible = state.historyView && state.historyView.works.some(function (item) {
      return item.id === work.id;
    });
    if (!visible) goToHistory(index);
    const shown =
      (state.historyView &&
        state.historyView.works.find(function (item) {
          return item.id === work.id;
        })) ||
      work;
    clearHighlight();
    setNationHash(null);
    if (shown.bbox) flyToBox(shown.bbox, 8);
    openPopup(L.latLng(shown.centroid[1], shown.centroid[0]), workHtml(shown));
  }

  function goToHistory(index, options) {
    options = options || {};
    const snaps = state.historySnapshots || [];
    const max = Math.max(0, snaps.length - 1);
    const next = snaps.length ? Math.max(0, Math.min(Number(index) || 0, max)) : 0;
    if (!options.force && state.historyView && next === state.historyIndex) return;
    state.historyIndex = next;
    const west = state.meta ? state.meta.hidden_west_of : 3592;
    state.historyView = window.NB_HISTORY.fold(snaps, next, west);
    const range = document.getElementById("timeline-range");
    const label = document.getElementById("timeline-label");
    const prev = document.getElementById("timeline-prev");
    const nextButton = document.getElementById("timeline-next");
    if (range) {
      range.max = String(max);
      range.value = String(next);
      range.disabled = snaps.length < 2;
      range.setAttribute("aria-valuetext", state.historyView.label);
    }
    if (label) label.textContent = state.historyView.label;
    if (prev) prev.disabled = next <= 0;
    if (nextButton) nextButton.disabled = next >= max;
    renderHistory();
    renderSectors();
    renderAlliances();
    renderReligions();
    restyleFlatForHistory();
    renderOwnerRecolor();
    renderOwnerSeams();
    renderUnionJuniors();
    renderConfederation();
    if (state.activeNationId) {
      const selected = state.nationsById.get(state.activeNationId);
      if (selected) showHighlight(appliedProvinceIds(selected.id), hexToRgb(nationColor(selected.id)));
    }
    rebuildMarks();
    paintClaims();
    if (state.infraRaw) applyInfra();
    if (state.tradeRaw) renderTrade();
    const concealedKey = Object.keys((state.historyView && state.historyView.concealedProvinces) || {})
      .sort()
      .join(",");
    if (concealedKey !== state.concealedKey && state.nations.length) {
      state.concealedKey = concealedKey;
      applyClaims();
    }
    refreshProvinceLabels();
    state.sectorHit = null;
    clearSectorHighlight();
    if (!options.silent && state.map) state.map.closePopup();
    refreshFlagCard();
  }

  function previewHistoryLabel(index) {
    const snaps = state.historySnapshots || [];
    const max = Math.max(0, snaps.length - 1);
    const next = snaps.length ? Math.max(0, Math.min(Number(index) || 0, max)) : 0;
    const snap = snaps[next];
    const text = window.NB_HISTORY && snap ? window.NB_HISTORY.labelOf(snap) : "";
    if (!text) return next;
    const label = document.getElementById("timeline-label");
    const range = document.getElementById("timeline-range");
    if (label) label.textContent = text;
    if (range) range.setAttribute("aria-valuetext", text);
    return next;
  }

  function cancelHistoryFrame() {
    if (state.historyFrame) {
      cancelAnimationFrame(state.historyFrame);
      state.historyFrame = 0;
    }
    state.historyPending = null;
  }

  function displayedHistoryIndex() {
    return state.historyPending == null ? state.historyIndex || 0 : state.historyPending;
  }

  // The thumb can fire many times per frame. Paint the label immediately and
  // draw the map once on the next frame. Buttons and the pointer release draw now.
  function queueHistory(index, immediate) {
    const next = previewHistoryLabel(index);
    if (immediate) {
      cancelHistoryFrame();
      goToHistory(next);
      return;
    }
    state.historyPending = next;
    if (state.historyFrame) return;
    state.historyFrame = requestAnimationFrame(function () {
      state.historyFrame = 0;
      const pending = state.historyPending;
      state.historyPending = null;
      if (pending == null) return;
      goToHistory(pending);
    });
  }

  function stopTimelinePlay() {
    if (state.timelinePlay) {
      window.clearInterval(state.timelinePlay);
      state.timelinePlay = 0;
    }
    const play = document.getElementById("timeline-play");
    if (!play) return;
    play.setAttribute("aria-pressed", "false");
    play.setAttribute("aria-label", "Play history");
    play.textContent = "\u25b6";
  }

  function startTimelinePlay() {
    if (state.historyPending != null) {
      const pending = state.historyPending;
      cancelHistoryFrame();
      goToHistory(pending);
    }
    const snaps = state.historySnapshots || [];
    const max = Math.max(0, snaps.length - 1);
    if ((state.historyIndex || 0) >= max) goToHistory(0);
    function step() {
      const limit = Math.max(0, (state.historySnapshots || []).length - 1);
      if ((state.historyIndex || 0) >= limit) {
        stopTimelinePlay();
        return;
      }
      cancelHistoryFrame();
      goToHistory(state.historyIndex + 1);
    }
    step();
    state.timelinePlay = window.setInterval(step, 700);
    const play = document.getElementById("timeline-play");
    if (!play) return;
    play.setAttribute("aria-pressed", "true");
    play.setAttribute("aria-label", "Pause history");
    play.textContent = "\u25a0";
  }

  function renderTimelineTicks() {
    const box = document.getElementById("timeline-ticks");
    const snaps = state.historySnapshots || [];
    if (!box) return;
    box.innerHTML = "";
    const max = Math.max(1, snaps.length - 1);
    const seen = {};
    snaps.forEach(function (snap, index) {
      const cycle = Number(snap && snap.cycle) || 0;
      if (seen[cycle]) return;
      seen[cycle] = true;
      const mark = document.createElement("i");
      mark.style.left = (index / max) * 100 + "%";
      mark.title = cycle === 0 ? "Start" : "Cycle " + cycle;
      box.appendChild(mark);
    });
  }

  function installTimeline() {
    if (state.timelineReady) return;
    state.timelineReady = true;
    const range = document.getElementById("timeline-range");
    const prev = document.getElementById("timeline-prev");
    const nextButton = document.getElementById("timeline-next");
    const play = document.getElementById("timeline-play");
    if (!range || !prev || !nextButton) return;
    document.body.classList.add("has-timeline");
    renderTimelineTicks();
    range.addEventListener("input", function () {
      stopTimelinePlay();
      queueHistory(Number(range.value), false);
    });
    range.addEventListener("change", function () {
      stopTimelinePlay();
      queueHistory(Number(range.value), true);
    });
    prev.addEventListener("click", function () {
      stopTimelinePlay();
      queueHistory(displayedHistoryIndex() - 1, true);
    });
    nextButton.addEventListener("click", function () {
      stopTimelinePlay();
      queueHistory(displayedHistoryIndex() + 1, true);
    });
    if (play) {
      play.addEventListener("click", function () {
        if (state.timelinePlay) stopTimelinePlay();
        else startTimelinePlay();
      });
    }
  }

  async function loadHistory() {
    const fallback = [{ id: "cycle-0", cycle: 0, label: "Start (Cycle 0)" }];
    try {
      const res = await fetch(dataUrl("data/history/index.json"));
      if (!res.ok) return fallback;
      const index = await res.json();
      const files = Array.isArray(index) ? index : index.snapshots || [];
      const snaps = [];
      for (let i = 0; i < files.length; i++) {
        const name = String(files[i] || "");
        if (!/^[\w.-]+\.json$/.test(name)) continue;
        const file = await fetch(dataUrl("data/history/" + name));
        if (!file.ok) continue;
        snaps.push(await file.json());
      }
      return snaps.length ? snaps : fallback;
    } catch (err) {
      console.error(err);
      return fallback;
    }
  }

  const TERRAIN_LEGEND = [
    ["forest", "Forest", "#2f6b3a", false],
    ["jungle", "Jungle", "#1d6a45", false],
    ["plains", "Plains", "#c6b47a", false],
    ["hills", "Hills", "#8d7344", false],
    ["desert", "Desert", "#d2b48c", false],
    ["snow", "Snow", "#e7eef2", false],
    ["mountains", "Mountains", "#6d6875", false],
    ["marsh", "Marsh", "#6f8f72", false],
    ["grassland", "Grassland", "#8fad62", false],
    ["tundra", "Tundra", "#b7c4be", false],
    ["steppe", "Steppe", "#AAAA70", true],
    ["savanna", "Savanna", "#B8AA62", true],
    ["taiga", "Taiga", "#346244", true],
    ["dunes", "Dunes", "#EED698", true],
    ["volcanic", "Volcanic", "#5C504C", true],
  ];

  const DEPOSIT_GLYPH = {
    Fe: "M3 11h8l1 3H2l1-3Zm1 3h6v2H4v-2Z",
    Ag: "M7 2a5 5 0 1 0 .1 0ZM7 4.2v5.6M5.2 5.4h3.6",
    Gm: "M7 2 12 7 7 12 2 7Z",
    S: "M7 2 12 12H2Z",
    Gt: "M4 12c2-1 2-4 0-6M7 12c2-1 2-5 0-7M10 12c2-1 2-4 0-5",
    Na: "M7 2 9 6 7 12 5 6Z",
    Sp: "M7 1.5 8.4 5H12L9 7.2 10.2 11 7 8.8 3.8 11 5 7.2 2 5h3.6Z",
    Dy: "M7 2c2 3 3 4 3 6a3 3 0 0 1-6 0c0-2 1-3 3-6Z",
    Hw: "M2 8h10v3H2ZM2 6h10",
    Hr: "M3 9c0-3 2-5 4-5s4 2 4 5H3Z",
    Fu: "M3 8c1-3 7-3 8 0-2 3-6 3-8 0Z",
    Pe: "M7 3a4 4 0 1 0 .1 0Z",
    Wh: "M2 8c2 2 3 2 5 0 2 2 3 2 5 0",
    Sf: "M2 5h10v2H2Zm1 2h8l-1 5H4Z",
  };

  // Bright inks so each mark stays distinct on the navy legend and on dark land.
  const DEPOSIT_INK = {
    Fe: "#ff8a3d",
    Ag: "#e7eef8",
    Gm: "#3ee08a",
    S: "#ffe14a",
    Gt: "#f0b429",
    Na: "#c5d7f2",
    Sp: "#ff5d4a",
    Dy: "#e06bff",
    Hw: "#e09a4a",
    Hr: "#f2c9a0",
    Fu: "#f0b7c8",
    Pe: "#f4f0ff",
    Wh: "#7ecff2",
    Sf: "#ffffff",
  };

  const HAZARD_COLOR = { storm: "#6a5a8a", reef: "#8a5a4a", shoal: "#c4a574", ice: "#9bb8c9", monster: "#7a3048" };

  function depositGlyph(code) {
    const path = DEPOSIT_GLYPH[code] || DEPOSIT_GLYPH.Fe;
    const ink = DEPOSIT_INK[code] || "#f4efe4";
    const stroke =
      ' fill="none" stroke-linejoin="round" stroke-linecap="round" d="' + path + '"';
    return (
      '<svg viewBox="0 0 14 14" width="18" height="18" aria-hidden="true">' +
      '<path stroke="#0b1224" stroke-width="3.4"' +
      stroke +
      "/><path stroke=\"" +
      ink +
      '" stroke-width="1.7"' +
      stroke +
      "/></svg>"
    );
  }

  function terrainsInUse() {
    const used = {};
    state.provinces.forEach(function (prov) {
      if (prov.state === "hidden" || prov.state === "sighted") return;
      if (prov.terrain) used[String(prov.terrain).toLowerCase()] = true;
      (prov.mix || []).forEach(function (pair) {
        if (pair && pair[0]) used[String(pair[0]).toLowerCase()] = true;
      });
    });
    return used;
  }

  function renderLegend() {
    const root = document.getElementById("map-legend");
    if (!root || !wraps()) return;
    const used = terrainsInUse();
    const terrain = TERRAIN_LEGEND.filter(function (row) {
      return !row[3] || used[row[0]];
    })
      .map(function (row) {
        return '<li><i class="swatch" style="background:' + row[2] + '"></i>' + esc(row[1]) + "</li>";
      })
      .join("");
    const resources = Object.keys(DEPOSIT_GLYPH)
      .map(function (code) {
        return '<li class="legend-icon">' + depositGlyph(code) + "<span>" + esc(code) + "</span></li>";
      })
      .join("");
    const blurb = document.querySelector("#info .info-body p");
    if (blurb && blurb.textContent.indexOf("The western lands are unexplored.") >= 0) {
      blurb.textContent = blurb.textContent.replace(
        "The western lands are unexplored.",
        "Uncharted waters and lands stay under fog until they are revealed."
      );
    }
    root.hidden = false;
    root.innerHTML =
      '<button type="button" id="legend-toggle" aria-expanded="false" aria-controls="legend-body">Legend</button>' +
      '<div id="legend-body" class="legend-body" hidden>' +
      "<p>Terrain</p><ul>" + terrain + "</ul>" +
      "<p>Resources</p><ul class=\"legend-icons\">" + resources + "</ul>" +
      "<p>Alliances</p><ul id=\"legend-alliances\">" + allianceLegendItems() + "</ul>" +
      "<p>Winds and currents</p><ul><li>Wind bands are arrows. Currents are lines with arrowheads, and they stop over land.</li></ul>" +
      "<p>Hazards</p><ul><li>Tinted areas are hazards. An X marks a chokepoint.</li></ul>" +
      "<p>Fog</p><ul>" +
      "<li><i class=\"swatch\" style=\"background:#dac092\"></i>Hidden</li>" +
      "<li><i class=\"swatch\" style=\"background:#c4b48a\"></i>Sighted</li>" +
      "<li><i class=\"swatch\" style=\"background:#8fad62\"></i>Charted</li>" +
      "<li><i class=\"swatch\" style=\"background:#2f6b3a\"></i>Explored</li>" +
      "</ul></div>";
    const button = document.getElementById("legend-toggle");
    button.addEventListener("click", function () {
      const open = button.getAttribute("aria-expanded") !== "true";
      setLegendOpen(open);
    });
    let saved = false;
    try {
      saved = localStorage.getItem("nb-legend-open") === "1";
    } catch (err) {
      saved = false;
    }
    setLegendOpen(saved);
  }

  function narrowMap() {
    return window.matchMedia("(max-width: 768px)").matches;
  }

  function setLayersOpen(open) {
    const panel = document.getElementById("layer-panel");
    const button = document.querySelector(".nb-layers-toggle");
    if (!panel || !button) return;
    if (open) panel.removeAttribute("hidden");
    else panel.setAttribute("hidden", "");
    button.setAttribute("aria-expanded", String(!!open));
    if (open && narrowMap()) setLegendOpen(false);
  }

  function setLegendOpen(open) {
    const root = document.getElementById("map-legend");
    const button = document.getElementById("legend-toggle");
    const body = document.getElementById("legend-body");
    if (!root || !button || !body) return;
    root.classList.toggle("is-collapsed", !open);
    button.setAttribute("aria-expanded", String(!!open));
    body.hidden = !open;
    try {
      localStorage.setItem("nb-legend-open", open ? "1" : "0");
    } catch (err) {
      /* private mode */
    }
    if (open && narrowMap()) setLayersOpen(false);
  }

  function appendRoundControls(panel) {
    const block = document.createElement("div");
    block.innerHTML =
      "<p>Round world</p>" +
      '<label><input type="checkbox" data-overlay="deposits"> Resources</label>' +
      '<label><input type="checkbox" data-overlay="winds"> Winds &amp; currents</label>' +
      '<label><input type="checkbox" data-overlay="hazards"> Hazards</label>' +
      '<label><input type="checkbox" data-overlay="landmarks"> Landmarks</label>';
    while (block.firstChild) panel.appendChild(block.firstChild);
    panel.querySelectorAll("input[data-overlay]").forEach(function (input) {
      if (input.dataset.bound) return;
      input.dataset.bound = "1";
    });
    const fresh = panel.querySelectorAll('input[data-overlay="deposits"], input[data-overlay="winds"], input[data-overlay="hazards"], input[data-overlay="landmarks"]');
    fresh.forEach(function (input) {
      input.addEventListener("change", function () {
        state.overlays[input.dataset.overlay] = input.checked;
        renderAtlas();
      });
    });
  }

  function syncImageCopies(kind) {
    if (!wraps() || !state.map) return;
    const primary = kind === "highlight" ? state.highlightLayer : state.claimLayer;
    const url = kind === "highlight" ? state.highlightUrl : state.claimUrl;
    const key = kind + "Copies";
    (state[key] || []).forEach(function (layer) {
      if (state.map.hasLayer(layer)) state.map.removeLayer(layer);
    });
    state[key] = [];
    if (!primary || !url) return;
    viewShifts().forEach(function (shift) {
      if (!shift) return;
      const w = state.meta.width;
      const layer = L.imageOverlay(url, L.latLngBounds([0, shift * w], [state.meta.height, (shift + 1) * w]), {
        interactive: false,
        opacity: kind === "highlight" && state.mode === "terrain" ? 0 : 1,
        zIndex: kind === "highlight" ? 3 : 2,
      });
      layer.addTo(state.map);
      state[key].push(layer);
    });
  }

  function refreshWrapCopies() {
    if (!wraps() || !state.map) return;
    const sig = viewShifts().join(",");
    if (sig !== state.wrapShiftSig) {
      state.wrapShiftSig = sig;
      syncImageCopies("highlight");
      syncImageCopies("claim");
      if (state.bakedProvinces && state.bakedProvinces.size) renderUnionJuniors();
    }
    // The close-zoom board is one shifted copy. Rebuild it only while it is on screen.
    const flatOn = flatAmount(state.map.getZoom()) > 0.02;
    if (flatOn && state.flatParts && state.flatShiftSig !== sig) {
      state.flatShiftSig = sig;
      state.flatPad = null;
      paintVisibleFlat();
    }
  }

  function atlasLatLng(x, y) {
    return [y, wraps() ? presentX(x) : x];
  }

  function depositTip(deposit) {
    const luxury = deposit.luxury ? " · luxury" : "";
    return (
      esc(deposit.name || deposit.code) +
      (deposit.effect ? " — " + esc(deposit.effect) : "") +
      (deposit.worked_by ? " Worked by " + esc(deposit.worked_by) + "." : "") +
      luxury
    );
  }

  function renderAtlas() {
    const map = state.map;
    if (!map || !wraps()) return;
    if (state.atlasLayer) {
      map.removeLayer(state.atlasLayer);
      state.atlasLayer = null;
    }
    const group = L.layerGroup();
    const zoom = map.getZoom();
    const showDeposits = state.overlays.deposits && zoom >= (state.meta.native_zoom || 0) - 2;
    if (showDeposits) {
      const byProvince = {};
      (state.deposits || []).forEach(function (deposit) {
        const id = Number(deposit.province);
        if (!byProvince[id]) byProvince[id] = [];
        byProvince[id].push(deposit);
      });
      Object.keys(byProvince).forEach(function (key) {
        const prov = state.provinces.get(Number(key));
        if (!prov || !prov.xy || !provinceIsPublic(Number(key), prov)) return;
        byProvince[key].forEach(function (deposit, index) {
          const x = prov.xy[0] + (index - (byProvince[key].length - 1) / 2) * 18;
          const marker = L.marker(atlasLatLng(x, prov.xy[1]), {
            icon: L.divIcon({
              className: "nb-deposit" + (deposit.luxury ? " is-luxury" : ""),
              html: depositGlyph(deposit.code),
              iconSize: [18, 18],
              iconAnchor: [9, 9],
            }),
            title: deposit.name || deposit.code,
            keyboard: true,
          });
          marker.bindTooltip(depositTip(deposit), { direction: "top", className: "nb-tip" });
          marker.addTo(group);
        });
      });
    }
    if (state.overlays.winds) {
      const book = state.winds || { winds: [], currents: [] };
      (book.winds || []).forEach(function (wind) {
        const points = wind.points || wind.band || [];
        if (points.length < 2) return;
        const drawn = wraps() ? presentPath(points) : points;
        L.polyline(drawn.map(function (pt) { return [pt[1], pt[0]]; }), {
          color: "#8a6a32",
          weight: 2,
          opacity: 0.85,
          interactive: false,
        }).addTo(group);
        const last = drawn[drawn.length - 1];
        const prev = drawn[drawn.length - 2];
        const angle = Math.atan2(last[1] - prev[1], last[0] - prev[0]);
        L.marker(atlasLatLng(last[0], last[1]), {
          icon: L.divIcon({
            className: "nb-arrow",
            html: '<svg viewBox="0 0 12 12" width="12" height="12"><path fill="#8a6a32" d="M1 6h7L6 3l5 3-5 3 2-3Z" transform="rotate(' + (angle * 180 / Math.PI) + ' 6 6)"/></svg>',
            iconSize: [12, 12],
            iconAnchor: [6, 6],
          }),
          interactive: false,
        }).addTo(group);
      });
      (book.currents || []).forEach(function (current) {
        const points = current.points || [];
        const runs = [];
        let run = [];
        points.forEach(function (pt) {
          const onLand = provinceAt(pt[0], pt[1]) > 0;
          if (onLand) {
            if (run.length > 1) runs.push(run);
            run = [];
            return;
          }
          run.push(pt);
        });
        if (run.length > 1) runs.push(run);
        runs.forEach(function (part) {
          const drawn = wraps() ? presentPath(part) : part;
          L.polyline(drawn.map(function (pt) { return [pt[1], pt[0]]; }), {
            color: "#2e7d8c",
            weight: 2,
            opacity: 0.9,
            interactive: false,
          }).addTo(group);
          const last = drawn[drawn.length - 1];
          L.circleMarker([last[1], wraps() ? last[0] : last[0]], {
            radius: 3,
            color: "#2e7d8c",
            weight: 2,
            fillOpacity: 1,
            interactive: false,
          }).addTo(group);
        });
      });
    }
    if (state.overlays.hazards) {
      const book = state.hazards || { areas: [], chokepoints: [] };
      (book.areas || []).forEach(function (area) {
        const rings = area.rings || [];
        if (!rings.length) return;
        const color = HAZARD_COLOR[area.kind] || "#6a5344";
        const coordinates = typeof rings[0][0] === "number" ? [rings] : rings;
        L.geoJSON(
          { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: coordinates } },
          {
            interactive: false,
            style: { color: color, weight: 1, fillColor: color, fillOpacity: 0.28 },
            coordsToLatLng: function (coord) {
              return L.latLng(coord[1], wraps() ? presentX(coord[0]) : coord[0]);
            },
          }
        ).addTo(group);
      });
      (book.chokepoints || []).forEach(function (point) {
        L.marker(atlasLatLng(point.x, point.y), {
          icon: L.divIcon({
            className: "nb-choke",
            html: '<svg viewBox="0 0 12 12" width="12" height="12"><path stroke="#7a3048" stroke-width="1.6" d="M2 2l8 8M10 2L2 10"/></svg>',
            iconSize: [12, 12],
            iconAnchor: [6, 6],
          }),
          title: point.name || "Chokepoint",
        }).addTo(group);
      });
    }
    if (state.overlays.landmarks) {
      (state.landmarks || []).forEach(function (mark) {
        const prov = mark.province != null ? state.provinces.get(Number(mark.province)) : null;
        const x = mark.x != null ? mark.x : prov && prov.xy ? prov.xy[0] : null;
        const y = mark.y != null ? mark.y : prov && prov.xy ? prov.xy[1] : null;
        if (x == null || y == null) return;
        const marker = L.marker(atlasLatLng(x, y), {
          icon: L.divIcon({
            className: "nb-landmark",
            html: '<svg viewBox="0 0 12 12" width="12" height="12"><path fill="#f4e2b0" stroke="#1b2430" stroke-width="1" d="M6 1 11 6 6 11 1 6Z"/></svg>',
            iconSize: [12, 12],
            iconAnchor: [6, 6],
          }),
          title: mark.name || "Landmark",
          keyboard: true,
        });
        if (mark.name) marker.bindTooltip(esc(mark.name), { direction: "top", className: "nb-tip" });
        marker.addTo(group);
      });
    }
    state.atlasLayer = group;
    if (group.getLayers().length) group.addTo(map);
  }

  // Stable data URL. A Date.now() query forced a full download on every visit.
  var DATA_REV = "5";
  function dataUrl(path) {
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "v=" + DATA_REV;
  }

  function pause() {
    return new Promise(function (resolve) {
      setTimeout(resolve, 0);
    });
  }

  function loadJson(path, fallback, offThread) {
    const url = dataUrl(path);
    function onMain() {
      return fetch(url).then(function (res) {
        return res.ok ? res.json() : fallback;
      }).catch(function () {
        return fallback;
      });
    }
    if (!offThread || typeof Worker !== "function") return onMain();
    return new Promise(function (resolve) {
      let worker;
      try {
        worker = new Worker("js/parse-worker.js");
      } catch (err) {
        worker = null;
      }
      if (!worker) {
        onMain().then(resolve);
        return;
      }
      let settled = false;
      function finish(value) {
        if (settled) return;
        settled = true;
        worker.terminate();
        resolve(value);
      }
      worker.onmessage = function (event) {
        const payload = event.data || {};
        if (!payload.ok) console.error("parse worker", url, payload.error);
        finish(payload.ok ? payload.data : fallback);
      };
      worker.onerror = function () {
        worker.terminate();
        onMain().then(finish);
      };
      worker.postMessage(new URL(url, window.location.href).toString());
    });
  }

  function loadText(path, fallback) {
    return fetch(dataUrl(path)).then(function (res) {
      return res.ok ? res.text() : fallback;
    }).catch(function () {
      return fallback;
    });
  }

  async function loadOptionalJson(url, fallback) {
    try {
      const res = await fetch(dataUrl(url));
      if (!res.ok) return fallback;
      return await res.json();
    } catch (err) {
      return fallback;
    }
  }

  async function loadRest() {
    const [claims, settlements, buildings, alliances, religions, religionDetails, provinceNames, flags] = await Promise.all([
      loadJson("data/claims.json", {}),
      loadText("data/settlements.csv", ""),
      loadText("data/buildings.csv", ""),
      loadText("data/alliances.csv", ""),
      loadText("data/religions.csv", ""),
      loadJson("data/religion-details.json", {}),
      loadText("data/province_names.csv", ""),
      loadJson("data/flags.json", {}),
    ]);
    state.claims = normalizeClaims(claims);
    state.capitalNames = loadCapitalNames(settlements);
    state.settlementRows = loadSettlementRows(settlements);
    state.buildings = loadBuildings(buildings);
    state.alliances = loadAlliances(alliances);
    state.religions = loadReligions(religions);
    state.religionDetails = religionDetails || {};
    state.provinceNames = loadProvinceNames(provinceNames);
    state.flags = loadFlags(flags);
    if (state.concealedKey == null) {
      state.concealedKey = "";
      applyClaims();
    }
    await pause();
    const sectors = await loadJson("data/sectors.geojson", { features: [] }, true);
    const sectorControl = await loadText("data/sector_control.csv", "");
    state.sectorFeatures = (sectors && sectors.features) || [];
    state.sectorById = null;
    state.sectorPoints = new Map();
    state.sectorAnchors = null;
    state.sectorRows = loadSectorControl(sectorControl);
    const slots = await loadJson("data/province_slots.json", null, true);
    state.slotsData = slots;
    state.sectorLevels = loadSectorLevels(slots);
    await pause();
    state.buildingByProvince = indexBuildingSeasons(await loadJson("data/building_seasons.json", { rows: [] }));
    state.historySnapshots = await loadHistory();
    installTimeline();
    goToHistory(Math.max(0, state.historySnapshots.length - 1), { force: true, silent: true });
    await pause();
    const infra = await loadJson("data/infrastructure.json", { capitals: true, places: [], roads: [] }, true);
    applyInfra(infra);
    const trade = await loadJson("data/trade_routes.json", { routes: [] });
    applyTrade(trade);
    const rivers = await loadJson("data/rivers.geojson", { features: [] }, true);
    state.rivers = rivers && rivers.features ? rivers : { features: [] };
    renderRivers();
    await pause();
    const flat = await loadJson("data/flat.geojson", null, true);
    if (flat) applyFlat(flat);
    if (state.meta && state.meta.wrap_x) {
      const packs = await Promise.all([
        loadOptionalJson("data/deposits.json", []),
        loadOptionalJson("data/winds_currents.json", { winds: [], currents: [] }),
        loadOptionalJson("data/hazards.json", { areas: [], chokepoints: [] }),
        loadOptionalJson("data/landmarks.json", []),
      ]);
      state.deposits = Array.isArray(packs[0]) ? packs[0] : (packs[0] && packs[0].deposits) || [];
      state.winds = packs[1] && packs[1].winds ? packs[1] : { winds: [], currents: [] };
      state.hazards = packs[2] && packs[2].areas ? packs[2] : { areas: [], chokepoints: [] };
      state.landmarks = Array.isArray(packs[3]) ? packs[3] : [];
      renderLegend();
      renderAtlas();
    }
    if (location.hash.indexOf("#nation=") === 0) openHash(true);
  }

  async function main() {
    setupInfo();
    setupSearch();
    headerOffset();
    setStatus("Loading map…", false);
    const meta = await loadJson("data/meta.json", null);
    if (!meta || !meta.width) throw new Error("meta");
    initMap(meta);
    const world = await loadJson("data/world.json", null);
    if (!world) throw new Error("world");
    const lut = await loadLookup(meta);
    state.lut = lut;
    indexWorld(world);
    state.map.on("click", onMapClick);
    state.map.on("mousemove", onMapHover);
    state.map.on("mouseout", closeProvinceTip);
    state.map.on("popupopen", function () {
      state.popupOpen = true;
      closeProvinceTip();
    });
    state.map.on("popupclose", function () {
      state.popupOpen = false;
    });
    setStatus("", false);
    window.addEventListener("hashchange", function () {
      openHash(true);
    });
    loadRest().catch(function (err) {
      console.error(err);
    });
  }

  main().catch(function (err) {
    console.error(err);
    setStatus("The map data failed to load.", true);
  });
})();
