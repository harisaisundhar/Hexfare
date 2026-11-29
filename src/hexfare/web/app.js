const $ = id => document.getElementById(id);
const namespace = "http://www.w3.org/2000/svg";
let state = null, selected = null, frames = [], frameIndex = 0, playing = true;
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
  $("fleet").textContent = frame.drivers.length;
  $("idle").textContent = frame.drivers.filter(eligible).length;
  $("active").textContent = active.length;
  $("matched").textContent = frame.requests.filter(r => r.status === "committed").length;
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
  $("assignments").replaceChildren(...active.map(a => {
    const driver = byDriver.get(a.driver_id), request = byRequest.get(a.request_id);
    if (!driver || !request) return svg("g", {});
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
  frameIndex = Math.min(frames.length-1, Math.max(0,index));
  $("seek").value = frameIndex; $("frame-number").textContent = `${frameIndex+1} / ${frames.length}`;
  render(frames[frameIndex]);
}
async function start() {
  const config = await (await fetch("/config.json")).json();
  if(config.replay) {
    const artifact = await (await fetch("/artifact.json")).json();
    frames = artifact.frames;
    $("connection").textContent = "RECORDED REPLAY";
    $("run").textContent = `Seed ${artifact.scenario.seed} · ${artifact.trace_hash.slice(0,16)}`;
    $("transport").hidden=false; $("seek").max=frames.length-1;
    $("seek").oninput = e => seek(Number(e.target.value));
    $("step").onclick = () => { playing=false; $("play").textContent="Play"; seek(frameIndex+1); };
    $("play").onclick = () => { playing=!playing; $("play").textContent=playing?"Pause":"Play"; };
    seek(0);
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
