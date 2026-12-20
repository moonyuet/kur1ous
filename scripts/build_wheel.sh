#!/usr/bin/env bash
#
# Build the kur1ous abi3 wheel and install it into every compatible DCC.
#
# DCCs covered: Maya, Blender and Houdini. 3ds Max is Windows-only and is
# reported as not applicable (use scripts/build_wheel.ps1 there). Nuke is
# deliberately NOT covered: it consumes .krs* through ReadGeo/WriteGeo nodes and
# has no Python package of ours to install.
#
# Steps: build (maturin) -> discover interpreters -> gate on Python >= the wheel's
# requires-python -> pip install -> install the host UI plugin -> verify the import
# inside the DCC. Plugins live in plugins/ (Blender add-on, Maya plug-in, Houdini
# shelf); 3ds Max is Windows-only and handled by build_wheel.ps1.
#
# Exit codes: 0 everything requested succeeded, 1 at least one DCC failed,
#             2 usage/setup error (nothing was installed).
#
# Written for bash 3.2 (the version macOS ships): no associative arrays, no
# ${var,,}, no mapfile.

set -euo pipefail

PROG=$(basename "$0")

# --------------------------------------------------------------------------- #
# output helpers
# --------------------------------------------------------------------------- #
if [ -t 1 ]; then
    C_RESET=$'\033[0m'; C_HEAD=$'\033[36m'; C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'
else
    C_RESET=; C_HEAD=; C_OK=; C_WARN=; C_ERR=
fi

step()  { printf '\n%s== %s%s\n' "$C_HEAD" "$1" "$C_RESET"; }
info()  { printf '   %s\n' "$1"; }
warn()  { printf '   %s! %s%s\n' "$C_WARN" "$1" "$C_RESET"; }
err()   { printf '   %sx %s%s\n' "$C_ERR" "$1" "$C_RESET"; }
die()   { err "$1"; exit "${2:-2}"; }

usage() {
    cat <<EOF
$PROG - build the kur1ous wheel and install it into Maya, Blender and Houdini

Usage: $PROG [options]

  --dcc <list>        comma-separated: maya,blender,hou,max (aliases: houdini, 3ds)
                      default: all of them (max reports not applicable on macOS/Linux)
  --all-versions      install into every installed version, not just the newest
  --skip-build        reuse the newest existing wheel in the dist directory
  --wheel <path>      explicit wheel to install (implies --skip-build)
  --build-only        build the wheel and stop; touch no DCC
  --dry-run           print the plan; change nothing
  --no-verify         install but skip the import check
  --repo-root <path>  repository root (default: parent of this script)
  --dist-dir <path>   where maturin writes the wheel (default: <repo>/dist)
  --python <path>     interpreter used to run maturin
  -h, --help          this message

Environment overrides for interpreter discovery:
  KUR1OUS_PYTHON    interpreter for maturin (same as --python)
  KUR1OUS_MAYAPY    explicit mayapy path
  KUR1OUS_HYTHON    explicit hython path
  KUR1OUS_BLENDER   explicit blender executable path

Interpreter locations searched (best-effort; verify with --dry-run on your box):
  Maya     /Applications/Autodesk/maya*/Maya.app/Contents/bin/mayapy        (macOS)
           /usr/autodesk/maya*/bin/mayapy, /opt/autodesk/maya*/bin/mayapy   (Linux)
  Houdini  \$HFS/bin/hython
           /Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/*/Resources/bin/hython (macOS)
           /opt/hfs*/bin/hython, /usr/local/hfs*/bin/hython                 (Linux)
  Blender  /Applications/Blender.app/Contents/MacOS/Blender                 (macOS)
           blender on PATH, /opt/blender*/blender, \$HOME/blender*/blender    (Linux)
  3ds Max  not applicable (Windows-only; use build_wheel.ps1)
EOF
}

