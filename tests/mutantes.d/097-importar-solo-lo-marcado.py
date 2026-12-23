# Mutantes de la 0.9.7: importar captura solo lo marcado (no todo el CT) y el velo que tapa la página mientras la
# bóveda trabaja (static/ocupado.js).
T = "tests/test_097_importar_solo_lo_marcado.py::"

MUTANTES = [
    ("097 importar vuelve a capturar todo el CT", "boveda/app.py",
     "r = motor().capturar(ctv, g.sesion.clave(), [n for _, n, _, _ in elegidas])",
     "r = motor().capturar(ctv, g.sesion.clave())",
     f"{T}test_lo_que_ya_estaba_del_ct_no_se_vuelve_a_capturar"),
    ("097 el motor no pasa los marcados", "boveda/motor/paquete.py",
     '            args += ["--secreto", S.validar_nombre(n)]\n',
     "            pass\n",
     f"{T}test_el_motor_pasa_un_secreto_por_cada_marcado"),
    ("097 --secreto solo vale una vez", "boveda/motor/adopcion.py",
     'solo_secretos = {args[i + 1] for i, a in enumerate(args) if a == "--secreto" and i + 1 < len(args)}',
     'solo_secretos = {args[args.index("--secreto") + 1]} if "--secreto" in args else set()',
     f"{T}test_secreto_se_puede_repetir_y_lo_demas_no_se_toca"),
    ("097 el filtro de secretos no filtra", "boveda/motor/adopcion.py",
     "        if solo_secretos and nombre not in solo_secretos:\n",
     "        if False:\n",
     f"{T}test_un_secreto_cambiado_que_no_se_pide_no_para_la_captura"),
    ("097 lo de debajo se puede tocar", "boveda/static/ocupado.js",
     "if (n !== velo && !n.inert) { n.inert = true; apagados.push(n); }",
     "if (n !== velo && !n.inert) { apagados.push(n); }",
     f"{T}test_el_velo_tapa_la_pagina_y_no_deja_tocar_debajo"),
    ("097 la página sin difuminar", "boveda/static/estilo.css",
     "-webkit-backdrop-filter: blur(3px); backdrop-filter: blur(3px);",
     "",
     f"{T}test_el_velo_tapa_la_pagina_y_no_deja_tocar_debajo"),
]
