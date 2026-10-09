"""Cross-DCC hand-off check: does geometry exported by one DCC import correctly
into another?

A source DCC authors a known physical object, exports it, and records its own
world positions in metres. Every other DCC imports that file and records what it
read back. Both sides are then converted into **canonical space** (each with its
own up axis), so a Y-up destination and a Z-up source are directly comparable —
this is the hand-off the format family exists to guarantee.

Protocol, driven by environment variables so it works identically in all four
applications (see tests/README.md for the full command list):

    $env:KUR1OUS_HANDOFF_DIR  = "D:\\kur1ous\\tmp\\handoff"
    $env:KUR1OUS_HANDOFF_MODE = "export"     # run all four harnesses
    $env:KUR1OUS_HANDOFF_MODE = "import"     # run all four harnesses again
    python tests/dcc/compare_handoff.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _transform_probe as probe  # noqa: E402

DCCS = ("maya", "blender", "houdini", "max")


def load(directory, dcc, kind):
    path = os.path.join(directory, f"{dcc}_{kind}.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def canonical(up_axis, positions):
    """World positions in a DCC's axes -> canonical Y-up metres."""
    matrix = probe.to_canonical(up_axis)
    return [probe.apply(matrix, tuple(position)) for position in positions]


def main():
    directory = os.environ.get("KUR1OUS_HANDOFF_DIR") or os.path.join(
        tempfile.gettempdir(), "kur1ous_handoff"
    )
    print(f"hand-off directory: {directory}\n")

    sources = {dcc: load(directory, dcc, "src") for dcc in DCCS}
    imports = {dcc: load(directory, dcc, "imported") for dcc in DCCS}
    missing = [dcc for dcc in DCCS if sources[dcc] is None or imports[dcc] is None]
    if missing:
        print("missing results for: " + ", ".join(missing))
        print("run the export phase and then the import phase in every DCC")
        return 1

    cases = [case for case, _ in probe.CASES]
    failures = []

    print("worst canonical-space disagreement per source -> destination (metres)")
    print("  source \\ dest  " + "".join(f"{dcc:>11s}" for dcc in DCCS))
    for source in DCCS:
        row = f"  {source:<14s}"
        for destination in DCCS:
            if source == destination:
                row += f"{'--':>11s}"
                continue
            worst = 0.0
            for case in cases:
                source_run = sources[source]["cases"].get(case)
                imported_run = imports[destination]["cases"].get(f"{source}_{case}")
                if source_run is None or imported_run is None:
                    worst = float("inf")
                    break
                left = canonical(sources[source]["up_axis"], source_run["world_metres"])
                right = canonical(
                    imports[destination]["up_axis"], imported_run["world_metres"]
                )
                worst = max(worst, probe.max_delta(left, right))
            row += f"{worst:>11.3g}"
            if worst >= 1e-4:
                failures.append(f"{source}->{destination}")
        print(row)

    print("\nper-case detail for any disagreement (canonical metres)")
    for source in DCCS:
        for destination in DCCS:
            if source == destination:
                continue
            for case in cases:
                source_run = sources[source]["cases"].get(case)
                imported_run = imports[destination]["cases"].get(f"{source}_{case}")
                if source_run is None or imported_run is None:
                    continue
                left = canonical(sources[source]["up_axis"], source_run["world_metres"])
                right = canonical(
                    imports[destination]["up_axis"], imported_run["world_metres"]
                )
                delta = probe.max_delta(left, right)
                if delta >= 1e-4:
                    print(f"  [FAIL] {source}->{destination} {case}: delta {delta:.6g}")
                    print(f"         {source:8s} {probe.round_positions(left)}")
                    print(f"         {destination:8s} {probe.round_positions(right)}")

    print()
    if failures:
        print(f"FAILED pairs ({len(failures)}): " + "; ".join(failures))
        return 1
    print("all DCC-to-DCC hand-offs agree in canonical space")
    return 0


if __name__ == "__main__":
    sys.exit(main())
