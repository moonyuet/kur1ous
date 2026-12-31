# Build + deploy scripts

Build the kur1ous wheel once and install it — plus the host UI plugin — into every compatible DCC.

| Script | Platform |
|---|---|
| `build_wheel.ps1` | Windows (PowerShell 7+) |
| `build_wheel.sh` | macOS / Linux (bash) |

Covered DCCs: **Maya, Blender, Houdini** and **3ds Max** (Windows only).
**Nuke is deliberately excluded** — it consumes `.krs*` through ReadGeo/WriteGeo nodes
and has no Python package of ours to install.

## What a run does

1. **build** — `maturin build --release -o dist`, using the first interpreter that can
   `import maturin` (`-PythonExe`/`--python`, `$KUR1OUS_PYTHON`, `.venv`, `PATH`, then
   `mayapy`).
2. **discover** — installed interpreters, newest of each family by default; every
   version with `-AllVersions`/`--all-versions`.
3. **gate** — skip interpreters older than the wheel's floor, read from
   `requires-python` in `pyproject.toml`. The wheel is `cp311-abi3`, so Python >= 3.11.
4. **install** — `<interpreter> -m pip install --force-reinstall --no-deps <wheel>`.
   Blender is the exception (see below).
5. **plugin** — copy the host's installable UI entry point from `plugins/`: a Blender
   add-on file, a Maya plug-in file, a Houdini shelf, or a 3ds Max MacroScript file.
   Host plugin directories are discovered from the host itself (Maya's
   `MAYA_PLUG_IN_PATH`, Houdini's `HOUDINI_USER_PREF_DIR`, 3ds Max's user
   `usermacros`, Blender's user `addons`). A dry run shows the planned destination
   where it can be known without launching the host; a failure to install the
   plugin is a deploy failure.
6. **verify** — import kur1ous inside each DCC and print **where it loaded from**, so a
   stale install cannot pass silently.

Exit codes: `0` everything requested succeeded, `1` at least one DCC failed, `2`
usage/setup error (nothing was installed).

## Usage

```powershell
# Windows
.\scripts\build_wheel.ps1                          # build + deploy to all four
.\scripts\build_wheel.ps1 -DryRun                   # show the plan, change nothing
.\scripts\build_wheel.ps1 -BuildOnly                # just produce the wheel
.\scripts\build_wheel.ps1 -SkipBuild -Dcc maya,hou  # re-install an existing wheel
.\scripts\build_wheel.ps1 -AllVersions              # every installed version
```

```bash
# macOS / Linux
./scripts/build_wheel.sh                            # build + deploy
./scripts/build_wheel.sh --dry-run
./scripts/build_wheel.sh --build-only
./scripts/build_wheel.sh --skip-build --dcc maya,hou
./scripts/build_wheel.sh --all-versions
```

| PowerShell | bash | meaning |
|---|---|---|
| `-Dcc a,b` | `--dcc a,b` | subset of `maya,blender,hou` (+ `max` on Windows) |
| `-AllVersions` | `--all-versions` | every installed version, not just the newest |
| `-SkipBuild` | `--skip-build` | reuse an existing wheel |
| `-Wheel <path>` | `--wheel <path>` | explicit wheel (implies skip-build) |
| `-BuildOnly` | `--build-only` | build and stop; touch no DCC |
| `-DryRun` | `--dry-run` | print the plan, change nothing |
| `-NoVerify` | `--no-verify` | install but skip the import check |
| `-RepoRoot`, `-DistDir` | `--repo-root`, `--dist-dir` | override locations |
| `-PythonExe` | `--python` | interpreter used to run maturin |
| `$env:KUR1OUS_PYTHON` | `$KUR1OUS_PYTHON` | interpreter used to run maturin when the flag is not passed |

## Where the wheel ends up in each DCC

| DCC | Interpreter | Install target |
|---|---|---|
| Maya | `<install>/bin/mayapy` | that interpreter's `pip` (its user site when the program directory is not writable) |
| Houdini | `<install>/bin/hython` | same |
| 3ds Max (Windows only) | `<install>/Python/python.exe` | same |
| Blender | `blender` + its bundled `python` | `<user scripts>/addons/modules` (no admin needed) |

### What actually ships

The wheel contains only `kur1ous/**` — the package modules plus the Houdini HDA
asset. `tests/`, `scripts/` and the installable UI entry points under `plugins/`
are never packaged; `build_wheel` copies the relevant plugin file into each DCC
after installing the wheel. See [`plugins/README.md`](../plugins/README.md) for
the manual installation paths and what the plugin exposes.

Local HDA history under `python/kur1ous/dcc/backup/` is excluded via
`[tool.maturin] exclude` in `pyproject.toml` (and ignored by git), because
everything under `python-source` is otherwise packaged and would be copied into
every DCC by this script. The exclude pattern is written as a filesystem path
relative to the project root (`python/kur1ous/...`); matching by wheel-archive
path also works but maturin warns that it is deprecated. Re-installing with
`--force-reinstall` removes files that were dropped from the wheel, so a stale
DCC tree is cleaned up by re-running the script.

`-AllVersions` on a typical Windows box finds e.g. Maya 2027 (3.13) and 2025 (3.11),
3ds Max 2027 (3.13) and 2026 (3.11), Houdini 22.0.429 (3.13), Blender 5.2 and 5.1
(3.13) — all above the 3.11 floor. Versions whose interpreter is missing from an
install (partial installs) are simply not found.

## Blender specifics (verified on 5.2)

Blender's bundled Python is isolated from the user `site-packages` (so a plain
`pip install` is invisible to it) and its own `site-packages` normally lives under
`Program Files`, which needs admin rights. Blender *does* put its per-user
`scripts/addons/modules` directory on `sys.path` for add-ons, so the script installs
there:

