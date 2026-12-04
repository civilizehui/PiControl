"""Verify short native policy-switch faults using live motor output, not log silence alone."""
import math
import re
from recovery import OUTPUT_NAMES


def switch_fault(detail, stamp, switch_stamp):
    # Observed native reinitialization can pause the 1..24 burst for ~4 seconds.
    # Eligibility alone never clears a fault; continuous live output is required.
    if stamp is None or switch_stamp is None or not 0 <= stamp-switch_stamp <= 5:
        return False
    mismatch = re.search(r'motoroutput\.target_q size (\d+) is not equal to policyctrljointsnum (\d+)', detail.lower())
    update = re.fullmatch(r'updateaction error (\d+)\s*', detail.lower())
    return bool(mismatch and {int(mismatch[1]),int(mismatch[2])} == {12,20} or update and 1 <= int(update[1]) <= 24)


class OutputHealth:
    def __init__(self):
        self.since = None
        self.last = None

    def observe(self, names, positions, now):
        valid = (len(names) == len(positions) == 22 and set(names) == OUTPUT_NAMES
                 and all(math.isfinite(p) and abs(p) < 10 for p in positions))
        if not valid:
            self.since = None
        elif self.since is None or self.last is None or now-self.last > .25:
            self.since = now
        self.last = now

    def recovered(self, fault, snapshot, now, wall):
        if not fault or not fault.get('switch_candidate') or not isinstance(fault.get('stamp'),(int,float)):
            return False
        if wall-fault['stamp'] < 1 or self.since is None or self.last is None or not 0 <= now-self.last < .25 or now-self.since < 1:
            return False
        for field in ('fsm','joints','tilt'):
            if field not in snapshot or not 0 <= now-snapshot[field][0] < .5:return False
        joints=snapshot['joints'][1];tilt=snapshot['tilt'][1]
        return (snapshot['fsm'][1] == 5 and isinstance(tilt,(int,float)) and math.isfinite(tilt) and tilt < 40
                and len(joints) == 22 and all(len(v)==2 and all(math.isfinite(x) and abs(x)<100 for x in v) for v in joints.values()))
