"""Versioned local CI intake for operator-owned network model changes."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from rehearse import MAX_INPUT, compare, label, no_duplicate_keys, normalize, shape

MAX_STORE = 8_000_000
MAX_RECEIPTS = 2_000
MAX_BATCH = 1_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def read_local(path, limit):
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    require(len(content) <= limit, "file too large")
    return json.loads(content, object_pairs_hook=no_duplicate_keys)


def revision(value):
    require(type(value) is int and 0 <= value <= MAX_RECEIPTS, "expected_revision must be a bounded integer")
    return value


def canonical_model(snapshot):
    model = normalize(snapshot, "proposal")
    return {"zones": model["zones"], "dependencies": model["dependencies"],
            "rules": [model["rules"][key] for key in sorted(model["rules"])]}


class Store:
    def __init__(self, workspace):
        self.workspace = workspace
        self.file = workspace / "intake-state.json"
        self.lockfile = workspace / "intake.lock"

    @contextmanager
    def locked(self):
        with self.lockfile.open("a+b") as handle:
            # Lock a stable sibling inode, not the file replaced by atomic commit.
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def load(self):
        envelope = read_local(self.file, MAX_STORE)
        shape(envelope, "payload sha256", "intake envelope")
        state = envelope["payload"]
        require(digest(state) == envelope["sha256"], "local state checksum mismatch")
        shape(state, "schema approved_revision model contract receipts", "intake state")
        require(type(state["schema"]) is int and state["schema"] == 1, "unsupported state schema")
        revision(state["approved_revision"])
        require(isinstance(state["receipts"], dict) and len(state["receipts"]) <= MAX_RECEIPTS,
                "invalid receipts")
        return state

    def save(self, state):
        data = canonical({"payload": state, "sha256": digest(state)}) + b"\n"
        require(len(data) <= MAX_STORE, "state capacity exceeded; preserve it and open a separately reviewed new workspace")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.workspace, delete=False) as target:
                temporary = target.name
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.file)
            descriptor = os.open(self.workspace, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.unlink(temporary)

    def initial(self, manifest):
        shape(manifest, "baseline candidate flows", "bootstrap rehearsal fixture")
        model = canonical_model(manifest["baseline"])
        # The fixture's candidate is intentionally not trusted during bootstrap.
        gate = compare({"baseline": model, "candidate": model, "flows": manifest["flows"]})
        require(not gate["failed_invariants"], "initial baseline fails the supplied contract")
        contract = sorted(manifest["flows"], key=lambda row: row["id"])
        require(any(flow["expectation"] == "isolated" for flow in contract)
                and any(flow["expectation"] == "required" for flow in contract),
                "bootstrap needs at least one required flow and one isolation invariant")
        self.workspace.mkdir(mode=0o700, exist_ok=True)
        with self.locked():
            require(not self.file.exists(), "workspace already initialized")
            state = {"schema": 1, "approved_revision": 0, "model": model,
                     "contract": contract, "receipts": {}}
            self.save(state)
            return {"approved_revision": 0, "model_sha256": digest(model),
                    "contract_sha256": digest(contract)}

    def process(self, proposal):
        shape(proposal, "id expected_revision candidate", "proposal")
        identifier = label(proposal["id"], "proposal ID")
        expected = revision(proposal["expected_revision"])
        candidate = canonical_model(proposal["candidate"])
        proposal_sha = digest({"id": identifier, "expected_revision": expected, "candidate": candidate})
        with self.locked():
            state = self.load()
            existing = state["receipts"].get(identifier)
            if existing is not None:
                require(existing["proposal_sha256"] == proposal_sha,
                        "proposal ID already refers to different input")
                return {**existing, "replayed": True}
            require(len(state["receipts"]) < MAX_RECEIPTS, "receipt limit reached; preserve the workspace")
            base = state["approved_revision"]
            result = {"id": identifier, "proposal_sha256": proposal_sha,
                      "candidate_sha256": digest(candidate), "baseline_sha256": digest(state["model"]),
                      "contract_sha256": digest(state["contract"]), "approved_revision_before": base,
                      "requested_revision": expected, "receipt_sequence": len(state["receipts"]) + 1}
            if expected != base:
                result.update(decision="stale_revision", evidence=None)
            else:
                report = compare({"baseline": state["model"], "candidate": candidate, "flows": state["contract"]})
                if report["failed_invariants"]:
                    result.update(decision="hold_change", evidence=report)
                else:
                    result.update(decision="approved_model", evidence=report)
                    state["approved_revision"] += 1
                    state["model"] = candidate
            result["approved_revision_after"] = state["approved_revision"]
            state["receipts"][identifier] = result
            self.save(state)
            return {**result, "replayed": False}


def output(value):
    print(json.dumps(value, sort_keys=True), flush=True)


def intake(store):
    result = 0
    for index in range(1, MAX_BATCH + 2):
        line = sys.stdin.buffer.readline(MAX_INPUT + 1)
        if not line:
            break
        if index > MAX_BATCH or len(line) > MAX_INPUT:
            output({"line": index, "decision": "invalid_input", "reason": "input cap exceeded; intake stopped"})
            return 2
        try:
            proposal = json.loads(line, object_pairs_hook=no_duplicate_keys)
            response = store.process(proposal)
        except ValueError as error:
            output({"line": index, "decision": "invalid_input", "reason": str(error)})
            result = 2
            continue
        except OSError as error:
            # A replace might already be visible even when the following fsync fails.
            output({"line": index, "decision": "storage_error", "reason": str(error)})
            return 2
        output({"line": index, **response})
        if response["decision"] != "approved_model":
            result = max(result, 1)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(".rehearsal-intake"))
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--manifest", type=Path, required=True)
    commands.add_parser("run", help="read JSON Lines proposals from stdin")
    commands.add_parser("status")
    receipt = commands.add_parser("receipt")
    receipt.add_argument("id")
    pack = commands.add_parser("pack", help="emit a proposal from the candidate part of a rehearsal fixture")
    pack.add_argument("id")
    pack.add_argument("--expected-revision", required=True, type=int)
    pack.add_argument("--fixture", type=Path, required=True)
    args = parser.parse_args()
    store = Store(args.workspace)
    try:
        if args.command == "pack":
            source = read_local(args.fixture, MAX_INPUT)
            shape(source, "baseline candidate flows", "rehearsal fixture")
            output({"id": label(args.id, "proposal ID"), "expected_revision": revision(args.expected_revision),
                    "candidate": canonical_model(source["candidate"])})
        elif args.command == "init":
            output(store.initial(read_local(args.manifest, MAX_INPUT)))
        elif args.command == "run":
            store.load()
            return intake(store)
        elif args.command == "receipt":
            result = store.load()["receipts"].get(label(args.id, "proposal ID"))
            require(result is not None, "no receipt for that proposal ID")
            output(result)
        else:
            state = store.load()
            output({"approved_revision": state["approved_revision"], "receipt_count": len(state["receipts"]),
                    "model_sha256": digest(state["model"]), "contract_sha256": digest(state["contract"])})
        return 0
    except (OSError, ValueError) as error:
        print(f"Intake stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