# --------------------------------------------------------------------------- #
# small utilities (bash 3.2 safe)
# --------------------------------------------------------------------------- #
# Zero-padded sort key from any name: "3ds Max 2027" -> 2027.0000.0000.0000
version_key() {
    local name="$1" nums
    nums=$(printf '%s' "$name" | grep -oE '[0-9]+(\.[0-9]+)*' | tail -n 1 || true)
    [ -n "$nums" ] || nums=0
    local a b c d
    IFS=. read -r a b c d _ <<EOF2
$nums
EOF2
    printf '%04d.%04d.%04d.%04d' "${a:-0}" "${b:-0}" "${c:-0}" "${d:-0}"
}

# version_ge A B  -> true when A >= B (dotted numeric)
version_ge() {
    local a1 a2 b1 b2
    IFS=. read -r a1 a2 _ <<EOF2
$1
EOF2
    IFS=. read -r b1 b2 _ <<EOF2
$2
EOF2
    if [ "${a1:-0}" -gt "${b1:-0}" ]; then return 0; fi
    if [ "${a1:-0}" -eq "${b1:-0}" ] && [ "${a2:-0}" -ge "${b2:-0}" ]; then return 0; fi
    return 1
}

# Marker-parsed python version of an interpreter, e.g. "3.13" (empty when unknown).
# A marker line is used because 3ds Max prints a PYTHONPATH notice and Blender
# prints its own startup output.
python_version() {
    local interp="$1" out
    [ -x "$interp" ] || return 0
    out=$("$interp" -c 'import sys;print("KUR1OUSPY %d.%d" % sys.version_info[:2])' 2>&1 || true)
    printf '%s\n' "$out" | awk '/^KUR1OUSPY /{v=substr($0,11)} END{if(v!="")print v}'
}

# Read "KUR1OUSPATH <p>" / "KUR1OUSVER <v>" markers from stdin -> "path|version"
parse_markers() {
    awk '/^KUR1OUSPATH /{p=substr($0,13)} /^KUR1OUSVER /{v=substr($0,12)} END{if(p!="")printf "%s|%s",p,v}'
}

# --------------------------------------------------------------------------- #
# options
# --------------------------------------------------------------------------- #
DCC_ARG=""
ALL_VERSIONS=0
SKIP_BUILD=0
BUILD_ONLY=0
DRY_RUN=0
NO_VERIFY=0
WHEEL=""
REPO_ROOT=""
DIST_DIR=""
PYTHON_ARG=""

while [ $# -gt 0 ]; do
    case "$1" in
        --dcc)          DCC_ARG="${2:-}"; shift 2 ;;
        --all-versions) ALL_VERSIONS=1; shift ;;
        --skip-build)   SKIP_BUILD=1; shift ;;
        --wheel)        WHEEL="${2:-}"; shift 2 ;;
        --build-only)   BUILD_ONLY=1; shift ;;
        --dry-run)      DRY_RUN=1; shift ;;
        --no-verify)    NO_VERIFY=1; shift ;;
        --repo-root)    REPO_ROOT="${2:-}"; shift 2 ;;
        --dist-dir)     DIST_DIR="${2:-}"; shift 2 ;;
        --python)       PYTHON_ARG="${2:-}"; shift 2 ;;
        -h|--help)      usage; exit 0 ;;
        *)              usage >&2; die "unknown option: $1" ;;
    esac
done

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
[ -n "$REPO_ROOT" ] || REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
[ -n "$DIST_DIR" ] || DIST_DIR="$REPO_ROOT/dist"
[ -n "$PYTHON_ARG" ] || PYTHON_ARG="${KUR1OUS_PYTHON:-}"

[ -f "$REPO_ROOT/pyproject.toml" ] || die "not a kur1ous checkout: $REPO_ROOT (no pyproject.toml)"

# Which families?
WANT_MAYA=0; WANT_BLENDER=0; WANT_HOU=0; WANT_MAX=0
if [ -z "$DCC_ARG" ]; then
    WANT_MAYA=1; WANT_BLENDER=1; WANT_HOU=1; WANT_MAX=1
else
    IFS=, read -r -a _families <<EOF2
