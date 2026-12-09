from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name) / "intake"
        result = self.cli("init", "--manifest", ROOT / "approved-rehearsal.json")
        self.assertEqual(result.returncode, 0, result.stderr)

    def args(self, *args):
        return [sys.executable, str(ROOT / "intake.py"), "--workspace", str(self.workspace), *map(str, args)]

    def cli(self, *args, input=None):
        return subprocess.run(self.args(*args), input=input, text=True, capture_output=True, check=False,
                              timeout=10)

    def build(self, id="lab-first", revision=0, fixture="approved-rehearsal.json"):
        return self.cli("pack", id, "--expected-revision", revision, "--fixture", ROOT / fixture).stdout

    @staticmethod
    def stop(p):
        if p.poll() is None:
            p.kill()
        p.communicate(timeout=5)

    def stream(self):
        p = subprocess.Popen(self.args("run"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop, p)
        return p

    def push(self, s, line):
        s.stdin.write(line)
        s.stdin.flush()
        ready, _, _ = select.select([s.stdout], [], [], 5)
        self.assertTrue(ready, "No receipt while the intake stream was still open")
        return json.loads(s.stdout.readline())

    def test_real_open_stream_emits_hold_then_approved(self):
        process = self.stream()
        hold = self.push(process, self.build("lab-broken", fixture="hold-rehearsal.json"))
        self.assertEqual(hold["decision"], "hold_change")
        self.assertEqual(hold["approved_revision_after"], 0)
        self.assertEqual(hold["evidence"]["failed_invariants"], ["lab-guest-isolation", "lab-ordering"])
        self.assertIsNone(process.poll())
        approved = self.push(process, self.build())
        self.assertEqual((approved["decision"], approved["approved_revision_after"]), ("approved_model", 1))
        self.assertEqual(approved["receipt_sequence"], 2)
        self.assertEqual(json.loads(self.cli("status").stdout)["receipt_count"], 2)
        self.assertEqual(json.loads(self.cli("receipt", "lab-broken").stdout)["decision"], "hold_change")

    def test_stale_state_survives_separate_cli_processes(self):
        first = self.cli("run", input=self.build())
        self.assertEqual(first.returncode, 0, first.stderr)
        stale = self.cli("run", input=self.build("lab-stale"))
        self.assertEqual(stale.returncode, 1)
        receipt = json.loads(stale.stdout)
        self.assertEqual((receipt["decision"], receipt["approved_revision_after"]), ("stale_revision", 1))

    def test_same_idempotence_key_can_recover_lost_output(self):
        line = self.build()
        self.cli("run", input=line)
        replay = json.loads(self.cli("run", input=line).stdout)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["approved_revision_after"], 1)
        self.assertEqual(json.loads(self.cli("status").stdout)["receipt_count"], 1)

    def test_cannot_change_the_pinned_contract_through_a_proposal(self):
        input = json.loads(self.build())
        input["flows"] = []
        result = self.cli("run", input=json.dumps(input) + "\n")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["decision"], "invalid_input")
        self.assertEqual(json.loads(self.cli("status").stdout)["receipt_count"], 0)

    def test_reusing_proposal_id_with_different_input_rejected(self):
        self.cli("run", input=self.build())
        result = self.cli("run", input=self.build(fixture="hold-rehearsal.json"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("different input", result.stdout)
        self.assertEqual(json.loads(self.cli("status").stdout)["approved_revision"], 1)

    def test_concurrent_writers_obey_one_revision(self):
        first, second = self.stream(), self.stream()
        one, two = self.build("lab-one"), self.build("lab-two")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [task.result(timeout=6) for task in (
                pool.submit(first.communicate, one, 5), pool.submit(second.communicate, two, 5))]
        decisions = [json.loads(out)["decision"] for out, _ in results]
        self.assertCountEqual(decisions, ["approved_model", "stale_revision"])

    def test_trusted_state_checksum_detects_accidental_corruption(self):
        state = self.workspace / "intake-state.json"
        content = json.loads(state.read_text())
        content["payload"]["approved_revision"] = 4
        state.write_text(json.dumps(content))
        result = self.cli("status")
        self.assertEqual(result.returncode, 2)
        self.assertIn("checksum mismatch", result.stderr)

    def test_invalid_lines_do_not_erase_or_prevent_later_work(self):
        result = self.cli("run", input='{"duplicate":1,"duplicate":2}\n' + self.build())
        self.assertEqual(result.returncode, 2)
        self.assertEqual([json.loads(x)["decision"] for x in result.stdout.splitlines()],
                         ["invalid_input", "approved_model"])


if __name__ == "__main__":
    unittest.main()
