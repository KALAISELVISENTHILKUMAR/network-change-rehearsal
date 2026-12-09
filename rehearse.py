"""Compare explicitly named business flows in two offline directional zone models."""
import argparse
from collections import defaultdict, deque
import json
from pathlib import Path
import re
import sys

LABEL = re.compile(r"lab-[a-z][a-z0-9-]{0,39}")
MAX_INPUT = 1_000_000


def need(ok, message):
    if not ok:
        raise ValueError(message)


def shape(item, keys, where):
    need(isinstance(item, dict) and set(item) == set(keys.split()),
         f"{where}: expected fields {keys}")


def label(value, where):
    need(isinstance(value, str) and LABEL.fullmatch(value), f"{where}: use fictional lab- labels")
    return value


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, f"duplicate property: {key}")
        result[key] = value
    return result


def normalize(source, name):
    shape(source, "zones dependencies rules", name)
    zones, dependencies, rules = (source[x] for x in ("zones", "dependencies", "rules"))
    need(isinstance(zones, dict) and 2 <= len(zones) <= 100, f"{name}: requires 2–100 zones")
    for zone, transit in zones.items():
        label(zone, "zone name")
        need(type(transit) is bool, f"{zone}: transit marker must be boolean")
    need(isinstance(dependencies, dict) and len(dependencies) <= 200, f"{name}: invalid dependencies")
    for dependency, state in dependencies.items():
        label(dependency, "dependency")
        need(state in ("up", "down"), f"{dependency}: dependency state must be up or down")
    need(isinstance(rules, list) and len(rules) <= 500, f"{name}: invalid rule list")
    by_id, outgoing = {}, defaultdict(list)
    for rule in rules:
        shape(rule, "id source destination class requires", "rule")
        identifier, origin, target, traffic = (label(rule[x], x) for x in ("id", "source", "destination", "class"))
        need(identifier not in by_id, f"duplicate rule id: {identifier}")
        need(origin != target and origin in zones and target in zones, f"{identifier}: invalid zone pair")
        required = rule["requires"]
        need(isinstance(required, list), f"{identifier}: invalid depends-on list")
        required = [label(item, "rule dependency") for item in required]
        need(len(required) == len(set(required)) and set(required) <= set(dependencies),
             f"{identifier}: unknown or repeated dependency")
        clean = {**rule, "requires": sorted(required)}
        by_id[identifier] = clean
        outgoing[(origin, traffic)].append(clean)
    for items in outgoing.values():
        items.sort(key=lambda rule: (rule["destination"], rule["id"]))
    return {"zones": zones, "dependencies": dependencies, "rules": by_id, "outgoing": outgoing}


def evaluate(model, row):
    origin, target, traffic = (row[k] for k in ("source", "destination", "class"))
    reached, queue, barriers = {origin: None}, deque([origin]), []
    while queue:
        zone = queue.popleft()
        if zone == target:
            path, witnesses, pointer = [zone], [], zone
            while reached[pointer] is not None:
                prior, rule_id = reached[pointer]
                witnesses.append(rule_id)
                path.append(prior)
                pointer = prior
            return {"reachable": True, "zones": path[::-1], "allow_rules": witnesses[::-1]}
        if zone != origin and not model["zones"][zone]:
            barriers.append({"zone": zone, "reason": "not_a_transit_zone"})
            continue
        edges = model["outgoing"].get((zone, traffic), [])
        if not edges:
            barriers.append({"zone": zone, "reason": "no_directional_allow_rule_for_class"})
        for rule in edges:
            unavailable = [key for key in rule["requires"] if model["dependencies"][key] != "up"]
            next_zone = rule["destination"]
            if unavailable:
                barriers.append({"zone": zone, "rule": rule["id"], "destination": next_zone,
                                 "reason": "dependency_down", "dependencies": unavailable})
            elif next_zone not in reached:
                reached[next_zone] = (zone, rule["id"])
                queue.append(next_zone)
    return {"reachable": False, "visited_zones": sorted(reached), "blocking_evidence": barriers}


def differences(before, after):
    result = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old != new or (key in before) != (key in after):
            result.append({"id": key, "before": old, "after": new})
    return result


def compare(document):
    shape(document, "baseline candidate flows", "scenario")
    baseline = normalize(document["baseline"], "baseline")
    candidate = normalize(document["candidate"], "candidate")
    flows = document["flows"]
    need(isinstance(flows, list) and 1 <= len(flows) <= 200, "requires 1–200 named flows")
    records, seen = [], set()
    for row in flows:
        shape(row, "id source destination class expectation", "flow")
        identifier, origin, target = (label(row[name], name) for name in ("id", "source", "destination"))
        label(row["class"], "flow class")
        need(identifier not in seen, f"duplicate flow id: {identifier}")
        seen.add(identifier)
        goal = row["expectation"]
        need(goal in ("required", "isolated"), "expectation must be required or isolated")
        shared = baseline["zones"].keys() & candidate["zones"].keys()
        need(origin != target and origin in shared and target in shared,
             f"{identifier}: endpoints must exist in both snapshots")
        pre, post = evaluate(baseline, row), evaluate(candidate, row)
        if pre["reachable"] != post["reachable"]:
            change = "opened" if post["reachable"] else "lost"
        elif pre["reachable"] and (pre["zones"], pre["allow_rules"]) != (post["zones"], post["allow_rules"]):
            change = "witness_changed"
        else:
            change = "unchanged"
        expected = goal == "required"
        records.append({**row, "before": pre, "after": post, "change": change,
                        "baseline_met": pre["reachable"] == expected,
                        "candidate_met": post["reachable"] == expected})
    records.sort(key=lambda row: row["id"])
    failures = [row["id"] for row in records if not row["candidate_met"]]
    return {"decision": "hold_change" if failures else "pass_named_flows",
            "failed_invariants": failures,
            "model_diff": {key: differences(baseline[key], candidate[key])
                           for key in ("zones", "dependencies", "rules")},
            "flows": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        with args.snapshot.open("rb") as source:
            raw = source.read(MAX_INPUT + 1)
        need(len(raw) <= MAX_INPUT, "snapshot exceeds local size limit")
        report = compare(json.loads(raw, object_pairs_hook=no_duplicate_keys))
    except (OSError, ValueError) as error:
        print(f"Invalid snapshot: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(bool(report["failed_invariants"]))


if __name__ == "__main__":
    sys.exit(main())