```
%APPDATA%\Blender Foundation\Blender\<version>\scripts\addons\modules
```

Verified end-to-end: a plain headless Blender then imports the package from that
directory with **no launch flags and no elevation**:

```
installed into C:\Users\Kayla\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\modules
verify: ok
loaded: C:\Users\Kayla\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\modules\kur1ous\__init__.py (v0.1.1)
```

If a plain run still fails, the script retries with `--python-use-system-env` (which
picks up the user-site copy that the Maya/Houdini/Max installs also refresh) and
reports that flag as required rather than claiming success.

## What has been verified

* `build_wheel.ps1`: **full end-to-end run on this machine** — Maya 2027, Blender 5.2,
  Houdini 22.0.429 and 3ds Max 2027 all installed and verified with their load paths
  reported; the four host UI plugins were copied to their user plugin directories after
  the wheel (Maya 2027 plug-ins, Blender add-ons, Houdini toolbar, Max usermacros);
  `-DryRun` and `-AllVersions` plans; Blender's modules strategy; marker parsing against
  paths containing spaces.
* `build_wheel.sh`: **`bash -n` clean, ShellCheck 0 findings (`-s bash -S info`), and
  its logic exercised through `--dry-run` plus the `KUR1OUS_*` interpreter overrides**
  — discovery, version labels, the Python floor gate, the plan output and the summary
  table — along with `--help` and the exit-2 path for an unknown option. It has **not**
  run on a real macOS/Linux host, so the interpreter globs below are best-effort: check
  them there with `--dry-run` first. Version labels are derived from the interpreter
  path (`maya2027`, `Houdini22.0.429` / `hfs22.0.429`, the bundled Python's `5.2`)
  so a vendor layout change cannot silently pick an older install. `BLENDER_USER_SCRIPTS`
  is treated as the user *scripts* directory, so the install target is
  `<BLENDER_USER_SCRIPTS>/addons/modules`. Known cosmetic gap: one install reachable
  twice (e.g. `blender` on `PATH` *and* through a glob) shows as two identical rows;
  installing twice is harmless. Locations searched:
  * Maya: `/Applications/Autodesk/maya*/Maya.app/Contents/bin/mayapy` (macOS),
    `/usr/autodesk/maya*/bin/mayapy`, `/opt/autodesk/maya*/bin/mayapy` (Linux)
  * Houdini: `$HFS/bin/hython`, `/Applications/Houdini/Houdini*/…/Resources/bin/hython`
    (macOS), `/opt/hfs*/bin/hython` (Linux)
  * Blender: `/Applications/Blender.app/Contents/MacOS/Blender` (macOS),
    `blender` on `PATH` / `/opt/blender*/blender` (Linux)
  * 3ds Max: not applicable (Windows-only) and reported as such.

### Prerequisite: maturin

The build step needs `maturin` on some interpreter:

```powershell
mayapy -m pip install maturin        # or: python -m pip install maturin
```

## Traps this script is designed around

* **DCCs load the installed copy, not your checkout.** Editing `python/kur1ous` does
  nothing inside Maya/Blender/Houdini/3ds Max until the wheel is rebuilt and installed.
  Always read the `loaded:` line in the verification output; if it points at
  `<repo>\python`, something (usually `PYTHONPATH`) is shadowing the install.
* **The wheel is abi3 (`cp311`)**, so one build serves Python 3.11, 3.12 and 3.13 DCCs —
  but not DCCs on Python 3.10 or older (Maya 2024 and earlier, for example). Those are
  skipped with a printed reason rather than failing the run.
* **3ds Max's `python.exe` prints a `PYTHONPATH` notice** before any output, and Blender
  exits 0 even when the import raises. Both are why verification parses explicit marker
  lines instead of relying on the first line or the exit code.
* **Installing with `--target`** (Blender) does not replace existing files, so the
  script removes only the previous `kur1ous*` entries inside that one directory before
  installing. Nothing outside the install target is ever deleted.

## Windows file icons

`register_file_icons.ps1` registers every `.krs*` extension (all 20, including the later
`.krspt`, `.krsvol`, `.krstx` and `.krsref` members and the `kur1ous-optics` `.krsgrant` and
`.krskeystore` files) under `HKCU:\Software\Classes`, points each
ProgID at `icons\kur1ous_logo.ico`, broadcasts the shell-association change and refreshes the
Explorer icon cache. No administrator rights are needed. If PowerShell's execution policy blocks a
plain invocation, run it through the policy bypass:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register_file_icons.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register_file_icons.ps1 -Unregister
```
