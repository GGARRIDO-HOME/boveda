# Mutantes de la 0.8.8: lo que dice Diagnóstico (boveda/motor/vault/huellas_cli.py, boveda/app.py, salud.html).
T = "tests/test_088_diagnostico.py::"
HC = "boveda/motor/vault/huellas_cli.py"
AP = "boveda/app.py"
SA = "boveda/templates/salud.html"

MUTANTES = [
    ("088: infrastructure sin cubrir vuelve a ser fallo", HC,
     '    avisos = [p for p in ind.problemas if p.endswith(SOLO_AVISO)]', '    avisos = []',
     f"{T}test_infrastructure_sin_cubrir_es_un_aviso"),
    ("088: todo es aviso", HC,
     '    graves = [p for p in ind.problemas if p not in avisos]', '    graves = []',
     f"{T}test_otra_version_de_services_sigue_siendo_un_fallo {T}test_services_sin_cubrir_no_es_un_aviso"),
    ("088: el fallo al regenerar se calla", AP,
     '        if aviso:\n            raise Conflicto(aviso)\n        return redirect(url_for("inicio"))',
     '        return redirect(url_for("inicio"))',
     f"{T}test_regenerar_huellas_que_falla_lo_dice"),
    ("088: el ensayo de un programa retirado cuenta", AP,
     '                if vigentes is not None and (str(ct), b.get("servicio")) not in vigentes:\n                    continue\n',
     '',
     f"{T}test_el_ensayo_de_un_programa_retirado_no_cuenta"),
    ("088: los programas sin simular no se cuentan", "boveda/pendiente.py",
     '    if nunca:\n        poner("leve", f"{len(nunca)} servicio(s) sin simular nunca",',
     '    if False:\n        poner("leve", f"{len(nunca)} servicio(s) sin simular nunca",',
     f"{T}test_los_programas_sin_simular_salen_como_pendientes"),
    ("088: sin botón de regenerar", "boveda/pendiente.py",
     '[_form(url_for("regenerar_huellas_post"), "Regenerar las huellas")] if abierta else []',
     '[] if abierta else []',
     f"{T}test_huellas_viejas_ofrecen_regenerarlas"),
]
