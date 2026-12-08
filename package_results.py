"""Prepare the separate results repository from sealed original execution evidence, offline."""
import argparse
from pathlib import Path
import shutil

from design import ROOT, digest, json_bytes
from verify import summarize


def build(run_dir, destination):
    if any(destination == base or base in destination.parents for base in (ROOT, run_dir)):
        raise ValueError("Use a separate destination outside both source directories.")
    summary, items = summarize(run_dir)
    if not summary["admitted"]:
        raise ValueError("No actual admissions to package")
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copytree(ROOT, destination / "protocol", ignore=shutil.ignore_patterns(".git", ".DS_Store", "__pycache__", "*.pyc"))
    shutil.copytree(run_dir, destination / "execution", ignore=shutil.ignore_patterns(".DS_Store"))
    (destination / "results.json").write_bytes(json_bytes(summary))
    import json
    (destination / "observations.jsonl").write_bytes(b"".join(
        (json.dumps(item,sort_keys=True,ensure_ascii=False)+"\n").encode() for item in items))
    (destination / "verify_results.py").write_text(
        'from pathlib import Path\nimport sys, json\nroot=Path(__file__).resolve().parent\n'
        'sys.path.insert(0,str(root/"protocol"))\nfrom verify import verify_manifest, summarize\n'
        'from design import json_bytes\nverify_manifest(root,strict=True)\n'
        'summary, rows=summarize(root/"execution")\n'
        'if json_bytes(summary)!=(root/"results.json").read_bytes(): raise ValueError("Result mismatch")\n'
        'expected=b"".join((json.dumps(r,sort_keys=True,ensure_ascii=False)+"\\n").encode() for r in rows)\n'
        'if expected!=(root/"observations.jsonl").read_bytes(): raise ValueError("Observation mismatch")\n'
        'print(json.dumps(summary,indent=2))\n')
    (destination/"README.md").write_text(
        "# RCB-1: Recursive Continuation Boundary (Execution Evidence)\n\n"
        "Sharthok Rayan Pal | SwiftAPI Labs\n\n"
        "Original execution records, the frozen instrument, per-slot observations, cell counts and registered verdicts. "
        "With the dependencies in `protocol/requirements.txt` installed, run `python3 -B verify_results.py` offline.\n\n"
        "[Original preregistration](https://github.com/theonlypal/rcb-1-preregistration/releases/tag/v1.0.0)\n")
    (destination / "CITATION.cff").write_text(
        'cff-version: 1.2.0\nmessage: "Cite the RCB-1 original execution dataset."\n'
        'title: "RCB-1: Recursive Continuation Boundary (Execution Evidence)"\ntype: dataset\n'
        'authors:\n  - family-names: Pal\n    given-names: Sharthok Rayan\n    affiliation: SwiftAPI Labs\nversion: 1.0.0\n')
    files=sorted(p for p in destination.rglob("*") if p.is_file())
    (destination/"SHA256SUMS").write_text("".join(digest(p.read_bytes())+"  "+p.relative_to(destination).as_posix()+"\n" for p in files))


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run_dir",type=Path);p.add_argument("destination",type=Path)
    args=p.parse_args()
    build(args.run_dir.resolve(),args.destination.resolve())