$DCC_ARG
EOF2
    for _f in "${_families[@]}"; do
        _f=$(printf '%s' "$_f" | tr -d '[:space:]')
        case "$(printf '%s' "$_f" | tr '[:upper:]' '[:lower:]')" in
            maya)              WANT_MAYA=1 ;;
            blender)           WANT_BLENDER=1 ;;
            hou|houdini)       WANT_HOU=1 ;;
            max|3dsmax|3ds)    WANT_MAX=1 ;;
            *)                 usage >&2; die "unknown --dcc '$_f' (expected: maya, blender, hou, max)" ;;
        esac
    done
fi

# Python floor from pyproject (the wheel is cp311-abi3 by default).
MIN_PYTHON=$(grep -E 'requires-python[[:space:]]*=[[:space:]]*">=[[:space:]]*[0-9]+\.[0-9]+' "$REPO_ROOT/pyproject.toml" 2>/dev/null \
    | head -n 1 | sed -E 's/.*>=[[:space:]]*([0-9]+\.[0-9]+).*/\1/' || true)
[ -n "$MIN_PYTHON" ] || MIN_PYTHON="3.11"

printf '%s%s%s\n' "$C_OK" "kur1ous build + deploy (macOS/Linux)" "$C_RESET"
info "repo      : $REPO_ROOT"
info "dist      : $DIST_DIR"
info "families  : $( [ "$WANT_MAYA" = 1 ] && printf 'maya '; [ "$WANT_BLENDER" = 1 ] && printf 'blender '; [ "$WANT_HOU" = 1 ] && printf 'hou '; [ "$WANT_MAX" = 1 ] && printf 'max ')"
info "min python: $MIN_PYTHON (wheel is cp311-abi3 unless pyproject says otherwise)"
[ "$DRY_RUN" = 1 ] && warn "DRY RUN - nothing will be built, installed or changed"

# --------------------------------------------------------------------------- #
# 1. build
# --------------------------------------------------------------------------- #
[ -n "$WHEEL" ] && SKIP_BUILD=1

resolve_build_python() {
    local candidates="$1" exe
    # Candidates are newline-separated (a path may contain spaces); read one per line.
    while IFS= read -r exe; do
        [ -n "$exe" ] || continue
        if printf '%s' "$exe" | grep -q '/'; then
            [ -x "$exe" ] || continue
        else
            exe=$(command -v "$exe" 2>/dev/null || true)
            [ -n "$exe" ] || continue
        fi
        if "$exe" -c 'import maturin' >/dev/null 2>&1; then
            printf '%s' "$exe"
            return 0
        fi
    done <<EOF2
$candidates
EOF2
    return 1
}

BUILD_PY_CANDIDATES="$PYTHON_ARG
$REPO_ROOT/.venv/bin/python
$REPO_ROOT/venv/bin/python
python3
python"

if [ "$SKIP_BUILD" = 0 ]; then
    step "Building the wheel"
    # mayapy/hython usually carry maturin, so try them before giving up.
    for _i in /Applications/Autodesk/maya*/Maya.app/Contents/bin/mayapy /usr/autodesk/maya*/bin/mayapy /opt/autodesk/maya*/bin/mayapy; do
        [ -x "$_i" ] && BUILD_PY_CANDIDATES="$BUILD_PY_CANDIDATES
$_i"
    done
    for _i in "${HFS:-/nonexistent}/bin/hython" /opt/hfs*/bin/hython; do
        [ -x "$_i" ] && BUILD_PY_CANDIDATES="$BUILD_PY_CANDIDATES
$_i"
    done

    BUILD_PY=$(resolve_build_python "$BUILD_PY_CANDIDATES" || true)
    if [ -z "$BUILD_PY" ]; then
        err "no interpreter with maturin found"
        info "install it first, e.g.  python3 -m pip install maturin   (or mayapy -m pip install maturin)"
        exit 2
    fi
    info "maturin via $BUILD_PY"
    if [ "$DRY_RUN" = 1 ]; then
        info "would run: maturin build --release -o $DIST_DIR   (cwd $REPO_ROOT)"
    else
        mkdir -p "$DIST_DIR"
        if ! _out=$(cd "$REPO_ROOT" && "$BUILD_PY" -m maturin build --release -o "$DIST_DIR" 2>&1); then
            printf '%s\n' "$_out" | tail -n 20
            die "maturin build failed"
        fi
        printf '%s\n' "$_out" | tail -n 3 | while IFS= read -r _line; do info "$_line"; done
    fi
