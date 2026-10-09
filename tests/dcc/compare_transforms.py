"""Compare the per-DCC transform harness results.

Run each harness first (see tests/README.md), then:

    python tests/dcc/compare_transforms.py

Canonical space is shared, so for one logical case every DCC must report the
*same* canonical coordinates. This prints each DCC's canonical output next to the
physical expectation and flags cross-DCC disagreement, which is what a hand-off
between DCCs would expose.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _transform_probe as probe  # noqa: E402

# The run per DCC whose scene unit is metres, so all four are comparable.
METRE_UNIT = {"maya": "m", "blender": "m", "houdini": "m", "max": "meters"}
# Each DCC's own default scene unit, for the "as shipped" comparison.
DEFAULT_UNIT = {"maya": "cm", "blender": "m", "houdini": "m", "max": "inches"}


def load(dcc):
    path = probe.output_path(dcc)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run_for(data, unit, case):
    for run in data["runs"]:
        if run["unit"] == unit and run["case"] == case:
            return run
    return None


def main():
    data = {dcc: load(dcc) for dcc in METRE_UNIT}
    missing = [dcc for dcc, payload in data.items() if payload is None]
    if missing:
        print(f"missing results for: {', '.join(missing)}")
        print("run the harnesses listed in tests/README.md first")
        return 1

    print("=" * 78)
    print("canonical export, all DCCs authoring the same physical metres")
    print("=" * 78)
    failures = []
    for case, kwargs in probe.CASES:
        expected = probe.expected_canonical(kwargs, "Z" if case else "Z")
        print(f"\n-- {case}")
        # up axis differs per DCC, so the physical expectation is per-DCC too
        for dcc, unit in METRE_UNIT.items():
            run = run_for(data[dcc], unit, case)
            expected_for_dcc = probe.expected_canonical(
                kwargs, data[dcc]["up_axis"]
            )
            delta = probe.max_delta(
                [tuple(p) for p in run["actual_canonical"]], expected_for_dcc
            )
            status = "ok  " if delta < 1e-5 else "FAIL"
            if delta >= 1e-5:
                failures.append(f"{dcc} {case}")
            print(
                f"  [{status}] {dcc:8s} delta={delta:<12.6g} "
                f"canonical={[tuple(round(c, 4) for c in p) for p in run['actual_canonical']]}"
            )
        del expected

    print()
    print("=" * 78)
    print("cross-DCC agreement (metres scene)")
    print("=" * 78)
    print(
        "Only DCCs sharing an up axis are compared directly: the harness authors\n"
        "identical object-space numbers, which denote a *different* physical object\n"
        "in a Y-up DCC than in a Z-up one. Conversion correctness is the per-DCC\n"
        "check above; agreement below catches a DCC whose axis map is wrong.\n"
    )
    same_up_pairs = [("maya", "houdini"), ("blender", "max")]
    for left, right in same_up_pairs:
        up = data[left]["up_axis"]
        print(f"-- up axis {up}: {left} vs {right}")
        for case, _kwargs in probe.CASES:
            left_run = run_for(data[left], METRE_UNIT[left], case)
            right_run = run_for(data[right], METRE_UNIT[right], case)
            delta = probe.max_delta(
                [tuple(p) for p in left_run["actual_canonical"]],
                [tuple(p) for p in right_run["actual_canonical"]],
            )
            status = "ok  " if delta < 1e-5 else "FAIL"
            print(f"  [{status}] {case:10s} disagreement {delta:.6g}")

    print()
    print("=" * 78)
    print("each DCC's own default scene unit (what a user gets out of the box)")
    print("=" * 78)
    for dcc, unit in DEFAULT_UNIT.items():
        for case, _kwargs in probe.CASES:
            run = run_for(data[dcc], unit, case)
            if run is None:
                continue
            status = "ok  " if run["canonical_delta"] < 1e-5 else "FAIL"
            rt_status = "ok  " if run["roundtrip_delta"] < 1e-5 else "FAIL"
            print(
                f"  [{status}] {dcc:8s} {unit:8s} {case:10s} "
                f"canonical delta {run['canonical_delta']:<12.6g} "
                f"[{rt_status}] round trip {run['roundtrip_delta']:.6g}"
            )
        print()

    print()
    if failures:
        print(f"FAILED ({len(failures)}): " + "; ".join(failures))
        return 1
    print("all DCCs agree with the physical expectation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
