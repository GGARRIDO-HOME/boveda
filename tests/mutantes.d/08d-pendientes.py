# Mutantes de la 0.8.12: subclaves que no sobran, simulaciones viejas que se repiten y el PEM en el render.
T = "tests/test_0812_pendientes.py::"
APP = "boveda/app.py"
R = "boveda/motor/render.py"

MUTANTES = [
    ("0812: una subclave cuenta como sobrante", APP,
     '            if clave in del_mapa or ("__" in clave and clave.split("__", 1)[0] in del_mapa):',
     '            if clave in del_mapa:',
     f"{T}test_una_subclave_de_un_secreto_del_mapa_no_sobra"),
    ("0812: toda subclave se da por buena", APP,
     '            if clave in del_mapa or ("__" in clave and clave.split("__", 1)[0] in del_mapa):',
     '            if clave in del_mapa or "__" in clave:',
     f"{T}test_una_subclave_de_un_secreto_del_mapa_no_sobra"),
    ("0812: «todas» no repite nada", 'boveda/comparar.py',
     'resto = {ct: ex.submit(m.ensayo, ct, clave) for ct in cts if ct not in hechos}', 'resto = {}\n        cts = list(hechos)',
     'tests/test_0170_comparar.py::test_todas_empieza_por_una_de_cada_nodo'),
    ("0812: la tabla no dice que se entregó después", "boveda/templates/salud.html",
     ' <span class="suave">· entregado después', ' <span class="suave">· ',
     f"{T}test_una_entrega_posterior_se_dice_en_la_tabla"),
    ("0812: el PEM no va en el render", R,
     '    ml = lineas_env_ml(servicio, d, secrets, faltan)', '    ml = {}',
     f"{T}test_el_render_lleva_el_pem_en_su_hueco_como_lo_escribe_la_entrega"),
    ("0812: los saltos de sops no se desescapan", R,
     '                    v = v.replace("\\\\n", "\\n")            # sops escribe los saltos de un .env como \\n',
     '                    pass',
     f"{T}test_el_render_lleva_el_pem_en_su_hueco_como_lo_escribe_la_entrega"),
    ("0812: el PEM va al final aunque haya hueco", R,
     '        if hueco and hueco.group(1) in ml:', '        if False:',
     f"{T}test_el_render_lleva_el_pem_en_su_hueco_como_lo_escribe_la_entrega"),
    ("0812: la plantilla no manda sobre el PEM", R,
     '            ml.pop(linea.split("=", 1)[0].strip())      # la plantilla ya la trae: manda la plantilla',
     '            pass',
     f"{T}test_sin_hueco_va_al_final_y_si_la_plantilla_la_trae_manda_la_plantilla"),
    ("0812: sin el PEM se renderiza igual", R,
     '                    faltan.append(clave)\n                    continue',
     '                    continue',
     f"{T}test_si_no_se_puede_leer_el_pem_no_se_renderiza"),
]
