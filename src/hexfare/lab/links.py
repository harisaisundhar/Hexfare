"""Typed inspection links, independent of dispatch decisions and canonical snapshots."""


def event_links(command, effects=(), actor=None, hold_requests=None):
    requests, drivers, holds, assignments = set(), set(), set(), set()

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "request_id" and isinstance(item, str):
                    requests.add(item)
                elif key == "driver_id" and isinstance(item, str):
                    drivers.add(item)
                elif key == "hold_id" and isinstance(item, str):
                    holds.add(item)
                elif key == "assignment_id" and isinstance(item, str):
                    assignments.add(item)
                elif key == "request_ids" and isinstance(item, list):
                    requests.update(x for x in item if isinstance(x, str))
                elif key == "driver_ids" and isinstance(item, list):
                    drivers.update(x for x in item if isinstance(x, str))
                elif isinstance(item, (dict, list)):
                    collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(command)
    collect(list(effects))
    if command.get("type") == "Timer":
        data = command.get("data", {})
        if data.get("kind") == "request":
            requests.add(data["identity"])
        elif data.get("kind") == "hold":
            holds.add(data["identity"])
    for hold_id in holds:
        if (hold_requests or {}).get(hold_id):
            requests.add(hold_requests[hold_id])
    if actor is not None:
        for hold_id in holds:
            hold = actor.holds.get(hold_id)
            if hold:
                requests.add(hold.request_id)
                drivers.add(hold.driver_id)
            result = actor.hold_results.get(hold_id)
            if isinstance(result, str):
                assignments.add(result)
        for identity in tuple(drivers):
            driver = actor.drivers.get(identity)
            if driver and driver.assignment_id:
                assignments.add(driver.assignment_id)
        for identity in assignments:
            assignment = actor.assignments.get(identity)
            if assignment:
                requests.add(assignment.request_id)
                drivers.add(assignment.driver_id)
    return {"request_ids": sorted(requests), "driver_ids": sorted(drivers)}