fi

# --------------------------------------------------------------------------- #
# 2. locate the wheel
# --------------------------------------------------------------------------- #
if [ -n "$WHEEL" ]; then
    [ -f "$WHEEL" ] || die "wheel not found: $WHEEL"
    WHEEL_PATH=$(cd "$(dirname "$WHEEL")" && pwd)/$(basename "$WHEEL")
else
    WHEEL_PATH=""
    for _w in "$DIST_DIR"/kur1ous-*.whl; do
        [ -f "$_w" ] || continue
        if [ -z "$WHEEL_PATH" ] || [ "$_w" -nt "$WHEEL_PATH" ]; then WHEEL_PATH="$_w"; fi
    done
    if [ -z "$WHEEL_PATH" ]; then
        if [ "$DRY_RUN" = 1 ] && [ "$SKIP_BUILD" = 0 ]; then
            WHEEL_PATH="$DIST_DIR/kur1ous-*.whl (would be built)"
        else
            die "no kur1ous-*.whl found in $DIST_DIR"
        fi
    fi
fi

step "Wheel"
info "$WHEEL_PATH"
if [ -f "$WHEEL_PATH" ]; then
    info "$(wc -c <"$WHEEL_PATH" | tr -d ' ') bytes"
else
    info "would be produced by the build above"
fi

if [ "$BUILD_ONLY" = 1 ]; then
    printf '\n%sbuild-only: no DCC was touched%s\n' "$C_OK" "$C_RESET"
    exit 0
fi

