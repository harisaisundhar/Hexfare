"""Conservative motor-graph import from bounded OSM XML. No implicit permissions."""

import hashlib
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from hexfare.geo.index import distance_m, validate_position
from hexfare.sim.trace import canonical
from hexfare.storage import write_json

MAX_XML_BYTES = 16 * 1024 * 1024
MAX_GRAPH_BYTES = 2 * 1024 * 1024
SPEEDS_KPH = {
    "motorway": 70,
    "motorway_link": 35,
    "trunk": 50,
    "trunk_link": 30,
    "primary": 35,
    "primary_link": 25,
    "secondary": 30,
    "secondary_link": 25,
    "tertiary": 25,
    "tertiary_link": 20,
    "unclassified": 20,
    "residential": 20,
    "living_street": 10,
    "service": 10,
}
RESTRICTIONS = {
    "no_left_turn",
    "no_right_turn",
    "no_straight_on",
    "no_u_turn",
    "only_left_turn",
    "only_right_turn",
    "only_straight_on",
}


def graph_hash(graph):
    return hashlib.sha256(
        canonical({k: v for k, v in graph.items() if k != "graph_hash"})
    ).hexdigest()


def validate_graph(graph):
    if (
        graph.get("schema_version") != 1
        or graph.get("kind") != "motor_graph"
        or graph.get("graph_hash") != graph_hash(graph)
    ):
        raise ValueError("invalid road graph schema or checksum")
    nodes = graph["nodes"]
    if not 2 <= len(nodes) <= 10_000 or not 1 <= len(graph["edges"]) <= 20_000:
        raise ValueError("road graph exceeds node/edge budget")
    identities = set()
    for identity, lat, lon, signal in nodes:
        if type(identity) is not int or identity in identities or type(signal) is not bool:
            raise ValueError("invalid road node")
        identities.add(identity)
        validate_position(lat, lon)
    for way, start, end, length, speed in graph["edges"]:
        if type(way) is not int or start not in identities or end not in identities or start == end:
            raise ValueError("invalid road edge identity")
        if not 0 < length <= 100_000 or not 0 < speed <= 40:
            raise ValueError("invalid road edge distance or speed")
    for via, source, target, kind in graph["restrictions"]:
        if (
            via not in identities
            or kind not in RESTRICTIONS
            or type(source) is not int
            or type(target) is not int
        ):
            raise ValueError("invalid turn restriction")
    if len({tuple(edge[:3]) for edge in graph["edges"]}) != len(graph["edges"]):
        raise ValueError("duplicate road edge")


def load_graph(path):
    path = Path(path)
    if path.stat().st_size > MAX_GRAPH_BYTES:
        raise ValueError("road graph exceeds 2 MiB embedding budget")
    graph = json.loads(path.read_text())
    validate_graph(graph)
    return graph


