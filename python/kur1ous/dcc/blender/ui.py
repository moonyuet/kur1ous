"""Blender add-on operators, sidebar panel and registration hooks."""

from __future__ import annotations

from kur1ous.dcc import plugin_actions as _actions

from .geometry import _require_bpy

_registered_classes = []


def register(export_model_fn, import_model_fn):
    """Register the Blender operators and panel."""
    bpy = _require_bpy()
    global _registered_classes

    class KUR1OUS_OT_export_model(bpy.types.Operator):
        bl_idname = "kur1ous.export_model"
        bl_label = "Export .krsm Model"
        bl_description = (
            "Export the selected objects to content-addressed .krsm models; "
            "empties, collection empties and collections export every mesh under them"
        )
        bl_options = {"REGISTER"}
        filename_ext = ".krsm"

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        up_axis: bpy.props.EnumProperty(
            name="Up Axis",
            description="Scene up axis to convert from",
            items=[("Z", "Z Up (Blender)", ""), ("Y", "Y Up", "")],
            default="Z",
        )

        encoding: bpy.props.EnumProperty(
            name="Encoding",
            description="Geometry codec",
            items=[("ascii", "ASCII (readable)", ""), ("binary", "Binary (compact)", "")],
            default="ascii",
        )

        @classmethod
        def poll(cls, context):
            if getattr(context, "selected_objects", None):
                return True
            return getattr(context, "active_object", None) is not None

        def invoke(self, context, event):
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            if not self.filepath:
                self.report({"ERROR"}, "Set a file path first")
                return {"CANCELLED"}
            targets = list(getattr(context, "selected_objects", None) or [])
            if not targets:
                active = getattr(context, "active_object", None)
                targets = [active] if active is not None else None
            try:
                models = export_model_fn(targets, self.filepath, self.encoding)
            except (ValueError, OSError, RuntimeError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            geometry_bytes = sum(model.geometry_size for model in models)
            self.report(
                {"INFO"},
                f"Exported {len(models)} model(s) from {len(targets or [])} object(s): "
                f"{geometry_bytes} geometry bytes",
            )
            return {"FINISHED"}

    class KUR1OUS_OT_import_model(bpy.types.Operator):
        bl_idname = "kur1ous.import_model"
        bl_label = "Import .krsm Model"
        bl_description = "Rebuild a mesh from a .krsm model + its .krsgeo geometry"
        bl_options = {"REGISTER"}
        filename_ext = ".krsm"

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        up_axis: bpy.props.EnumProperty(
            name="Up Axis",
            description="Scene up axis to convert to",
            items=[("Z", "Z Up (Blender)", ""), ("Y", "Y Up", "")],
            default="Z",
        )

        def invoke(self, context, event):
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            if not self.filepath:
                self.report({"ERROR"}, "Set a file path first")
                return {"CANCELLED"}
            try:
                obj = import_model_fn(self.filepath, self.up_axis)
            except (ValueError, OSError, RuntimeError, KeyError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report({"INFO"}, f"Imported {obj.name!r}")
            return {"FINISHED"}

    class KUR1OUS_OT_action(bpy.types.Operator):
        bl_idname = "kur1ous.action"
        bl_label = "Kur1ous Action"
        bl_description = "Run a Kur1ous import or export operation"
        bl_options = {"REGISTER"}

        action: bpy.props.EnumProperty(
            name="Action",
            description="The catalogue operation to run",
            items=[
                (spec.key, spec.label, spec.description)
                for spec in _actions.ACTIONS
            ],
            default=_actions.ACTIONS[0].key,
        )

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        directory: bpy.props.StringProperty(
            name="Directory",
            subtype="DIR_PATH",
            default="",
        )

        def invoke(self, context, event):
            spec = _actions.action_by_key(self.action)
            if spec.kind == "directory":
                context.window_manager.invoke_props_dialog(self)
            else:
                context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            spec = _actions.action_by_key(self.action)
            path = self.directory if spec.kind == "directory" else self.filepath
            if not path:
                self.report({"ERROR"}, "Set a path first")
                return {"CANCELLED"}
            try:
                _actions.run_action("blender", self.action, path)
            except Exception as exc:  # noqa: BLE001 - report host failures in Blender's UI
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report({"INFO"}, f"{spec.label.rstrip('.')}: done")
            return {"FINISHED"}

    class KUR1OUS_PT_panel(bpy.types.Panel):
        bl_idname = "KUR1OUS_PT_panel"
        bl_label = "Kur1ous"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Kur1ous"

        def draw(self, context):
            from kur1ous.optics import get_active_context

            layout = self.layout
            active = context.active_object
            selected = list(getattr(context, "selected_objects", None) or [])
            layout.label(text="Active: " + (active.name if active else "None"))
            layout.label(text=f"Selected: {len(selected)} object(s)")
            box = layout.box()
            box.label(text=get_active_context().status_summary())
            layout.operator("kur1ous.import_model")
            layout.operator("kur1ous.export_model")
            layout.separator()
            layout.label(text="More operations")
            for spec in _actions.ACTIONS:
                if spec.key in ("import_model", "export_model"):
                    continue
                operator = layout.operator("kur1ous.action", text=spec.label)
                operator.action = spec.key

    _registered_classes = [
        KUR1OUS_OT_export_model,
        KUR1OUS_OT_import_model,
        KUR1OUS_OT_action,
        KUR1OUS_PT_panel,
    ]
    for cls in _registered_classes:
        bpy.utils.register_class(cls)


def unregister():
    """Unregister the Blender operators and panel."""
    bpy = _require_bpy()
    for cls in reversed(_registered_classes):
        bpy.utils.unregister_class(cls)
    _registered_classes.clear()