# --------------------------------------------------------------------------- #
# 3. discover interpreters
# --------------------------------------------------------------------------- #
# Records are "family|version|interp|kind|bundled" (bundled = Blender's python).
TARGETS=()
emit() { TARGETS[${#TARGETS[@]}]="$1|$2|$3|$4|$5"; }

blender_bundled_python() {
    # $1 = blender executable; look for <dir>/<ver>/python/bin/python3* or, on
    # macOS, <app>/Contents/Resources/<ver>/python/bin/python3* (one level up from MacOS/).
    local exe="$1" base found
    base=$(dirname "$exe")
    for found in "$base"/*/python/bin/python3* \
                 "$base/../Resources"/*/python/bin/python3* \
                 "$base"/Contents/Resources/*/python/bin/python3*; do
        [ -x "$found" ] && { printf '%s' "$found"; return 0; }
    done
    return 1
}

discover() {
    local p v bundled

    if [ "$WANT_MAYA" = 1 ]; then
        if [ -n "${KUR1OUS_MAYAPY:-}" ]; then
            [ -x "$KUR1OUS_MAYAPY" ] && emit maya "$(basename "$(dirname "$(dirname "$KUR1OUS_MAYAPY")")")" "$KUR1OUS_MAYAPY" mayapy ""
        fi
        for p in /Applications/Autodesk/maya*/Maya.app/Contents/bin/mayapy \
                 /Applications/Autodesk/Maya*/Maya.app/Contents/bin/mayapy; do
            [ -x "$p" ] || continue
            v=$(basename "$(dirname "$(dirname "$(dirname "$p")")")")
            emit maya "$v" "$p" mayapy ""
        done
        for p in /usr/autodesk/maya*/bin/mayapy /opt/autodesk/maya*/bin/mayapy /opt/maya*/bin/mayapy; do
            [ -x "$p" ] || continue
            v=$(basename "$(dirname "$(dirname "$p")")")
            emit maya "$v" "$p" mayapy ""
        done
    fi

    if [ "$WANT_HOU" = 1 ]; then
        if [ -n "${KUR1OUS_HYTHON:-}" ]; then
            [ -x "$KUR1OUS_HYTHON" ] && emit houdini "$(basename "$(dirname "$(dirname "$KUR1OUS_HYTHON")")")" "$KUR1OUS_HYTHON" hython ""
        fi
        if [ -n "${HFS:-}" ] && [ -x "$HFS/bin/hython" ]; then
            emit houdini "$(basename "$HFS")" "$HFS/bin/hython" hython ""
        fi
        for p in /Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/*/Resources/bin/hython; do
            [ -x "$p" ] || continue
            v=$(basename "$(dirname "$(dirname "$(dirname "$(dirname "$(dirname "$(dirname "$(dirname "$p")")")")")")")")
            emit houdini "$v" "$p" hython ""
        done
        for p in /opt/hfs*/bin/hython /usr/local/hfs*/bin/hython; do
            [ -x "$p" ] || continue
            v=$(basename "$(dirname "$(dirname "$p")")")
            emit houdini "$v" "$p" hython ""
        done
    fi

    if [ "$WANT_BLENDER" = 1 ]; then
        if [ -n "${KUR1OUS_BLENDER:-}" ]; then
            [ -x "$KUR1OUS_BLENDER" ] && {
                bundled=$(blender_bundled_python "$KUR1OUS_BLENDER" || true)
                if [ -n "$bundled" ]; then
                    v=$(basename "$(dirname "$(dirname "$(dirname "$bundled")")")")
                else
                    v=$(basename "$(dirname "$KUR1OUS_BLENDER")")
                fi
                emit blender "$v" "$KUR1OUS_BLENDER" blender "$bundled"
            }
        fi
        for p in /Applications/Blender.app/Contents/MacOS/Blender /Applications/Blender/Blender.app/Contents/MacOS/Blender; do
            [ -x "$p" ] || continue
            bundled=$(blender_bundled_python "$p" || true)
            if [ -n "$bundled" ]; then
                v=$(basename "$(dirname "$(dirname "$(dirname "$bundled")")")")
            else
                v=$(basename "$(dirname "$p")")
            fi
            emit blender "$v" "$p" blender "$bundled"
        done
        for p in "$(command -v blender 2>/dev/null || true)" /opt/blender*/blender /usr/local/blender*/blender "$HOME"/blender*/blender; do
            [ -n "$p" ] && [ -x "$p" ] || continue
            bundled=$(blender_bundled_python "$p" || true)
            if [ -n "$bundled" ]; then
                v=$(basename "$(dirname "$(dirname "$(dirname "$bundled")")")")
            else
                v=$(basename "$(dirname "$p")")
            fi
            emit blender "$v" "$p" blender "$bundled"
        done
    fi

    if [ "$WANT_MAX" = 1 ]; then
        warn "3ds Max: not applicable on this platform (Windows-only; use build_wheel.ps1)"
    fi
}

# Version label taken from the interpreter path rather than the install layout:
# Maya "maya2027", Houdini "Houdini22.0.429" / "hfs22.0.429", Blender the bundled
# python's version directory ("5.2"). Fixed dirname depths break as soon as a
# vendor changes the layout, so match the version-bearing path component instead.
version_from_path() {
    printf '%s' "$1" | tr '/' '\n' | grep -E "$2" | head -n 1 || true
}

step "Discovering DCC interpreters"
discover

if [ "${#TARGETS[@]}" -eq 0 ]; then
    err "no DCC interpreters found"
    exit 1
fi

REFINED=()
for _t in ${TARGETS[@]+"${TARGETS[@]}"}; do
    IFS='|' read -r _f _v _i _k _b <<EOF2
$_t
EOF2
    case "$_f" in
        maya)    _nv=$(version_from_path "$_i" '^[Mm]aya[ _.-]?[0-9]') ;;
        houdini) _nv=$(version_from_path "$_i" '^([Hh]oudini|hfs)[ _.-]?[0-9]') ;;
        blender) _nv=$(version_from_path "${_b:-$_i}" '^[0-9]+\.[0-9]+$') ;;
        *)       _nv="" ;;
    esac
    if [ -n "$_nv" ]; then _v="$_nv"; fi
    REFINED[${#REFINED[@]}]="$_f|$_v|$_i|$_k|$_b"
done
if [ "${#REFINED[@]}" -gt 0 ]; then TARGETS=(${REFINED[@]+"${REFINED[@]}"}); fi

# Newest per family unless --all-versions.
SELECTED=()
if [ "$ALL_VERSIONS" = 1 ]; then
    SELECTED=(${TARGETS[@]+"${TARGETS[@]}"})
else
    for _fam in maya houdini blender; do
        _best=""; _bestkey=""
        for _t in ${TARGETS[@]+"${TARGETS[@]}"}; do
            IFS='|' read -r _f _v _i _k _b <<EOF2
$_t
EOF2
            if [ "$_f" != "$_fam" ]; then continue; fi
            _key=$(version_key "$_v")
            if [ -z "$_bestkey" ] || [ "$_key" \> "$_bestkey" ]; then
                _best="$_t"; _bestkey="$_key"
            fi
        done
        # Explicit if: a bare "[ ... ] && ..." here would leave this loop with a
        # non-zero status when a family has no targets, aborting under set -e.
        if [ -n "$_best" ]; then SELECTED[${#SELECTED[@]}]="$_best"; fi
    done
fi

# --------------------------------------------------------------------------- #
# 4. install + verify
# --------------------------------------------------------------------------- #
FAILURES=""
NOTES=""
RESULTS=""

blender_modules_dir() {
    local version="$1"
    # BLENDER_USER_SCRIPTS is itself the user *scripts* directory, so addons/modules
    # hangs directly off it. The default below is <config>/blender/<version>/scripts.
    if [ -n "${BLENDER_USER_SCRIPTS:-}" ]; then
        printf '%s/addons/modules' "${BLENDER_USER_SCRIPTS%/}"
        return 0
    fi
    case "$(uname -s)" in
        Darwin) printf '%s' "$HOME/Library/Application Support/Blender/$version/scripts/addons/modules" ;;
        *)      printf '%s' "$HOME/.config/blender/$version/scripts/addons/modules" ;;
    esac
}

install_plugin() {
    local family="$1" version="$2" interp="$3" modules="$4"
    local source="" destination="" out="" directory=""
    case "$family" in
        blender)
            source="$REPO_ROOT/plugins/blender/kur1ous_blender.py"
            if [ -n "$modules" ]; then
                destination="$(dirname "$modules")/kur1ous_blender.py"
            fi
            ;;
        maya)
            source="$REPO_ROOT/plugins/maya/kur1ous_maya.py"
            ;;
        houdini)
            source="$REPO_ROOT/plugins/houdini/Kur1ous.shelf"
            ;;
        *)
            return 0
            ;;
    esac
    if [ ! -f "$source" ]; then
        err "plugin source missing: $source"
        return 1
    fi
    if [ "$DRY_RUN" = 1 ]; then
        if [ -n "$destination" ]; then
            info "would install plugin into $destination"
        else
            info "would install plugin $(basename "$source")"
        fi
        return 0
    fi
    if [ "$family" = "blender" ]; then
        if [ -z "$destination" ]; then
            err "no Blender add-on directory"
            return 1
        fi
    elif [ "$family" = "maya" ]; then
        out=$("$interp" -c 'import maya.standalone; maya.standalone.initialize(name="python"); import os; print("KUR1OUSPLUGIN", os.environ.get("MAYA_PLUG_IN_PATH", "").split(os.pathsep)[0])' 2>&1 || true)
        directory=$(printf '%s\n' "$out" | awk '/^KUR1OUSPLUGIN /{v=substr($0,15)} END{if(v!="")print v}')
        if [ -z "$directory" ]; then
            err "could not discover MAYA_PLUG_IN_PATH"
            return 1
        fi
        destination="$directory/kur1ous_maya.py"
    elif [ "$family" = "houdini" ]; then
        out=$("$interp" -c 'import hou; print("KUR1OUSPREF", hou.getenv("HOUDINI_USER_PREF_DIR"))' 2>&1 || true)
        directory=$(printf '%s\n' "$out" | awk '/^KUR1OUSPREF /{v=substr($0,13)} END{if(v!="")print v}')
        if [ -z "$directory" ]; then
            err "could not discover HOUDINI_USER_PREF_DIR"
            return 1
        fi
        destination="$directory/toolbar/Kur1ous.shelf"
    fi
    mkdir -p "$(dirname "$destination")" || return 1
    cp "$source" "$destination" || return 1
    info "plugin installed at $destination"
    return 0
}

