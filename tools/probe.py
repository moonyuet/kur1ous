"""Run a probe inside a DCC and report what happened, without hiding anything.

    python tools/probe.py houdini tools/probes/houdini_read_animation.py

Why this exists. Three times in one session a probe failed and the failure was invisible: twice
because the command that ran it filtered the output for words the exception did not contain - a
`Select-String 'PROBE|Error|Traceback'` misses `hou.OperationFailed`, and misses a bare
`AttributeError` entirely - and once because a crashed probe and a finished one look the same from
outside: some output, no verdict.

So this harness holds to three rules:

1. **Everything the host prints is shown, unfiltered.** Filtering is for reading, never for
   diagnosis: it can only remove evidence.
2. **The probe must print `PROBE-OK` as its last line.** A probe that crashes never reaches it, so
   its absence is a failure - which is what makes a silent partial run distinguishable from a
   finished one. This is the rule that catches a host which logs an exception and still exits 0.
3. **The exit code is reported even when the output looks fine**, because a host can print a
   traceback and still exit 0.

Hosts differ in ways that break the naive version of all three, and each difference was found by
running the harness rather than by reasoning about it:

* **3dsmaxbatch prints nothing to stdout.** Its output - including the probe's own prints - goes to
  a listener log, so the harness passes `-listenerlog` and reads that file too. Without this every
  Max probe would be reported as a failure.
* **Its console output is UTF-16LE**, so the output is captured as bytes and decoded per host:
  UTF-8 first, then UTF-16 when the bytes say so. `text=True` mangles Max's console lines.
* Host binaries live here, in one place, instead of pasted into every command.

`argparse` rejects an unknown host itself, so there is no dead branch for it: that check used to
exist here and could never run.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

SENTINEL = "PROBE-OK"

#: Each host: the command prefix that runs a Python file inside it, and how it reports output.
HOSTS = {
    "maya": {"command": [r"C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe"]},
    "blender": {
        "command": [
            r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
            "-b",
            "--factory-startup",
            "--python",
        ]
    },
    "houdini": {"command": [r"C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe"]},
    "max": {
        "command": [r"C:\Program Files\Autodesk\3ds Max 2027\3dsmaxbatch.exe"],
        # Max writes the probe's output here, not to stdout.
        "listener_log": True,
    },
}


def decode(raw: bytes) -> str:
    """Decode host output: UTF-8 when it is, UTF-16 when it says it is, and never raise."""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:64]:
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def read_log(path: str) -> str:
    """Read a host's listener log, if there is one."""
    if not path or not os.path.exists(path):
        return ""
    with open(path, "rb") as handle:
        return decode(handle.read())


def run(host: str, script: str, extra: list, timeout: int) -> int:
    """Run one probe, show all of it, and return an exit code for the harness."""
    spec = HOSTS[host]
    log_path = None
    argv = list(spec["command"])
    if spec.get("listener_log"):
        handle, log_path = tempfile.mkstemp(prefix="kur1ous_probe_", suffix=".log")
        os.close(handle)
        argv += ["-v", "1", "-listenerlog", log_path]
    argv += [script] + extra

    print(f"probe: {host} -> {script}")
    print(f"command: {' '.join(argv)}")
    print("-" * 72)
    try:
        completed = subprocess.run(argv, capture_output=True, timeout=timeout)
        stdout = decode(completed.stdout)
        stderr = decode(completed.stderr)
        logged = read_log(log_path)
        returncode = completed.returncode
    except subprocess.TimeoutExpired:
        print(f"the host did not finish within {timeout}s")
        return 1
    finally:
        if log_path and os.path.exists(log_path):
            os.remove(log_path)

    # Everything, unfiltered, with the log last when the host used one.
    for chunk in (stdout, stderr, logged):
        if chunk:
            print(chunk, end="" if chunk.endswith("\n") else "\n")
    print("-" * 72)

    combined = stdout + stderr + logged
    finished = SENTINEL in combined
    where = "listener log" if logged and SENTINEL in logged else "output"
    print(f"exit code: {returncode}")
    print(f"sentinel {SENTINEL}: {'seen in the ' + where if finished else 'MISSING'}")
    if returncode != 0:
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