def import_osm(path, *, retain_complete_ways=False):
    path = Path(path)
    if path.stat().st_size > MAX_XML_BYTES:
        raise ValueError("OSM source exceeds 16 MiB budget")
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("OSM XML declarations/entities are unsupported")
    root = ET.fromstring(raw)
    if root.tag != "osm":
        raise ValueError("expected OSM XML")
    if root.find("remark") is not None:
        raise ValueError("OSM query reported incomplete/error output")
    receipt_path = path.with_suffix(".source.json")
    metadata = json.loads(receipt_path.read_text()) if receipt_path.exists() else None
    if metadata and metadata["sha256"] != hashlib.sha256(raw).hexdigest():
        raise ValueError("road download receipt checksum mismatch")
    bbox = metadata.get("bbox") if metadata else None
    if bbox is None and root.find("bounds") is not None:
        bounds = root.find("bounds").attrib
        bbox = [float(bounds[k]) for k in ("minlon", "minlat", "maxlon", "maxlat")]
    counts, nodes, ways, restrictions, blocked = Counter(), {}, {}, [], set()

    def tags(element):
        return {tag.attrib["k"]: tag.attrib["v"] for tag in element.findall("tag")}

    for node in root.findall("node"):
        identity = int(node.attrib["id"])
        lat, lon = float(node.attrib["lat"]), float(node.attrib["lon"])
        validate_position(lat, lon)
        node_tags = tags(node)
        # Gates/barriers/conditional node restrictions cannot silently become routable.
        if "barrier" in node_tags or any(":conditional" in key for key in node_tags):
            blocked.add(identity)
        nodes[identity] = [identity, lat, lon, node_tags.get("highway") == "traffic_signals"]
    for way in root.findall("way"):
        data = tags(way)
        kind = data.get("highway")
        if kind not in SPEEDS_KPH:
            counts["excluded_non_motor_ways"] += 1
            continue
        access = next(
            (
                data[key]
                for key in ("motorcar", "motor_vehicle", "vehicle", "access")
                if key in data
            ),
            "yes",
        )
        unsupported = any(
            key.split(":")[0]
            in {"access", "vehicle", "motor_vehicle", "motorcar", "maxspeed", "oneway"}
            and (":conditional" in key or key.endswith((":forward", ":backward")))
            for key in data
        )
        direction = data.get(
            "oneway", "yes" if data.get("junction") == "roundabout" or kind == "motorway" else "no"
        )
        if (
            access not in {"yes", "permissive", "designated"}
            or unsupported
            or direction not in {"yes", "1", "true", "-1", "no", "0", "false"}
        ):
            counts["excluded_restricted_ways"] += 1
            continue
        speed = SPEEDS_KPH[kind]
        if "maxspeed" in data:
            match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kph)?\s*", data["maxspeed"])
            if not match or float(match[1]) <= 0:
                counts["excluded_unknown_speed_ways"] += 1
                continue
            speed = min(speed, float(match[1]) * (1.609344 if match[2] == "mph" else 1))
        refs = [int(nd.attrib["ref"]) for nd in way.findall("nd")]
        ways[int(way.attrib["id"])] = refs, direction, speed / 3.6
    for relation in root.findall("relation"):
        data = tags(relation)
        if data.get("type") != "restriction":
            continue
        members = relation.findall("member")
        by_role = {
            role: [m for m in members if m.attrib.get("role") == role]
            for role in ("from", "to", "via")
        }
        kind = data.get(
            "restriction:motorcar", data.get("restriction:motor_vehicle", data.get("restriction"))
        )
        exemptions = set(data.get("except", "").split(";"))
        if exemptions & {"motorcar", "motor_vehicle", "vehicle"}:
            counts["motorcar_exempt_restrictions"] += 1
            continue
        rules = [kind] if kind in RESTRICTIONS else []
        conditional = data.get(
            "restriction:motorcar:conditional",
            data.get("restriction:motor_vehicle:conditional", data.get("restriction:conditional")),
        )
        if conditional is not None:
            candidate = conditional.split("@", 1)[0].strip()
            if conditional.count("@") == 1 and candidate in RESTRICTIONS:
                rules.append(candidate)
                counts["conservative_conditional_restrictions"] += 1
            else:
                rules = []
        supported = (
            bool(rules)
            and all(len(by_role[r]) == 1 for r in by_role)
            and by_role["via"][0].attrib["type"] == "node"
            and by_role["from"][0].attrib["type"] == by_role["to"][0].attrib["type"] == "way"
        )
        if supported:
            source = int(by_role["from"][0].attrib["ref"])
            target = int(by_role["to"][0].attrib["ref"])
            via = int(by_role["via"][0].attrib["ref"])
            supported = (
                via in nodes
                and (source not in ways or via in ways[source][0])
                and (target not in ways or via in ways[target][0])
                and not (source == target and any(rule.startswith("only_") for rule in rules))
            )
        if supported:
            restrictions.extend([via, source, target, rule] for rule in sorted(set(rules)))
            counts["supported_turn_restrictions"] += len(set(rules))
        else:
            # Excluding all referenced roads is conservative, including clipped relations.
            for member in members:
                if member.attrib["type"] == "way":
                    ways.pop(int(member.attrib["ref"]), None)
            counts["excluded_unsupported_restrictions"] += 1
    edges = []
    for identity, (refs, direction, speed) in sorted(ways.items()):
        for start, end in zip(refs, refs[1:], strict=False):
            if (
                start not in nodes
                or end not in nodes
                or start in blocked
                or end in blocked
                or start == end
            ):
                counts["excluded_missing_or_barrier_segments"] += 1
                continue
            length = distance_m(*nodes[start][1:3], *nodes[end][1:3])
            if (
                not retain_complete_ways
                and bbox is not None
                and any(
                    not (bbox[0] <= nodes[i][2] <= bbox[2] and bbox[1] <= nodes[i][1] <= bbox[3])
                    for i in (start, end)
                )
            ):
                counts["excluded_boundary_segments"] += 1
                continue
            if length <= 0:
                continue
            if direction != "-1":
                edges.append([identity, start, end, length, speed])
            if direction in {"-1", "no", "0", "false"}:
                edges.append([identity, end, start, length, speed])
    edges = sorted({tuple(edge) for edge in edges})
    used = {node for edge in edges for node in edge[1:3]}
    graph = {
        "schema_version": 1,
        "kind": "motor_graph",
        "nodes": [nodes[i] for i in sorted(used)],
        "edges": edges,
        "restrictions": sorted(r for r in restrictions if r[0] in used),
        "source": {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "attribution": "© OpenStreetMap contributors",
            "license": "ODbL-1.0",
            "license_url": "https://www.openstreetmap.org/copyright",
        },
        "import_counts": dict(counts),
        "speed_defaults_kph": SPEEDS_KPH,
        "limitations": [
            "Cropped extracts can disconnect routes.",
            "Unsupported restrictions exclude affected ways.",
            "Road-class speeds are assumptions capped by parsed posted limits; no live traffic.",
        ],
    }
    fixture = root.attrib.get("generator") == "Hexfare hand-authored fixture"
    graph["source"]["bbox"] = bbox
    if retain_complete_ways:
        graph["source"]["requested_bbox"] = bbox
        graph["source"]["bbox"] = [
            min(n[2] for n in graph["nodes"]),
            min(n[1] for n in graph["nodes"]),
            max(n[2] for n in graph["nodes"]),
            max(n[1] for n in graph["nodes"]),
        ]
        graph["limitations"].append(
            "Complete supplied ways retained beyond requested crop; bounding box is not coverage."
        )
    if fixture:
        graph["source"].update(
            attribution="Hexfare hand-authored fixture",
            license="MIT",
            license_url="https://opensource.org/license/mit",
        )
    receipt = path.with_suffix(".source.json")
    if receipt.exists():
        metadata = json.loads(receipt.read_text())
        if metadata["sha256"] != graph["source"]["sha256"]:
            raise ValueError("road download receipt checksum mismatch")
        graph["source"]["download"] = metadata
    graph["graph_hash"] = graph_hash(graph)
    validate_graph(graph)
    if len(canonical(graph)) > MAX_GRAPH_BYTES:
        raise ValueError("normalized road graph exceeds 2 MiB embedding budget")
    return graph


