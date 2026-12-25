"""0.9.10 · Mutantes de la entrada, el ayudante, la API de agentes y los avisos."""
MUTANTES = [
    ('0910: el límite cuenta lo escrito', 'boveda/acceso_web.py',
     '        usuario = AC.validar_usuario(request.form.get("usuario") or "")',
     '        usuario = (request.form.get("usuario") or "").lower()[:64]',
     'tests/test_0910_auditoria_entrada.py::test_rellenar_el_nombre_no_estrena_limite'),
    ('0910: escribir_env con la bóveda instalada', 'boveda/ayudante.py',
     '        _, args = P.validar("escribir_env", args)\n        if self.r.marca.exists():',
     '        _, args = P.validar("escribir_env", args)\n        if False:',
     'tests/test_0910_auditoria_entrada.py::test_escribir_env_se_niega_con_la_boveda_instalada'),
    ('0910: cada rechazo, su línea', 'boveda/registros.py',
     '            if desde is not None and ahora - desde < self.VENTANA:',
     '            if False:',
     'tests/test_0910_auditoria_entrada.py::test_un_aluvion_sin_testigo_deja_una_linea_y_luego_dice_cuantas'),
    ('0910: un avisos.json dañado se pisa', 'boveda/avisos.py',
     '        problema = self.problema()\n        if problema:',
     '        problema = ""\n        if problema:',
     'tests/test_0910_auditoria_entrada.py::test_un_avisos_json_danado_se_dice_y_no_se_pisa'),
]
