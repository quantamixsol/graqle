# Model-swap continuity (CR-020)

**Question:** when you swap the model behind GraQle, does the *evidence* an answer rests on stay the same, even though the wording changes?

The answer is measured, not asserted. This directory contains:

| File | What it does |
|---|---|
| `harness.py` | Loads recordings, voids the ones that cannot count, computes the continuity metrics, finds the continuity floor and writes a results artefact. No network. |
| `record.py` | Records **live** answers from real backends against a frozen graph snapshot. Uses the network and costs money. Never runs in CI. |
| `run_demo.py` | Prints the continuity report for a directory of recordings. |
| `make_synthetic_fixtures.py` | Regenerates the **synthetic** fixtures in `fixtures/synthetic/`. |

## Try it offline (no keys, no network)

```bash
python examples/model_swap_continuity/run_demo.py
```

Expected output (synthetic fixtures):

```
*** SYNTHETIC FIXTURES — this demonstrates the harness; it is NOT evidence ***

recordings: 18   voided: 2   surface similarity: lexical_proxy
  VOID slot-a__q1__r2__snapshot_drift.json: substrate fingerprint differs from declared snapshot on ['node_count'] (AC-4)
  VOID slot-b__q1__r2__silent_fallback.json: answered by 'synthetic:slot-d', not the declared backend (silent fallback)

backend                      activation  lessons  evidence   gate  surface
synthetic:slot-b              1.000  1.000  1.000   n/a   0.733
synthetic:slot-c              0.800  0.500  1.000   n/a   0.700
synthetic:slot-d              0.000  0.000  0.000   n/a   0.929

continuity holds down to: synthetic:slot-b   first failure: synthetic:slot-c
```

The synthetic fixtures are **made up** to exercise the harness: they show that a silent fallback and a drifted graph are rejected, and how the floor is located. They say nothing about real models.

## What is measured

For every question, each backend is compared against a reference backend, and against **itself** across repeats:

| Metric | Meaning |
|---|---|
| activation | overlap of the graph nodes activated to answer |
| lessons *(proxy)* | share of the human-marked relevant lessons that both runs **activated** as graph nodes. GraQle does not yet report which lessons an answer actually used, so this measures lesson-node activation, not use. Reported as `lesson_node_recall_proxy`. |
| evidence *(proxy)* | overlap of the activated nodes whose id or label the answer text **mentions**. There are no structured citations yet, so a passing mention counts the same as a real citation. Reported as `evidence_mention_overlap_proxy`. |
| gate | whether the governance gate outcome agrees (**n/a until the gate is wired**) |
| surface | how different the answer **text** is. This is the control: it should be high. If it is near zero, the models wrote the same text and agreement on evidence proves nothing. |

Continuity holds for a backend when, on every metric that can be measured, its agreement with the reference is at least the reference's own run-to-run agreement minus a tolerance set by the study protocol. The **floor** is the smallest backend for which that still holds. A result without a floor is incomplete.

## Rules the harness enforces

- **Silent fallback voids a recording.** If the declared backend did not actually answer (a mock, or a fallback chain that used another member), the recording does not count.
- **A changed graph voids a recording.** Every recording carries a substrate fingerprint; if it differs from the declared snapshot, the recording is void, not adjusted.
- **A backend that disagrees with itself is voided**, not scored.
- **Synthetic and live recordings are never mixed**, and a synthetic report says so at the top.
- **Unmeasurable is not zero.** A metric with no data is reported as `n/a` / `null`.

## Fixture hashes

`.gitattributes` marks these fixtures `binary`, so line-ending conversion can never change their bytes. **If a hash ever mismatches, find out why. Never resolve it by editing the expected hash**: that destroys the test.

## Running a real study

1. Freeze a graph snapshot (a JSON export) and give it an id.
2. Write a protocol file with the same fields as `fixtures/synthetic/protocol.json`: tolerance, self-consistency minimum, backends from largest to smallest, reference backend, declared snapshot, human-marked lessons per question, question-set hash, `"synthetic": false`.
3. Record at least three backends, at least two repeats each, including a small local one (see `record.py`). Report backends as anonymous slots (A, B, C, ...), not by model name.
4. `python run_demo.py --fixtures recordings/ --protocol protocol.json --out results/ --run-id <id>` writes the results JSON and a run log. Every input is referenced by hash.
