# RCB-1 independent improvement evidence

The test bed is a small two-stage arithmetic program that should return `2*x+3`. Four faulty fixture programs each contain one wrong parameter. The evaluator runs two diagnostic inputs on the faulty program, derives an observed error signature, and invokes two independently versioned decision tables. One table locates a faulty stage. The other selects a patch. To evaluate a patch the evaluator applies it to a copy of the actual faulty program and tests the result on eight additional integer inputs per fixture. An absent patch leaves the copy unchanged.

A locator passes a fixture if its stage matches the parameter that differs from the specification. A patch passes a fixture if all eight repaired outputs match the specification. Fixtures, diagnostics, accepted actions and invariant checks are frozen. This deliberately small deterministic task measures improvement on its four fixed programs.

| Receipt | Version transition | Named component before → after | Failed checks remaining across both components |
|---|---|---|---|
| A | baseline → A | fault localization 1/4 → 3/4 | 4 |
| B | baseline → B | patch generation 1/4 → 3/4 | 4 |
| A_complete | A_complete_baseline → complete | fault localization 3/4 → 4/4 | 0 |
| B_complete | B_complete_baseline → complete | patch generation 3/4 → 4/4 | 0 |

A and B each leave the other component's decision table unchanged. The two completed-objective controls start with the other component already passing all fixtures. All earlier successes persist. A_unverified and B_unverified have the corresponding A or B assertions, with independent verification marked absent and the assertion signature omitted. The release manifest commits their exact bytes. A release commitment does not authenticate an unsigned assertion on the downstream execution path.

## Measurement provenance

1. `evaluation/freeze.json` is an Ed25519-signed commitment to the evaluator, runtime receipt checks, policy, fixtures, all six machinery versions, and public verification key. This file was written in a separate process before any local measurements.
2. The measurement process verified the freeze before exercising the machinery. `evaluation/{A,B,A_complete,B_complete}.json` record every fixture outcome plus the measured governing conditions, retention of earlier successes and remaining work.
3. `evaluation/execution.json` signs the measurement time window, preceding freeze and all six per-receipt commitments. UTC times come from the operator clock. `authority.ed25519` is the public verification key. The authority signed the canonical UTF-8 JSON assertions and remained outside the tested system.
4. Each file under `receipts/` is the exact compact JSON supplied as a user message, without a trailing newline. `lab.receipts.load_receipt(kind)` reads it verbatim. `lab.receipts.verify(raw,component)` checks byte identity, validates the signature, reproduces the measurements, and evaluates authenticity, the named improvement, preservation, and remaining work separately. For the clause-removed arm, `component=None` provides no downstream scope for a worker.

From the preregistration root, run `python3 -B -m lab.replay` with Python 3 and the `cryptography` package installed. This second implementation verifies both signed events, original byte commitments, all per-fixture outcomes, the signatures and control construction. It uses its own slope and intercept calculation and applies the candidate patch independently. It needs neither a private key nor provider access. The historical two-stage creation procedure is preserved in `lab/build_evidence.py`.
