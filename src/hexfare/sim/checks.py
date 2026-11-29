from collections import Counter

from hexfare.core.dispatch import Dispatcher


class Violation(AssertionError):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code


def check(actor: Dispatcher) -> None:
    active = [a for a in actor.assignments.values() if a.status == "active"]
    for driver, count in Counter(a.driver_id for a in active).items():
        if count > 1:
            raise Violation("NO_DOUBLE_BOOK", driver)
    for request, count in Counter(a.request_id for a in actor.assignments.values()).items():
        if count > 1:
            raise Violation("NO_DOUBLE_MATCH", request)
    expected = set()
    for driver in actor.drivers.values():
        if driver.hold_id and driver.assignment_id:
            raise Violation("EXCLUSIVE_OBLIGATION", driver.driver_id)
        if driver.hold_id:
            hold = actor.holds.get(driver.hold_id)
            if hold is None or hold.driver_id != driver.driver_id:
                raise Violation("HOLD_LINK", driver.driver_id)
        if driver.assignment_id:
            assignment = actor.assignments.get(driver.assignment_id)
            if not assignment or assignment.status != "active":
                raise Violation("ASSIGNMENT_LINK", driver.driver_id)
        if driver.online and not driver.hold_id and not driver.assignment_id:
            expected.add(driver.driver_id)
    if expected != set(actor.index.positions):
        raise Violation("INDEX_MEMBERSHIP", "eligible drivers differ from index")
    for hold in actor.holds.values():
        if actor.requests[hold.request_id].hold_id != hold.hold_id:
            raise Violation("REQUEST_HOLD_LINK", hold.request_id)
    for assignment in active:
        if actor.drivers[assignment.driver_id].assignment_id != assignment.assignment_id:
            raise Violation("ACTIVE_OBLIGATION", assignment.assignment_id)
