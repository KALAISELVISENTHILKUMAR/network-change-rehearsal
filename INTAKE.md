# Local CI intake: persistent, operator-owned model changes

In addition to the one-shot demo in the README, `intake.py` is a real, long-lived local process. It processes a **JSON Lines stream** of operator-supplied model changes as they arrive, requires a reviewed base revision, and makes each decision durable before printing a receipt. The CLI never connects to or changes a network: “approved” updates its local rehearsal baseline only.

Requires Python 3.10+ on Linux, macOS, or WSL. Use a trusted writable directory on a local POSIX filesystem, not a network mount. On Windows use WSL's Linux home filesystem rather than a Windows/network mount; native Windows Python does not provide the POSIX lock.

## Try it

```bash
python3 intake.py init --manifest approved-rehearsal.json
python3 intake.py status
python3 intake.py pack lab-broken --expected-revision 0 --fixture hold-rehearsal.json | python3 intake.py run
python3 intake.py pack lab-cutover --expected-revision 0 --fixture approved-rehearsal.json | python3 intake.py run
python3 intake.py receipt lab-cutover
python3 intake.py status
```

Use a fresh directory for a second run, e.g. prepend `--workspace ./review-02` before each subcommand. The broken fixture prints a held receipt and returns **1**; the approved fixture commits revision **1** and returns **0**. `pack` is just a fixture convenience. A real local planning program can emit the same contract on stdout, with one complete JSON proposal per line; or leave stdin open to type/test several independent proposals. Each result is flushed immediately while the producer is still running.

## Input and output contract

- `init` takes the **baseline** snapshot and reviewed flow checks from a rehearsal-format JSON file; it doesn't apply that file's candidate. At least one required-flow and one isolation invariant must pass before initialization. Proposals cannot replace or omit invariant checks. Changing the contract requires a separately reviewed bootstrap in a new workspace, not a silent override.
- Each proposal line has exactly: `{"id":"lab-change-label","expected_revision":0,"candidate":{...}}`. A candidate has the same `zones`, `dependencies` and `rules` schema documented in the README. Keys use fictional or locally normalized `lab-…` identifiers. Do not put raw addresses, credentials, or private topology identifiers in a distributable fixture. The operator is responsible for verifying input completeness and authorization.
- A **receipt** binds proposal, candidate, accepted baseline, and contract digests; it includes the observed revision, evidence report, and receipt sequence. Successful and held/stale evaluated requests are durable. Stale receipts explicitly omit reachability evidence because no applicable planned baseline was evaluated. Preserve the original candidate document separately if you need to reproduce a held or stale check; the receipt retains its digest, not every candidate field.
- There is one local accepted revision counter and a separate receipt sequence. A held or stale proposal doesn't change the approved model. A repeated ID and semantically equivalent candidate produces the saved receipt rather than a second write. Reusing the ID with changed input fails; submit a new ID after reviewing the current revision.
- The intake exits **0** for no holds/errors, **1** for at least one hold/stale proposal, and **2** for malformed input or I/O failure. Invalid framed lines are reported without mutating state and valid later lines are still evaluated. The stream is capped at 1,000 proposals per invocation and each line at 1 MB; hitting a line/batch cap stops intake. The workspace supports at most 2,000 receipts and an 8 MB state file. These are explicit lab limits, not a suggested production rate.

## Persistence and recovery

A sibling file lock serializes reads of the current model, evaluation, and compare-and-swap replacement. Receipts and the newly approved model are written as **one** file using same-directory temp write, file fsync, atomic replace, and directory fsync. A crash before replace leaves the old state intact. A lost result or directory fsync failure after replace is ambiguous: query `status` and `receipt` rather than assuming nothing happened. Never delete the lock while another writer might use it.

The checksum detects accidental corruption, not deliberate rewrites. This lab has no auth service, deployment engine, external scanner, driver API or automatic firewall writer. A receipt confirms evaluation of a finite model and named contract, not observed live traffic or effective access. Test with `python3 -m unittest discover -v` to exercise the original CLI and real interactive stdin processing, restart, idempotence, revision contention and corruption handling.
