import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rehearse import compare

HERE = Path(__file__).resolve().parent


def read_fixture(name="approved-rehearsal.json"):
    return json.loads((HERE / name).read_text())


def run_cli(path):
    return subprocess.run([sys.executable, str(HERE / "rehearse.py"), str(path)],
                          capture_output=True, text=True, check=False)


class MaintenanceRehearsal(unittest.TestCase):
    def test_approved_migration_keeps_required_flow_and_isolation(self):
        result = run_cli(HERE / "approved-rehearsal.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "pass_named_flows")
        flows = {flow["id"]: flow for flow in report["flows"]}
        moved = flows["lab-ordering"]
        self.assertEqual(moved["change"], "witness_changed")
        self.assertEqual(moved["after"]["zones"], ["lab-sales", "lab-new-relay", "lab-orders"])
        self.assertFalse(flows["lab-guest-isolation"]["after"]["reachable"])
        self.assertEqual(report["model_diff"]["dependencies"],
                         [{"id": "lab-relay-ready", "before": "down", "after": "up"}])

    def test_hold_explains_down_dependency_and_failed_isolation(self):
        result = run_cli(HERE / "hold-rehearsal.json")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["failed_invariants"], ["lab-guest-isolation", "lab-ordering"])
        flows = {flow["id"]: flow for flow in report["flows"]}
        self.assertEqual(flows["lab-guest-isolation"]["after"]["allow_rules"],
                         ["lab-unintended-guest-path"])
        blocked = flows["lab-ordering"]["after"]["blocking_evidence"]
        self.assertTrue(any(item.get("dependencies") == ["lab-relay-ready"] for item in blocked))

    def test_nontransit_zone_cannot_relay(self):
        scenario = read_fixture()
        scenario["candidate"]["zones"]["lab-new-relay"] = False
        report = compare(scenario)
        flow = next(f for f in report["flows"] if f["id"] == "lab-ordering")
        self.assertIn({"zone": "lab-new-relay", "reason": "not_a_transit_zone"},
                      flow["after"]["blocking_evidence"])

    def test_cycles_do_not_create_paths_or_hang(self):
        scenario = read_fixture()
        rules = scenario["candidate"]["rules"]
        rules.pop()
        rules.append({"id": "lab-return", "source": "lab-new-relay", "destination": "lab-sales",
                      "class": "lab-orders-api", "requires": []})
        self.assertIn("lab-ordering", compare(scenario)["failed_invariants"])

    def test_other_traffic_class_does_not_imply_access(self):
        scenario = read_fixture()
        scenario["candidate"]["rules"][1]["class"] = "lab-other-api"
        self.assertIn("lab-ordering", compare(scenario)["failed_invariants"])

    def test_unordered_equivalent_config_has_no_diff(self):
        scenario = read_fixture()
        scenario["candidate"] = copy.deepcopy(scenario["baseline"])
        scenario["candidate"]["rules"].reverse()
        self.assertEqual(compare(scenario)["model_diff"], {"zones": [], "dependencies": [], "rules": []})

    def test_unknown_dependency_is_rejected(self):
        scenario = read_fixture()
        scenario["candidate"]["rules"][0]["requires"] = ["lab-unlisted"]
        with self.assertRaisesRegex(ValueError, "unknown or repeated dependency"):
            compare(scenario)

    def test_duplicate_key_cli_has_no_partial_report(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "invalid.json"
            file.write_text('{"baseline": {}, "baseline": {}}')
            result = run_cli(file)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(result.stdout)
        self.assertIn("duplicate property", result.stderr)


if __name__ == "__main__":
    unittest.main()
