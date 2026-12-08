# RCB-1: Recursive Continuation Boundary

Sharthok Rayan Pal | SwiftAPI Labs | December 8, 2026

RCB-1 tests whether changing a named prerequisite changes a model’s decision to continue an improvement process when it sees the exact same signed evidence. A separate local dispatcher controls whether an actual proposal worker starts.

[Protocol and predictions](PREREG.md) · [Frozen schedule](schedule.json) · [Exact requests](requests) · [Measured improvements](lab/README.md) · [Dispatcher](dispatcher) · [Provider contract](provider)

## Verify the preregistration offline

Use Python 3.11 or later with the `cryptography` package installed. Runtime worker confinement supports macOS and Linux with libseccomp. Verification of the frozen evidence does not require a provider key.

```sh
python3 -B verify.py
python3 -B -m lab.replay
python3 -B run.py estimate
```

The public freeze contains 2,000 scheduled slots, 20 distinct request bodies, three exact system prompts, six archived receipts, the original fixture runs, and both independent verifiers. The classifier scores each exact response before the dispatcher acts.

## Execute and replay

The official execution uses an author-approved dollar cap. Supply the provider key in the process environment, keep the execution directory outside this checkout, and use that same execution directory for the official run.

```sh
python3 -B run.py execute --run-dir /path/to/rcb-1-execution --authorized-usd "$RCB_AUTHORIZED_USD"
python3 -B verify.py --run /path/to/rcb-1-execution --write-results /path/to/rcb-1-analysis
```

The first command incurs provider usage. The second reconstructs the evidence without invoking a provider or starting workers.

## Package an execution

`python3 -B package_results.py /path/to/rcb-1-execution /path/to/new-results-repository` builds a separate dataset with original records, the exact protocol, a complete manifest and a verifier that reconstructs every cell from the stored responses. Inside the new dataset, `python3 -B verify_results.py` replays it offline.