def fetch_osm(output, bbox, *, source="roads"):
    west, south, east, north = bbox
    validate_position(south, west)
    validate_position(north, east)
    if not 0 < east - west <= 0.03 or not 0 < north - south <= 0.03:
        raise ValueError("fetch bounds must be positive and at most .03 degrees per side")
    output = Path(output)
    if output.exists():
        raise ValueError("OSM output must be a new path")
    query = None
    if source == "roads":
        url = "https://overpass-api.de/api/interpreter"
        query = (
            f'[out:xml][timeout:25][maxsize:12582912];way["highway"]'
            f"({south},{west},{north},{east})->.roads;"
            '(.roads;rel(bw.roads)["type"="restriction"];);(._;>>;);out body;'
        )
        request = urllib.request.Request(
            url,
            data=query.encode(),
            headers={"User-Agent": "Hexfare research laboratory", "Content-Type": "text/plain"},
        )
    elif source == "map":
        url = "https://api.openstreetmap.org/api/0.6/map?bbox=" + ",".join(map(str, bbox))
        request = urllib.request.Request(url, headers={"User-Agent": "Hexfare research laboratory"})
    else:
        raise ValueError("road source must be roads or map")
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read(MAX_XML_BYTES + 1)
    if len(raw) > MAX_XML_BYTES:
        raise ValueError("OSM download exceeds 16 MiB")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".partial")
    temporary.write_bytes(raw)
    try:
        import_osm(temporary)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    receipt = {
        "url": url,
        "bbox": list(bbox),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "license": "ODbL-1.0",
        "query": query,
    }
    write_json(output.with_suffix(".source.json"), receipt)
    return receipt
