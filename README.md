# Network Change Rehearsal

**Online verification:** [GitHub Actions](https://github.com/KALAISELVISENTHILKUMAR/network-change-rehearsal/actions/runs/48584854884) compares reviewed model decisions without contacting a network. It runs on trusted pushes to `main`; it does not deploy a production service.

Review a proposed maintenance change **offline**, before it reaches a real network. Compare baseline and candidate fictional zone models, rehearse named business flows, and block changes that would lose a required flow or break an isolation constraint.

## Operational local intake

The newer `intake.py` command receives bounded JSON Lines proposals from an actual local producer, evaluates a pinned set of invariants, and saves each decision with a versioned approved model. See [Local CI intake](INTAKE.md) for the live stdin workflow. This never deploys a network change.

## Run the demos

Python 3.10 or newer, standard library only. Use `py -3` on Windows if needed.

```bash
python3 -m unittest discover -v
python3 rehearse.py approved-rehearsal.json
python3 rehearse.py hold-rehearsal.json
```

The approved rehearsal replaces the sales-to-orders relay while preserving a path to orders and keeping guests isolated from administration. The hold rehearsal records both a lost orders path (its replacement relay readiness dependency is down) and a broken guest isolation invariant. Each fixture has only fictional `lab-…` zone and service-class labels.

| Exit | Meaning |
| --- | --- |
| 0 | All **declared** candidate invariants passed. |
| 1 | Hold: at least one declared candidate invariant failed. |
| 2 | Invalid or unreadable local snapshot. |

## Read the evidence

- `model_diff` states what changed in zones, dependencies and allow rules, independent of file order.
- `flows` shows baseline and candidate verdicts, whether each meets the expected invariant and if its representative path opened, disappeared, or changed.
- For a reachable flow, `allow_rules` follows one deterministic shortest witness. An unreachable flow shows visited zones and observed barriers such as a down dependency or lack of directional rules. The barriers help diagnosis; they are not a mathematically minimal blocking set.
- `failed_invariants` lists the exact checks that block the change. An existing baseline failure is visible separately. It is possible for a candidate remediation to pass by correcting it.

## Synthetic model

A snapshot contains named zones with explicit transit booleans, dependency readiness states, and directed allow rules for exact traffic classes. A hop is eligible only when every dependency named by its rule is up. A zone may start or end a path, but only a transit zone may forward it. Matching never infers reverse access or cross-class flows; absence of an eligible route denies the modeled request. A flow must appear in the scenario's explicitly reviewed contract and have endpoints present in both snapshots.

This is **not** a real reachability or firewall simulator. It does not model NAT, dynamic routing, cloud policies, stateful connections, physical topology, or timing. It does not discover targets, scan or contact any hosts, generate traffic, or apply changes. Coverage is limited to the model and the named inputs. For real change control use independently verified inputs, peer review, and actual control-plane checks.

AI-assisted portfolio lab. A useful extension is adding a symmetric isolation policy as two independent named tests, then explaining why one successful direction doesn't certify the reverse.
