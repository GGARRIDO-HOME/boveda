# Mutantes de la 0.8.4: los ficheros enteros de entornos-locales (boveda/app.py `entornos`, `revelar_entorno`,
# boveda/motor/paquete.py `entornos`, templates/entornos.html). Misma forma que tests/mutantes.py.
T = "tests/test_084_entornos.py::"
AP = "boveda/app.py"
MP = "boveda/motor/paquete.py"
EN = "boveda/templates/entornos.html"
CO = "boveda/templates/configuracion.html"

MUTANTES = [
    ("084: revelar sin volver a pedir la frase", AP,
     '        if not request.form.get("frase"):\n            auditar("revelar-entorno-sin-frase", fichero=ruta)\n            return error("Revelar vuelve a pedir la frase.", 403)\n',
     "", f"{T}test_revelar_pide_la_frase_otra_vez"),
    ("084: revelar con la frase mala", AP,
     '        if ident is None:\n            auditar("revelar-entorno-fallido", fichero=ruta)\n            return error("Frase incorrecta.", 403)\n',
     "", f"{T}test_revelar_pide_la_frase_otra_vez"),
    ("084: revelar cualquier ruta", AP,
     '        ruta = request.form.get("ruta", "")\n        if ruta not in _entornos()["rutas"]:\n            abort(404)\n',
     '        ruta = request.form.get("ruta", "")\n', f"{T}test_solo_rutas_de_la_lista"),
    ("084: revelar con la sesión bloqueada", AP,
     '    def revelar_entorno_post():\n        if not desbloqueada():\n            return error("Revelar necesita la sesión desbloqueada.", 403)\n',
     '    def revelar_entorno_post():\n', f"{T}test_necesita_la_sesion_abierta"),
    ("084: sin auditoría", AP,
     '        auditar("revelar-entorno", fichero=ruta)\n', "", f"{T}test_revela_una_vez_y_audita_sin_el_contenido"),
    ("084: la lista no mira si se abre", AP,
     '        abre = bool(e and publicas & set(e["destinatarios"]))', "        abre = bool(e)",
     f"{T}test_si_no_esta_cifrado_para_la_boveda_lo_explica"),
    ("084: el motor lista también la clave sops", MP,
     '        return {"rutas": sorted(str(k) for k in datos if k != "sops"),',
     '        return {"rutas": sorted(str(k) for k in datos),', f"{T}test_con_sops_de_verdad"),
    ("084: un YAML que no es de SOPS pasa", MP,
     '        if not isinstance(datos, dict) or not isinstance(datos.get("sops"), dict):',
     "        if not isinstance(datos, dict):", f"{T}test_un_fichero_que_no_es_de_sops"),
    ("084: el motor no extrae la ruta pedida", MP,
     '        r = subprocess.run(["sops", "-d", "--extract", json.dumps([ruta]), ENTORNOS],',
     '        r = subprocess.run(["sops", "-d", ENTORNOS],', f"{T}test_con_sops_de_verdad"),
    ("084: sin fichero no se dice", EN,
     '<p class="ok" id="sin-entornos">', '<p class="ok">', f"{T}test_sin_fichero_lo_dice"),
    ("084: Configuración no lo enlaza", CO,
     '  {{ fila("entornos", "Ficheros enteros", "Los .env de desarrollo guardados enteros, para verlos", "caja", true) }}\n',
     "", f"{T}test_configuracion_lo_enlaza"),
]
