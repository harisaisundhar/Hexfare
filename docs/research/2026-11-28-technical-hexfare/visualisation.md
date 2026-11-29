# Visualisation stack

Research axis for Hexfare technical study — 2026-11-28.

---

## Findings

### Recommended shape: deck.gl scripting over MapLibre, token-free vector tiles

For Hexfare's constraint of a static `web/` folder with no bundler, the best-aligned integration path is deck.gl's **Scripting API**: load UMD bundles via pinned CDN script tags, construct `deck.DeckGL` with a `mapStyle` URL, and stack `H3HexagonLayer`, `ScatterplotLayer`, and `ArcLayer` in one `layers` array synced to the server's aggregated WebSocket feed or a replay file from `sim/trace.py`. The official standalone guide documents exactly this pattern with MapLibre and OpenFreeMap Positron (`deck.gl/docs/get-started/using-standalone.md`, commit `978c5344c19a556644076ee60f913325bb4e851d`; `deck.gl/examples/get-started/scripting/maplibre/index.html`, same commit) ([deck.gl Using Standalone](https://deck.gl/docs/get-started/using-standalone) (accessed 2026-11-28, confidence: High, tier: Primary)).

`H3HexagonLayer` is a composite layer that depends on **h3-js loaded separately**: the main `deck.gl` UMD bundle externalises `h3-js` and throws at runtime if the global API is missing or still on H3 v3 function names (`polygonToCells` check in `deck.gl/modules/main/bundle.ts`, commit `978c5344c19a556644076ee60f913325bb4e851d`) ([H3HexagonLayer](https://deck.gl/docs/api-reference/geo-layers/h3-hexagon-layer) (accessed 2026-11-28, confidence: High, tier: Primary)). **h3-js 4.5.0** wraps **H3 C API v4.5.0** and uses v4 cell strings such as `87283472bffffff` via `latLngToCell` / accessors returning the same index type (`h3-js/README.md`, commit `9c306d03c40b4e8dd5c38a0d482a7992f255923b`) ([h3-js](https://github.com/uber/h3-js) (accessed 2026-11-28, confidence: High, tier: Primary)). Hexfare's Python side should emit the same string form the viewer passes to `getHexagon`.

For the basemap, **OpenFreeMap** public vector styles require no API key, allow commercial use, and document attribution as “OpenFreeMap © OpenMapTiles Data from OpenStreetMap” (MapLibre can render this automatically) ([OpenFreeMap](https://openfreemap.org/) (accessed 2026-11-28, confidence: High, tier: Primary); [OpenFreeMap GitHub](https://github.com/hyperknot/openfreemap) (accessed 2026-11-28, confidence: High, tier: Primary)). deck.gl's own MapLibre pure-JS example already uses `https://tiles.openfreemap.org/styles/positron` (`deck.gl/examples/get-started/pure-js/maplibre/app.js`, commit `978c5344c19a556644076ee60f913325bb4e851d`). **CARTO** and **Stadia** basemaps are technically MapLibre-compatible but both expect an **API key** (or domain auth) for non-local production use ([CARTO Basemaps](https://carto.com/basemaps/) (accessed 2026-11-28, confidence: High, tier: Primary); [Stadia Static Maps auth](https://docs.stadiamaps.com/static-maps/) (accessed 2026-11-28, confidence: High, tier: Primary)), which conflicts with Hexfare's “no API tokens” demo goal unless the demo stays on `localhost` (Stadia's localhost exception only).

Hitting **`tile.openstreetmap.org` raster tiles** from a live stadium-spike demo is explicitly discouraged: OSMF's tile usage policy forbids bulk prefetch/offline archives, requires correct attribution and identifiable `User-Agent`, and reserves the right to block heavy use without notice ([OSMF Tile Usage Policy](https://operations.osmfoundation.org/policies/tiles/) (accessed 2026-11-28, confidence: High, tier: Primary)). Vector community tiles are a separate policy; the raster endpoint is the common foot-gun for quick Leaflet demos.

### MapLibre version vs “no build step”

**MapLibre GL JS 6.20.0** (current npm; `maplibre-gl-js/package.json`, commit `0a5b073a639c4b2855901c1ba8e0bb351d768243`) ships **BSD-3-Clause** (`LICENSE.txt`, same commit) ([MapLibre GL JS](https://maplibre.org/maplibre-gl-js/) (accessed 2026-11-28, confidence: High, tier: Primary)). For script-tag integration, however, **`dist/maplibre-gl.js` returns HTTP 404 for 6.20.0 on unpkg** (verified 2026-11-28), whereas **4.7.1 and 5.6.2 still serve a classic UMD build** (verified 2026-11-28). This suggests Hexfare should **pin MapLibre to 5.6.2** (last UMD line compatible with deck's “v4.5.1, v5, and v6” MapLibreOverlay note) or conservatively **4.7.1**, not the bleeding-edge 6.x tarball, unless the project accepts **`type="module"`** imports (`maplibre-gl.mjs`, as in community demos ([Simon Willison OpenFreeMap demo](https://simonwillison.net/2024/Sep/28/openfreemap/) (accessed 2026-11-28, confidence: Medium, tier: Established))).

`@deck.gl/maplibre`'s `MapLibreOverlay` (interleaved WebGL2 sharing with label ordering via `beforeId`) is **ES-module-only** (`deck.gl/docs/api-reference/maplibre/overview.md`, commit `978c5344c19a556644076ee60f913325bb4e851d`) ([MapLibreOverlay](https://deck.gl/docs/api-reference/maplibre/overview) (accessed 2026-11-28, confidence: High, tier: Primary)). The standalone UMD bundle still exports **`deck.MapboxOverlay`** / maplibre adapters (`modules/main/bundle.ts`, same commit), but the **low-friction no-build path is `deck.DeckGL` + `mapStyle`**, which uses overlaid rendering: deck's canvas on top of MapLibre, cameras synchronised ([Base maps — overlaid vs interleaved](https://deck.gl/docs/get-started/using-with-map) (accessed 2026-11-28, confidence: High, tier: Primary)). Interleaved mode is only worth the bundler cost if match arcs must sit under road labels.

### Layers for supply, demand, surge, drivers, matches

**H3HexagonLayer** props that matter for Hexfare: `getHexagon` (v4 index string), `getFillColor` / `getElevation` for demand-supply-surge encoding, `extruded` (3D surge bars vs flat choropleth), `coverage` (gap between cells), and `highPrecision` (`'auto'` by default). At uniform resolution (e.g. res-6 shard keys with all indices the same res), `highPrecision: false` avoids expensive per-cell polygon paths; pentagon adjacency is rare at city scale except near icosahedron vertices (`deck.gl/docs/api-reference/geo-layers/h3-hexagon-layer.md`, commit `978c5344c19a556644076ee60f913325bb4e851d`).

**ScatterplotLayer** fits **~10K drivers at 1–2 Hz**: deck.gl's performance guide states basic layers stay near **60 FPS up to ~1M points** on 2015 MacBook-class GPUs, with stutter risk when `data` is replaced wholesale on every tick even for thousands of rows ([Performance Optimization](https://deck.gl/docs/developer-guide/performance.md) (accessed 2026-11-28, confidence: High, tier: Primary); `deck.gl/docs/developer-guide/performance.md`, commit `978c5344c19a556644076ee60f913325bb4e851d`). For Hexfare, **`updateTriggers`** on `getPosition` / `getFillColor` plus a **stable `data` array** mutated in place (or keyed row pool) is the pattern to borrow; avoid `data: drivers.map(...)` each frame.

**ArcLayer** suits **pairwise matches** (pickup → driver or rider → driver): each match is one row with source/target coordinates; expire arcs client-side by filtering on timestamp in the feed ([ArcLayer](https://deck.gl/docs/api-reference/layers/arc-layer) (accessed 2026-11-28, confidence: High, tier: Primary)). **TripsLayer** is optimised for **pre-recorded paths with timestamps** (SF trips demo), not sparse 1 Hz GPS snaps ([TripsLayer](https://deck.gl/docs/api-reference/geo-layers/trips-layer) (accessed 2026-11-28, confidence: High, tier: Primary)); ScatterplotLayer plus optional short `PathLayer` trails is simpler for live and replay modes.

Binary attribute fast paths (shared `Float64Array` positions, `data: {length, attributes}`) matter above ~100k points; Hexfare's demo scale probably does not need them yet, but the same doc describes WebSocket-delivered binary blobs as the scaling pattern ([performance.md — binary data](https://deck.gl/docs/developer-guide/performance.md#supply-binary-blobs-to-the-data-prop) (accessed 2026-11-28, confidence: High, tier: Primary)).

### kepler.gl for live demo vs replay

**kepler.gl** is MIT-licensed (`kepler.gl/LICENSE`, commit `e1e12d9795daddd18c0f1cf031214d19ccb41e02`) and explicitly stacks MapLibre + deck.gl for exploratory geospatial analytics ([kepler.gl README](https://github.com/keplergl/kepler.gl) (accessed 2026-11-28, confidence: High, tier: Primary)). It excels at **CSV/GeoJSON ingestion, filters, and time playback on static datasets**, not at **sub-2 Hz WebSocket-driven shard aggregation** or **kill-a-shard** choreography: embedding requires React, Redux, npm bootstrap, and Node 20+ for consumers (`README.md`, same commit). **This suggests kepler.gl adds little for Hexfare's live 10-minute demo** and is optional baggage for replay unless you want a polished exploration UI for recorded traces exported as GeoJSON—still heavier than extending `web/app.js`.

### Offline and air-gapped fallback

**Protomaps** offers planet-scale **PMTiles** basemaps derived from OSM, BSD-licensed tooling, and explicit encouragement to self-host a single `.pmtiles` file on static storage ([Protomaps About](https://protomaps.com/about) (accessed 2026-11-28, confidence: High, tier: Primary); [Protomaps Docs](https://protomaps.com/docs/) (accessed 2026-11-28, confidence: High, tier: Primary)). The hosted Protomaps API requires a key; **self-hosted PMTiles does not**. MapLibre can read PMTiles via the **`pmtiles` JS library** (UMD available on unpkg, verified `pmtiles@4.3.0/dist/pmtiles.js` 2026-11-28). Hexfare can ship `web/data/metro.pmtiles` plus a toggle in `web/app.js` that swaps `mapStyle` from OpenFreeMap to a local style referencing `pmtiles://` or `http://127.0.0.1:8765/metro.pmtiles`.

**No basemap** is also valid: `deck.DeckGL` accepts `map: false` to run deck-only on a solid background ([DeckGL Scripting API](https://deck.gl/docs/api-reference/core/deckgl) (accessed 2026-11-28, confidence: High, tier: Primary))—useful when the venue Wi-Fi fails but the Python server and replay file still work.

---

## Per-source table

| Source | What it does | Idea worth borrowing | Licence / terms (verified) | Where in Hexfare |
| --- | --- | --- | --- | --- |
| deck.gl `@9.4.2` (npm pin; clone `978c5344…`) | WebGL2 layer framework; standalone `dist.min.js` | `DeckGL` + `H3HexagonLayer` + `ScatterplotLayer` + `ArcLayer`; `updateTriggers` for 1–2 Hz feeds | MIT — `deck.gl/LICENSE` | `web/index.html`, `web/app.js` |
| h3-js `@4.5.0` | JS binding to H3 v4 API | Separate script **before** deck; v4 index strings on `getHexagon` | Apache-2.0 — `h3-js/LICENSE` | `web/index.html`; cell strings in server feed |
| MapLibre GL JS `@5.6.2` UMD (or `@4.7.1`; clone `0a5b073…` documents 6.x) | Vector basemap renderer | Pair with OpenFreeMap `style.json`; avoid 6.x without ESM | BSD-3-Clause — `maplibre-gl-js/LICENSE.txt` | `web/index.html`, `NOTICE` |
| OpenFreeMap public instance | Hosted MVT styles/tiles, no key | `https://tiles.openfreemap.org/styles/positron` (or `liberty`) | MIT project; OSM ODbL data — [openfreemap.org](https://openfreemap.org/), [LICENSE.md](https://github.com/hyperknot/openfreemap/blob/main/LICENSE.md) | `web/app.js` default `mapStyle` |
| Protomaps / PMTiles | Single-file tile pyramid | Offline `metro.pmtiles` + `pmtiles` protocol | BSD tooling; ODbL OSM derivations — [protomaps.com/about](https://protomaps.com/about) | `web/data/`, offline demo path |
| OSMF tile policy | Rules for `tile.openstreetmap.org` | **Do not** use OSM raster tiles for demo load tests | OSM data ODbL; tile service is donation-funded policy — [operations.osmfoundation.org/policies/tiles/](https://operations.osmfoundation.org/policies/tiles/) | Avoid in `web/`; cite in README risk |
| CARTO Basemaps | CDN vector/raster styles | Good Carto constant integration in deck ecosystem | Free tier with **key**; attribution “© OpenStreetMap contributors, © CARTO” — [carto.com/basemaps](https://carto.com/basemaps/) | Not default (token friction) |
| Stadia Maps | Hosted tiles/APIs | Localhost key-free dev only | API key for most deployments — [docs.stadiamaps.com](https://docs.stadiamaps.com/) | Not default |
| kepler.gl (`e1e12d97…`) | React analytics shell over deck | Time playback on **exported** traces only | MIT — `kepler.gl/LICENSE` | Defer unless separate explorer tool |

---

## Recommendations

### Pinned CDN URLs (no-build `web/index.html`)

Load order matters for H3.

| Asset | Pinned URL |
| --- | --- |
| h3-js 4.5.0 UMD | `https://cdn.jsdelivr.net/npm/h3-js@4.5.0/dist/h3-js.umd.js` |
| deck.gl 9.4.2 standalone | `https://cdn.jsdelivr.net/npm/deck.gl@9.4.2/dist.min.js` |
| MapLibre GL 5.6.2 UMD + CSS | `https://cdn.jsdelivr.net/npm/maplibre-gl@5.6.2/dist/maplibre-gl.js` and `…/dist/maplibre-gl.css` |

Alternative MapLibre pin: `4.7.1` if 5.6.2 regresses on a target browser. **Do not pin `maplibre-gl@6.x` for script-tag-only pages** without moving to ESM.

Basemap default: **`mapStyle: 'https://tiles.openfreemap.org/styles/positron'`** (low visual noise for surge colouring). Attribution: ensure visible **“© OpenStreetMap contributors”** and **OpenMapTiles / OpenFreeMap** credit—MapLibre's default control covers hosted styles when using full MapLibre `Map`; with `DeckGL` + `mapStyle`, replicate attribution in a small footer in `web/index.html` to satisfy OSM [Attribution Guidelines](https://wiki.openstreetmap.org/wiki/Licence/Attribution_Guidelines) (accessed 2026-11-28, confidence: Medium, tier: Primary).

### Tile provider choice

**Primary:** OpenFreeMap public vector styles — token-free, demo-safe at stadium scale if modest viewport churn, MIT-licensed stack, aligns with deck.gl examples.

**Offline / no internet:** self-hosted **Protomaps basemap PMTiles** for the demo metro bbox, served from `web/data/` or the Python static file handler; deck layers unchanged.

**Avoid:** `tile.openstreetmap.org` raster, CARTO/Stadia unless you accept API keys in `web/index.html` or env-injected build (out of scope for no-build).

### Suggested feed message shape (WebSocket and replay)

One JSON object per tick (~1–2 Hz), shared by `server/viewer.py` (or `server/shard.py` aggregation) and `sim/trace.py` replay:

- `v` (int): schema version.
- `t` (float): simulation epoch seconds (replay clock).
- `seq` (int): monotonic sequence for drop detection.
- `cells` (array): `{ "h": "<h3 res-6 id>", "supply": n, "demand": n, "surge": float }` — drives `H3HexagonLayer`.
- `drivers` (array): `{ "id": str, "lng": float, "lat": float, "state": str }` — drives `ScatterplotLayer` (`getPosition` → `[lng, lat]`).
- `matches` (array): `{ "id": str, "from": [lng, lat], "to": [lng, lat], "t0": float }` — drives `ArcLayer`; client drops rows where `t - t0 > TTL`.

Replay files can be **NDJSON** (one frame per line) for `fetch` + `ReadableStream` parsing without a build step.

### Layer wiring in `web/app.js`

1. `H3HexagonLayer` — `extruded: true`, `getElevation` ∝ surge or imbalance, `getFillColor` from supply/demand ratio, `highPrecision: false` if all cells share res-6.
2. `ScatterplotLayer` — `radiusMinPixels`, `getFillColor` by driver state; `updateTriggers: { getPosition: seq, getFillColor: seq }`.
3. `ArcLayer` — `getSourcePosition` / `getTargetPosition` from match rows; cap count (e.g. last 200 matches) to limit overdraw.

Use `deckInstance.setProps({ layers })` with **reused layer instances** where possible instead of reconstructing all layers each tick.

### Attribution block for `NOTICE` / `ACKNOWLEDGEMENTS`

Include copyright lines for: **deck.gl (MIT)**, **MapLibre GL JS (BSD-3-Clause)**, **h3-js (Apache-2.0)**, **OpenFreeMap / OpenMapTiles / OpenStreetMap (ODbL + attribution text)**, and optionally **Protomaps / PMTiles (BSD)** if offline basemap is bundled.

---

## Risks

1. **MapLibre 6+ vs no-build:** Latest MapLibre drops UMD; pinning an older 5.x is a deliberate trade-off; security and bugfix lag vs simplicity.
2. **`data` prop churn:** Replacing the full `cells` or `drivers` array each WebSocket frame will recompute GPU buffers and can stutter below the theoretical 1M-point ceiling—especially on the demo laptop during stadium spike.
3. **OpenFreeMap public instance:** No SLA; venue Wi-Fi + single-operator tiles may lag; have PMTiles or no-basemap fallback.
4. **H3HexagonLayer extrusion + arcs:** High extrusion and many arcs increase fragment overdraw; flatten hexes or cap arc count during spike scenes.
5. **Interleaved / MapLibreOverlay:** Attractive for label ordering but forces a bundler and worker setup; scope creep from “no build”.

---

## Conflicts and Gaps

**Sources disagree on MapLibre loading:** deck.gl standalone docs still show `maplibre-gl@3.0.0` script tags ([using-standalone](https://deck.gl/docs/get-started/using-standalone) (accessed 2026-11-28)) while the MapLibre repo head is **6.20.0** without UMD (`unpkg` 404, verified 2026-11-28). **Likely difference:** MapLibre's ESM-only packaging in v6 vs deck's script-first examples lagging versions. **Using conservative pin 5.6.2 UMD** for Hexfare `web/index.html`.

**Gap:** Exact HTTP behaviour of OpenFreeMap under thousands of concurrent demo viewers was not load-tested in this research axis—only documented “no limits” marketing copy ([openfreemap.org](https://openfreemap.org/) (accessed 2026-11-28, confidence: Medium, tier: Primary)).

**Gap:** No sources found for a maintained **single-file** example combining **H3HexagonLayer + DeckGL + MapLibre 5.x** in the official deck repo (H3 appears mainly in bundled examples under `examples/website/`, not `examples/get-started/scripting/`). Hexfare will assemble from separate API docs.

**Conflict:** kepler.gl can animate time on static trip data but **does not** replace a custom WebSocket viewer for shard-fault demos; using both would duplicate deck.gl stack weight.

---

> **Conflicts noted:** MapLibre v6 packaging vs deck.gl script-tag docs (see above). **Gaps:** OpenFreeMap load at stadium scale; no upstream all-in-one H3 scripting sample.