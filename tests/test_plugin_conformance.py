"""The plugin contract, checked against every registered host.

    python tests/test_plugin_conformance.py

DCC-free on purpose: importing a host module must not need that application, so this runs in the
gate and in CI. It asserts the contract rather than any host's behaviour - that each plugin is
instantiable, implements the primitives and inherits the template methods, refuses a look with no
resolver for the format's reason, and that the registry resolves names to plugins. A deliberately
broken plugin must fail to instantiate, which is what makes a new host's gaps visible.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.dcc._plugin import DccPlugin, plugin_for, register  # noqa: E402

HOSTS = ("blender", "houdini") + tuple(
    host for host in ("maya", "max") if importlib.util.find_spec(f"kur1ous.dcc.{host}") is not None
)

#: Primitives a host must implement plus template methods it must inherit.
REQUIRED = (
    "name",
    "up_axis",
    "metres_per_unit",
    "selection",
    "iter_meshes",
    "mesh_name",
    "node_name",
    "extract_geometry",
    "world_matrix",
    "material_slots",
    "create_model_mesh",
    "look_material",
    "import_model",
    "export_model",
    "import_look",
    "plan_look",
    "import_layout",
    "export_look",
    "import_rig",
    "export_rig",
    "import_animation",
    "export_animation",
    "export_combo",
    "export_cache",
    "import_camera",
    "export_camera",
)

_FAILURES: list = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    print("=== contract ===")
    plugins = {}
    for host in HOSTS:
        try:
            module = importlib.import_module(f"kur1ous.dcc.{host}")
        except Exception as error:  # noqa: BLE001 - a host module that will not import is the finding
            check(f"{host}: the module imports without its application", False, f"{type(error).__name__}: {error}")
            continue
        plugin = getattr(module, "_PLUGIN", None)
        check(f"{host}: exposes a plugin singleton", plugin is not None)
        if plugin is None:
            continue
        plugins[host] = plugin
        check(
            f"{host}: instantiable (no abstract methods left)",
            not inspect.isabstract(type(plugin)),
            f"{sorted(getattr(type(plugin), '__abstractmethods__', ()) or ())}",
        )
        missing = [name for name in REQUIRED if not hasattr(plugin, name)]
        check(f"{host}: implements the contract", not missing, f"missing {missing}")
        check(f"{host}: declares a name and an up axis", bool(plugin.name) and plugin.up_axis in ("Y", "Z"),
              f"{plugin.name!r} / {plugin.up_axis}")
        # The value cannot be read without the application - unit scale is a question only the host
        # can answer - so the contract checked here is that the primitive exists and is callable.
        check(f"{host}: exposes its unit conversion", callable(plugin.metres_per_unit))

        # A look cannot be applied from a .krsz alone: bindings carry addresses, not parameters.
        try:
            plugin.import_look(None, None)
        except NotImplementedError as error:
            check(f"{host}: a resolver-less look explains the format gap", bool(str(error)))
        except Exception as error:  # noqa: BLE001 - the wrong error is the finding
            check(f"{host}: a resolver-less look explains the format gap", False, f"{type(error).__name__}")
        else:
            check(f"{host}: a resolver-less look explains the format gap", False, "nothing raised")

    print("=== registry ===")
    for host, plugin in plugins.items():
        # The registry instantiates rather than returning the module's singleton, so the check is the
        # class it resolves, not identity.
        check(f"{host}: the registry resolves its name", type(plugin_for(host)) is type(plugin))
    check("an unknown host is reported by name", _raises(lambda: plugin_for("nonexistent")))

    print("=== a broken plugin is refused ===")

    class Broken(DccPlugin):
        """Implements nothing: it must not be instantiable."""

        name = "broken"
        up_axis = "Y"

    check("an incomplete plugin cannot be instantiated", _raises(lambda: Broken(), TypeError))
    check("registering a non-plugin is refused", _raises(lambda: register(object)))

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"plugin contract: {len(plugins)} hosts, all checks passed")
    print("PLUGIN-CONFORMANCE-OK")
    sys.exit(0)


def _raises(call, expected=Exception):
    try:
        call()
    except expected:
        return True
    except Exception:  # noqa: BLE001 - wrong exception type is "not refused the way it should be"
        return False
    return False


if __name__ == "__main__":
    main()