for _t in ${SELECTED[@]+"${SELECTED[@]}"}; do
    IFS='|' read -r FAMILY VERSION INTERP _ BUNDLED <<EOF2
$_t
EOF2
    step "$FAMILY $VERSION"
    MODULES=""

    QUERY_EXE="$INTERP"
    [ "$FAMILY" = "blender" ] && [ -n "$BUNDLED" ] && QUERY_EXE="$BUNDLED"
    info "interpreter: $INTERP"
    [ "$FAMILY" = "blender" ] && info "bundled py : ${BUNDLED:-not found}"

    PY_VER=$(python_version "$QUERY_EXE")
    info "python     : ${PY_VER:-unknown}"

    if [ -z "$PY_VER" ]; then
        warn "interpreter could not be queried"
        FAILURES="$FAILURES
  - $FAMILY $VERSION: interpreter could not be queried"
        RESULTS="$RESULTS$FAMILY|$VERSION|?|skipped|skipped|interpreter could not be queried
"
        continue
    fi
    if ! version_ge "$PY_VER" "$MIN_PYTHON"; then
        warn "skipped: python $PY_VER < $MIN_PYTHON (wheel is cp311-abi3)"
        RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|skipped|skipped|python < $MIN_PYTHON
"
        continue
    fi

    # ---- install
    if [ "$FAMILY" = "blender" ]; then
        if [ -z "$BUNDLED" ]; then
            err "no bundled Python found; cannot install for Blender $VERSION"
            FAILURES="$FAILURES
  - $FAMILY $VERSION: no bundled Python"
            RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|FAILED|skipped|no bundled Python
