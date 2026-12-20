-- Kur1ous 3ds Max plugin: model, look, light, camera, rig, animation,
-- layout, MaterialX, combo and library actions.
-- Install by copying this file into the user macroScripts directory and
-- restarting 3ds Max. The actions appear under the "Kur1ous" category in
-- Customize User Interface > Toolbars/Menus/Quads.

macroScript Kur1ousImportModel
    category:"Kur1ous"
    tooltip:"Import a content-addressed .krsm model and its geometry"
    buttonText:"Import Model"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Model" \
            types:"Import Model (.krsm)|*.krsm|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_model', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportLayout
    category:"Kur1ous"
    tooltip:"Apply a captured layout to the scenes/models it names"
    buttonText:"Import Layout"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Layout" \
            types:"Import Layout (.krsly)|*.krsly|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_layout', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportLook
    category:"Kur1ous"
    tooltip:"Apply a .krsz look using the material store beside it"
    buttonText:"Import Look"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Look" \
            types:"Import Look (.krsz)|*.krsz|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_look', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportLight
    category:"Kur1ous"
    tooltip:"Import a light rig"
    buttonText:"Import Light Rig"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Light Rig" \
            types:"Import Light Rig (.krsx)|*.krsx|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_light', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportCamera
    category:"Kur1ous"
    tooltip:"Import a camera"
    buttonText:"Import Camera"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Camera" \
            types:"Import Camera (.krscam)|*.krscam|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_camera', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportRig
    category:"Kur1ous"
    tooltip:"Import a skeleton"
    buttonText:"Import Rig"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Rig" \
            types:"Import Rig (.krsr)|*.krsr|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_rig', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportAnimation
    category:"Kur1ous"
    tooltip:"Bake a canonical animation clip onto the matching joints"
    buttonText:"Import Animation"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Animation" \
            types:"Import Animation (.krsa)|*.krsa|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_animation', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousImportMtlx
    category:"Kur1ous"
    tooltip:"Import a MaterialX document as host materials"
    buttonText:"Import MaterialX"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import MaterialX" \
            types:"Import MaterialX (.mtlx)|*.mtlx|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'import_mtlx', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportModel
    category:"Kur1ous"
    tooltip:"Export the selection to content-addressed .krsm models"
    buttonText:"Export Model"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Model" \
            types:"Export Model (.krsm)|*.krsm|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_model', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportLook
    category:"Kur1ous"
    tooltip:"Capture scene materials as a .krsz look and its material store"
    buttonText:"Export Look"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Look" \
            types:"Export Look (.krsz)|*.krsz|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_look', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportLight
    category:"Kur1ous"
    tooltip:"Capture the selected light rig"
    buttonText:"Export Light Rig"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Light Rig" \
            types:"Export Light Rig (.krsx)|*.krsx|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_light', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportCamera
    category:"Kur1ous"
    tooltip:"Capture the selected camera"
    buttonText:"Export Camera"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Camera" \
            types:"Export Camera (.krscam)|*.krscam|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_camera', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportRig
    category:"Kur1ous"
    tooltip:"Capture the selected skeleton"
    buttonText:"Export Rig"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Rig" \
            types:"Export Rig (.krsr)|*.krsr|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_rig', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportAnimation
    category:"Kur1ous"
    tooltip:"Capture the scene's joint animation"
    buttonText:"Export Animation"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Animation" \
            types:"Export Animation (.krsa)|*.krsa|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_animation', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportMtlx
    category:"Kur1ous"
    tooltip:"Write the selected materials as MaterialX documents in a directory"
    buttonText:"Export MaterialX"
(
    on execute do
    (
        local dialog = dotNetObject "System.Windows.Forms.FolderBrowserDialog"
        dialog.Description = "Export MaterialX"
        if dialog.ShowDialog() == (dotNetClass "System.Windows.Forms.DialogResult").OK do
        (
            local pythonPath = substituteString dialog.SelectedPath "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_mtlx', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportCombo
    category:"Kur1ous"
    tooltip:"Bundle a model, look and light as one .krsc combo"
    buttonText:"Export Combo"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Combo" \
            types:"Export Combo (.krsc)|*.krsc|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_combo', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportLibrary
    category:"Kur1ous"
    tooltip:"Write the scene's materials as a .krsl palette and store"
    buttonText:"Export Library"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Library" \
            types:"Export Library (.krsl)|*.krsl|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc.plugin_actions import run_action; run_action('max', 'export_library', r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)
