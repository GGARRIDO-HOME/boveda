# Mutantes de la 0.8.3: lo que falta por guardar o por subir, en la cabecera (boveda/app.py `pendiente_guardar`,
# boveda/remoto.py `por_subir`, templates/base.html y guardar.html). Misma forma que tests/mutantes.py.
T = "tests/test_083_pendiente.py::"
AP = "boveda/app.py"
RE = "boveda/remoto.py"
BA = "boveda/templates/base.html"
GU = "boveda/templates/guardar.html"

MUTANTES = [
    ("083: por subir cuenta lo que falta por traer", RE,
     "    return c[0] if c else 0\n", "    return c[1] if c else 0\n",
     f"{T}test_por_subir_cuenta_los_commits_que_el_remoto_no_tiene"),
    ("083: sin guardar no cuenta los ficheros", AP,
     '        sin_guardar = len(motor().cambios()["ficheros"])', "        sin_guardar = 0",
     f"{T}test_con_cambios_sin_guardar_sale_guardar_con_su_numero"),
    ("083: sin subir no se mira", AP,
     "        sin_subir = REM.por_subir(cfg(), cfg().datos)", "        sin_subir = 0",
     f"{T}test_guardado_sin_subir_sale_subir_y_la_pagina_lo_dice"),
    ("083: un fallo al contar tumba la página", AP,
     '    except Exception:                                   # noqa: BLE001 - el aviso no tumba ninguna página\n        log.exception("contar lo que falta por guardar")',
     '    except ZeroDivisionError:\n        log.exception("contar lo que falta por guardar")',
     f"{T}test_si_contar_falla_la_pagina_sale_igual"),
    ("083: se cuenta con la sesión bloqueada", AP,
     '"pendiente": pendiente_guardar() if desbloqueada() and not cfg().instalacion else',
     '"pendiente": pendiente_guardar() if not cfg().instalacion else',
     f"{T}test_con_la_sesion_bloqueada_no_se_cuenta"),
    ("083: la cabecera no enseña el botón", BA,
     "{% if con_menu and desbloqueada and (pendiente.sin_guardar or pendiente.sin_subir) %}",
     "{% if False %}", f"{T}test_con_cambios_sin_guardar_sale_guardar_con_su_numero"),
    ("083: el botón sale siempre", BA,
     "{% if con_menu and desbloqueada and (pendiente.sin_guardar or pendiente.sin_subir) %}",
     "{% if con_menu and desbloqueada %}", f"{T}test_sin_nada_pendiente_no_sale_el_boton"),
    ("083: Subir antes que Guardar", BA,
     "{% if pendiente.sin_guardar %}Guardar ({{ pendiente.sin_guardar }}){% else %}Subir ({{ pendiente.sin_subir }}){% endif %}",
     "{% if pendiente.sin_subir %}Subir ({{ pendiente.sin_subir }}){% else %}Guardar ({{ pendiente.sin_guardar }}){% endif %}",
     f"{T}test_primero_guardar_luego_subir"),
    ("083: la página Guardar no dice lo que falta por subir", GU,
     "{% if pendiente.sin_subir %}<p class=\"aviso\" id=\"por-subir\">", "{% if False %}<p class=\"aviso\" id=\"por-subir\">",
     f"{T}test_guardado_sin_subir_sale_subir_y_la_pagina_lo_dice"),
]