"
            continue
        fi
        MODULES=$(blender_modules_dir "$VERSION")
        if [ "$DRY_RUN" = 1 ]; then
            info "would install into $MODULES"
        else
            mkdir -p "$MODULES"
            # pip --target does not replace existing files, so clear the previous
            # copy inside this one directory only (guarded by its path shape).
            case "$MODULES" in
                */addons/modules) rm -rf "$MODULES"/kur1ous "$MODULES"/kur1ous-*.dist-info ;;
                *) err "refusing to clean unexpected path: $MODULES"; continue ;;
            esac
            if ! _out=$("$BUNDLED" -m pip install --no-deps --upgrade --target "$MODULES" "$WHEEL_PATH" 2>&1); then
                err "install failed"
                printf '%s\n' "$_out" | tail -n 3 | while IFS= read -r _line; do info "$_line"; done
                FAILURES="$FAILURES
  - $FAMILY $VERSION: install failed"
                RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|FAILED|skipped|install failed
"
                continue
            fi
            info "installed into $MODULES"
        fi
    else
        if [ "$DRY_RUN" = 1 ]; then
            info "would install into this interpreter"
        else
            if ! _out=$("$INTERP" -m pip install --force-reinstall --no-deps "$WHEEL_PATH" 2>&1); then
                err "install failed"
                printf '%s\n' "$_out" | tail -n 3 | while IFS= read -r _line; do info "$_line"; done
                FAILURES="$FAILURES
  - $FAMILY $VERSION: install failed"
                RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|FAILED|skipped|install failed
