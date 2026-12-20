-- Kur1ous 3ds Max plugin: model import/export MacroScripts.
-- Install by copying this file into the user macroScripts directory, shown by
-- (getDir #userMacros) in MAXScript or rt.getDir(rt.name("userMacros")) in
-- Python, and restarting 3ds Max. The actions appear under the "Kur1ous"
-- category in Customize User Interface > Toolbars/Menus/Quads.

macroScript Kur1ousImportModel
    category:"Kur1ous"
    tooltip:"Import a Kur1ous model (.krsm)"
    buttonText:"Import Model"
(
    on execute do
    (
        local fileName = getOpenFileName \
            caption:"Import Kur1ous Model" \
            types:"Kur1ous model (*.krsm)|*.krsm|All files (*.*)|*.*"
        if fileName != undefined do
        (
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc import max as k; k.import_model(r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)

macroScript Kur1ousExportModel
    category:"Kur1ous"
    tooltip:"Export the selected objects as a Kur1ous model (.krsm)"
    buttonText:"Export Model"
(
    on execute do
    (
        local fileName = getSaveFileName \
            caption:"Export Kur1ous Model" \
            types:"Kur1ous model (*.krsm)|*.krsm|All files (*.*)|*.*"
        if fileName != undefined do
        (
            if not (matchPattern fileName pattern:"*.krsm") do
                fileName = fileName + ".krsm"
            local pythonPath = substituteString fileName "\\" "/"
            local code = "from kur1ous.dcc import max as k; k.export_model(r'''" + pythonPath + "''')"
            python.execute code
        )
    )
)
