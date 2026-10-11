"""Run a probe inside a DCC and report what happened, without hiding anything.

    python tools/probe.py houdini tools/probes/houdini_capture.py

Why this exists. Three times in one session a probe failed and the failure was invisible. Twice
because the command that ran it filtered the output for words the exception did not contain - a
`Select-String 'PROBE|Error|Traceback'` misses `hou.OperationFailed`, and worse, misses a bare
`AttributeError` on a line whose text does not say "Error". Once because a probe that crashed
halfway looked exactly like one that finished, both being "some output and no clear verdict".

So this harness holds to three rules:

1. **Everything the host prints is shown, unfiltered.** Filtering is for reading, never for
   diagnosis: it can only remove evidence.
2. **The probe must print `PROBE-OK` as its last line.** A probe that crashes never reaches it, so
   its absence is a failure - which is what makes a silent partial run distinguishable from a
   finished one.
3. **The exit code is reported even when the output looks fine**, because a host can print a
   traceback and still exit 0.

Host binaries live in `HOSTS`, in one place, rather than pasted into every command - the same
mistake as the two fixture lists, applied to shell invocations.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

SENTINEL = "PROBE-OK"

#: Each host: the command prefix that runs a Python file inside it.
HOSTS = {
    "maya": [r"C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe"],
    "blender": [
        r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
        "-b",
        "--factory-startup",
        "--python",
    ],
    "houdini": [r"C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe"],
    "max": [r"C:\Program Files\Autodesk\3ds Max 2027\3dsmaxbatch.exe"],
}


def run(host: str, script: str, extra: list, timeout: int) -> int:
    """Run one probe, show all of it, and return an exit code for the harness."""
    if host not in HOSTS:
        print(f"unknown host {host!r}; known: {', '.join(sorted(HOSTS))}")
        return 2

    argv = HOSTS[host] + [script] + extra
    print(f"probe: {host} -> {script}")
    print(f"command: {' '.join(argv)}")
    print("-" * 72)
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, errors="replace"
        )
    except subprocess.TimeoutExpired:
        print(f"the host did not finish within {timeout}s")
        return 1

    # Everything, unfiltered, and stdout before stderr so a traceback is last.
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")
    print("-" * 72)

    finished = SENTINEL in completed.stdout or SENTINEL in completed.stderr
    print(f"exit code: {completed.returncode}")
    print(f"sentinel {SENTINEL}: {'seen' if finished else 'MISSING'}")
    if completed.returncode != 0:
        print("verdict: the host exited non-zero")
        return 1
    if not finished:
        print("verdict: the probe did not reach its last line - it crashed or returned early")
        return 1
    print("verdict: ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a probe in a DCC, showing everything.")
    parser.add_argument("host", choices=sorted(HOSTS))
    parser.add_argument("script")
    parser.add_argument("extra", nargs="*", help="passed to the host command")
    parser.add_argument("--timeout", type=int, default=900, help="seconds (default 900)")
    args = parser.parse_args()
    return run(args.host, args.script, args.extra, args.timeout)


if __name__ == "__main__":
    sys.exit(main())