"
                continue
            fi
            info "installed"
        fi
    fi

    if ! install_plugin "$FAMILY" "$VERSION" "$INTERP" "$MODULES"; then
        FAILURES="$FAILURES
  - $FAMILY $VERSION: plugin install failed"
    fi

    if [ "$DRY_RUN" = 1 ] || [ "$NO_VERIFY" = 1 ]; then
        RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|$([ "$DRY_RUN" = 1 ] && printf 'would install' || printf 'installed')|skipped|
"
        continue
    fi

    # ---- verify
    PROBE='import kur1ous, kur1ous._native as n; print("KUR1OUSPATH", kur1ous.__file__); print("KUR1OUSVER", n.VERSION)'
    LOADED=""; DETAIL="ok"
    if [ "$FAMILY" = "blender" ]; then
        _out=$("$INTERP" -b --factory-startup --python-expr "$PROBE" 2>&1 || true)
        LOADED=$(printf '%s\n' "$_out" | parse_markers || true)
        if [ -z "$LOADED" ]; then
            _out=$("$INTERP" -b --factory-startup --python-use-system-env --python-expr "$PROBE" 2>&1 || true)
            LOADED=$(printf '%s\n' "$_out" | parse_markers || true)
            [ -n "$LOADED" ] && DETAIL="ok with --python-use-system-env"
        fi
    else
        _out=$("$INTERP" -c "$PROBE" 2>&1 || true)
        LOADED=$(printf '%s\n' "$_out" | parse_markers || true)
    fi

    if [ -z "$LOADED" ]; then
        err "verify failed: cannot import kur1ous"
        printf '%s\n' "$_out" | tail -n 2 | while IFS= read -r _line; do info "$_line"; done
        FAILURES="$FAILURES
  - $FAMILY $VERSION: verify failed"
        RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|installed|FAILED|import failed
"
        continue
    fi

    LOADED_PATH=${LOADED%%|*}
    LOADED_VER=${LOADED##*|}
    info "verify: $DETAIL"
    info "loaded: $LOADED_PATH (v$LOADED_VER)"

    case "$LOADED_PATH" in
        "$REPO_ROOT"/python/*)
            NOTES="$NOTES
  - $FAMILY $VERSION is loading the checkout, not the installed wheel (PYTHONPATH?)" ;;
    esac
    [ "$DETAIL" = "ok with --python-use-system-env" ] && \
        NOTES="$NOTES
  - launch Blender with --python-use-system-env for $FAMILY $VERSION"

    RESULTS="$RESULTS$FAMILY|$VERSION|$PY_VER|installed|ok|$DETAIL
"
done

# --------------------------------------------------------------------------- #
# 5. summary
# --------------------------------------------------------------------------- #
step "Summary"
printf '  %-8s %-16s %-7s %-13s %-7s %s\n' "DCC" "Version" "Python" "Install" "Verify" "Note"
printf '  %-8s %-16s %-7s %-13s %-7s %s\n' "---" "-------" "------" "-------" "------" "----"
printf '%s' "$RESULTS" | while IFS='|' read -r r_fam r_ver r_py r_inst r_ver2 r_note; do
    [ -n "$r_fam" ] || continue
    printf '  %-8s %-16s %-7s %-13s %-7s %s\n' "$r_fam" "$r_ver" "$r_py" "$r_inst" "$r_ver2" "$r_note"
done

if [ -n "$NOTES" ]; then
    printf '\n%sNotes:%s\n' "$C_HEAD" "$C_RESET"
    printf '%s\n' "$NOTES" | sed '/^$/d'
fi

if [ -n "$FAILURES" ]; then
    printf '\n%sFAILED:%s\n' "$C_ERR" "$C_RESET"
    printf '%s\n' "$FAILURES" | sed '/^$/d'
    printf '\n%sBlender reminder:%s if the import failed, its bundled Python ignores the\n' "$C_WARN" "$C_RESET"
    printf 'user site-packages; install with --target into its addons/modules directory\n'
    printf 'as this script does, or launch Blender with --python-use-system-env.\n'
    exit 1
fi

printf '\n%sall requested DCCs updated%s\n' "$C_OK" "$C_RESET"
exit 0
