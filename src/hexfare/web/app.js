const $ = id => document.getElementById(id);
const namespace = "http://www.w3.org/2000/svg";
let state = null, selected = null, frames = [], frameIndex = 0, playing = true;
let roadGraph = null;
function routeLine(points) {return points.map(([lat,lon],i) => `${i ? "L" : "M"}${point(lat,lon).join(",")}`).join(" ");}
const extent = { west: -74.01, east: -73.96, south: 40.72, north: 40.79 };
function point(lat, lon) {
  return [(lon - extent.west) / (extent.east - extent.west) * 920,
    620 - (lat - extent.south) / (extent.north - extent.south) * 620];
}
function svg(tag, attrs) {
  const element = document.createElementNS(namespace, tag);
  Object.entries(attrs).forEach(([key, value]) => element.setAttribute(key, value));
  return element;
}
function details() {
  $("details").replaceChildren();
  const driver = state?.drivers.find(d => d.driver_id === selected);
  if (!driver) return;
  $("selection-title").textContent = driver.driver_id;
  $("selection-copy").textContent = driver.assignment_id ? "Assignment retained until completion or cancellation."
    : driver.hold_id ? "A live offer holds this driver." : "Eligible when online and location is fresh.";
  const values = { Session: driver.session, "Location seq": driver.seq,
    Connectivity: driver.online ? "online" : "offline", Latitude: driver.lat.toFixed(5),
    Longitude: driver.lon.toFixed(5), Hold: driver.hold_id || "—", Assignment: driver.assignment_id || "—" };
  const journey = state.journeys?.find(j => j.driver_id === selected);
  if (journey) values["Trip phase"] = journey.phase;
  for (const [key, value] of Object.entries(values)) {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = key; dd.textContent = value; $("details").append(dt, dd);
  }
}
function render(frame) {
  state = frame;
  const eligible = d => d.online && !d.hold_id && !d.assignment_id &&
    (frame.observed_us ?? frame.time_us) - d.seen_us <= (frame.freshness_us ?? 5000000);
  const byDriver = new Map(frame.drivers.map(d => [d.driver_id, d]));
  const byRequest = new Map(frame.requests.map(r => [r.request_id, r]));
  const active = frame.assignments.filter(a => a.status === "active");
  $("fleet").textContent = frame.stats?.drivers ?? frame.drivers.length;
  $("idle").textContent = frame.stats?.idle ?? frame.drivers.filter(eligible).length;
  $("active").textContent = frame.stats?.active ?? active.length;
  $("matched").textContent = frame.stats?.committed ?? frame.requests.filter(r => r.status === "committed").length;
  $("price").textContent = `${(frame.multiplier ?? 1).toFixed(2)}×`;
  $("cells").replaceChildren(...($("show-cells").checked ? (frame.cells ?? []) : []).map(cell => {
    return svg("polygon", {points: cell.boundary.map(([lat,lon]) => point(lat,lon).join(",")).join(" "), class:"cell"});
  }));
  const seconds = Math.floor(frame.time_us / 1e6);
  $("clock").textContent = `${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,"0")}`;
  $("drivers").replaceChildren(...frame.drivers.map(driver => {
    const [cx, cy] = point(driver.lat, driver.lon);
    const mode = driver.assignment_id ? "assigned" : driver.hold_id ? "held" : "available";
    const circle = svg("circle", {cx, cy, r: selected === driver.driver_id ? 6 : 4,
      class: `driver ${mode}${selected === driver.driver_id ? " selected" : ""}`,
      opacity: driver.assignment_id || driver.hold_id || eligible(driver) ? 1 : .3,
      tabindex: "0", role: "button",
      "aria-label": `Inspect driver ${driver.driver_id}`});
    const choose = () => { selected = driver.driver_id; render(state); };
    circle.addEventListener("click", choose);
    circle.addEventListener("keydown", e => { if(e.key === "Enter" || e.key === " ") choose(); });
    return circle;
  }));
  $("requests").replaceChildren(...frame.requests.filter(r => !["cancelled","no_supply","deadline_exceeded"].includes(r.status)).slice(-150).map(r => {
    const [cx, cy] = point(r.lat, r.lon);
    return svg("circle", {cx, cy, r: 2, class:"rider", opacity: .6});
  }));
  const journeys = new Map((frame.journeys ?? []).map(j => [j.assignment_id,j]));
  $("assignments").replaceChildren(...active.map(a => {
    const driver = byDriver.get(a.driver_id), request = byRequest.get(a.request_id);
    if (!driver || !request) return svg("g", {});
    const journey = journeys.get(a.assignment_id);
    if (journey) {
      const group = svg("g", {});
      const [x,y] = point(driver.lat,driver.lon);
      const [px,py] = point(journey.pickup_lat,journey.pickup_lon);
      const [dx,dy] = point(journey.dropoff_lat,journey.dropoff_lon);
      if (journey.phase === "pickup") group.append(svg("path", {d:journey.pickup_geometry ? routeLine(journey.pickup_geometry) : `M${x},${y} L${px},${py}`,class:"route-pickup"}));
      group.append(svg("path", {d:journey.occupied_geometry ? routeLine(journey.occupied_geometry) : journey.phase === "pickup" ? `M${px},${py} L${dx},${dy}` : `M${x},${y} L${dx},${dy}`,class:"route-occupied"}));
      group.append(svg("circle", {cx:dx,cy:dy,r:3,class:"destination"}));
      return group;
    }
    const [x1,y1] = point(driver.lat,driver.lon), [x2,y2] = point(request.lat,request.lon);
    return svg("path", {d:`M${x1},${y1} Q${(x1+x2)/2-20},${(y1+y2)/2-20} ${x2},${y2}`,class:"arc"});
  }));
  $("decisions").replaceChildren(...frame.requests.slice(-10).reverse().map(r => {
    const row = document.createElement("div"); row.className="decision";
    const identity = document.createElement("span"), status = document.createElement("span");
    identity.textContent = r.request_id; status.textContent = r.status.replaceAll("_"," ");
    status.className = r.status; row.append(identity,status); return row;
  }));
  details();
}
function seek(index) {
  if (!frames.length) return;
  frameIndex = Math.min(frames.length-1, Math.max(0,index));
  $("seek").value = frameIndex; $("frame-number").textContent = `${frameIndex+1} / ${frames.length}`;
  render(frames[frameIndex]);
}
function fitExtent() {
  let west=Infinity,east=-Infinity,south=Infinity,north=-Infinity;
  for (const [,lat,lon] of roadGraph?.nodes ?? []) {
    west=Math.min(west,lon);east=Math.max(east,lon);south=Math.min(south,lat);north=Math.max(north,lat);
  }
  for (const frame of frames) {
    const points = [...frame.drivers,...frame.requests];
    for (const j of frame.journeys ?? []) points.push({lat:j.dropoff_lat,lon:j.dropoff_lon});
    for (const p of points) {
      west=Math.min(west,p.lon);east=Math.max(east,p.lon);south=Math.min(south,p.lat);north=Math.max(north,p.lat);
    }
  }
  if (!Number.isFinite(west)) return;
  const dx=Math.max(.01,east-west)*.08,dy=Math.max(.01,north-south)*.08;
  Object.assign(extent,{west:west-dx,east:east+dx,south:south-dy,north:north+dy});
}
let loading = 0;
async function loadReplay(identity) {
  const token = ++loading;
  const response = await fetch(`/artifact.json${identity ? `?run=${encodeURIComponent(identity)}` : ""}`);
  if (!response.ok) throw new Error("Run evidence could not be validated");
  const artifact = await response.json();
  if (token !== loading) return;
  frames = artifact.frames;
  roadGraph=artifact.routing?.graph ?? null;
  if (!frames?.length) throw new Error("Run has no recorded viewer frames");
  fitExtent();
  const roadNodes=new Map((roadGraph?.nodes ?? []).map(([id,lat,lon]) => [id,[lat,lon]]));
  const seen=new Set();
  $("roads").replaceChildren(...(roadGraph?.edges ?? []).filter(([,a,b]) => {
    const key=[Math.min(a,b),Math.max(a,b)].join(":"); if(seen.has(key))return false;seen.add(key);return true;
  }).slice(0,5000).map(([,a,b]) => svg("path",{d:routeLine([roadNodes.get(a),roadNodes.get(b)]),class:"road"})));
  $("travel-model").textContent=roadGraph ? "Directed road network · modeled travel times" : "Straight-line position proxy";
  $("road-attribution").hidden=!roadGraph;
  if(roadGraph) {
    $("road-attribution").textContent=`${roadGraph.source.attribution} · ${roadGraph.source.license}`;
    $("road-attribution").href=roadGraph.source.license==="ODbL-1.0" ? "https://www.openstreetmap.org/copyright" : "https://opensource.org/license/mit";
  }
  const historical = Boolean(artifact.dataset?.dataset_hash);
  $("data-note").textContent="";
  if (historical && !$("research").hidden) {
    const counts=artifact.dataset.counts;
    $("data-note").textContent=`Selected window: ${counts.retained} trips retained from ${counts.rows_scanned} rows; ${(counts.invalid_trip ?? 0)+(counts.invalid_timestamp ?? 0)} invalid. ` +
      (artifact.dataset.source.download ? "Ordered API prefix; this is not a complete-window sample." : "Imported local CSV; see source receipt for selection details.");
  }
  if (roadGraph && !$("research").hidden) {
    $("data-note").textContent += ` Road coverage: ${artifact.metrics.outcomes.route_unavailable ?? 0} / ${artifact.metrics.demand} potential occupied trips unavailable. No distance-proxy fallback.`;
  }
  $("connection").textContent = historical ? "HISTORICAL DEMAND · MODELED FLEET" : "SYNTHETIC REPLAY";
  $("run").textContent = `Seed ${artifact.scenario.seed} · ${artifact.config.policy} · ${artifact.scenario.surge ? "surge sensitivity" : "fixed price"} · ${artifact.trace_hash.slice(0,16)}`;
  $("map-title").textContent = historical ? "NYC · historical demand" : "NYC · synthetic demand";
  $("model-note").textContent = roadGraph ? `Road paths · slowdown ${artifact.routing_model.profile.slowdown.toFixed(2)} · occupied ${artifact.scenario.occupied_time} time · view ≤32 vehicles · no live traffic` : "Straight-line movement · sampled frames · shows up to 500 drivers / recent requests";
  $("transport").hidden=false; $("seek").max=frames.length-1;
  seek(0);
}
function researchReport(report) {
  $("research").hidden=false;
  $("study-status").textContent = `${report.completed_runs} / ${report.planned_runs} arms complete · ${report.status}`;
  $("arm-cards").replaceChildren(...report.arms.map(arm => {
    const result=report.aggregates?.[arm] ?? {}, card=document.createElement("div"); card.className="arm-card";
    const label=document.createElement("h2"), value=document.createElement("strong"), copy=document.createElement("p");
    label.textContent=arm; value.textContent=result.pooled_commit_fraction == null ? "—" : `${(100*result.pooled_commit_fraction).toFixed(1)}%`;
    copy.textContent=`${result.committed ?? 0} / ${result.potential_demand ?? 0} potential requests committed · ${result.replicates ?? 0} replicates`;
    const track=document.createElement("div"), fill=document.createElement("div");track.className="commit-track";fill.className="commit-fill";
    fill.style.width=`${100*(result.pooled_commit_fraction ?? 0)}%`;track.append(fill);
    card.append(label,value,copy,track);return card;
  }));
  $("assumptions").replaceChildren(...report.assumptions.map(text => {const item=document.createElement("li");item.textContent=text;return item;}));
}
async function start() {
  const config = await (await fetch("/config.json")).json();
  if(config.replay) {
    if (config.study) {
      researchReport(await (await fetch("/report.json")).json());
      $("run-picker").hidden=false;
      for (const run of config.runs) {
        const option=document.createElement("option");option.value=run.id;option.textContent=run.label;$("run-select").append(option);
      }
      $("run-select").onchange=async event => {try {await loadReplay(event.target.value);} catch(error) {$("connection").textContent=error.message;}};
    }
    await loadReplay(config.runs?.[0]?.id);
    $("show-cells").onchange=() => render(state);
    $("seek").oninput = e => seek(Number(e.target.value));
    $("step").onclick = () => { playing=false; $("play").textContent="Play"; seek(frameIndex+1); };
    $("play").onclick = () => { playing=!playing; $("play").textContent=playing?"Pause":"Play"; };
    setInterval(() => { if(playing) seek((frameIndex+1)%frames.length); },500);
    return;
  }
  const connect = () => {
    const socket = new WebSocket(config.websocket);
    socket.onmessage = e => {
      const frame=JSON.parse(e.data);
      if(frame.type === "Hello") {
        $("connection").textContent="LIVE · LOCAL AUTHORITY";
        $("run").textContent=`Run ${frame.run_id.slice(0,12)}`;
        socket.send(JSON.stringify({type:"Subscribe",run_id:frame.run_id}));
      } else if(frame.type === "Snapshot") render(frame.data);
    };
    socket.onclose = () => { $("connection").textContent="DISCONNECTED · reconnecting"; setTimeout(connect,2000); };
    socket.onerror = () => socket.close();
  };
  connect();
}
start().catch(error => { $("connection").textContent=`Unable to load: ${error.message}`; });
