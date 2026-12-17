# Mutantes de la fase E (0.3.0): configuración de los nodos firmada por la bóveda.
# Misma forma que la lista de tests/mutantes.py: (nombre, fichero, viejo, nuevo, pruebas). Un par
# (viejo, nuevo) puede ser una tupla de pares: cada uno tiene que aparecer exactamente una vez.
T = "tests/test_configuracion_firmada.py"
N = "tests/test_nodos_config.py"
MUTANTES = [
    ("E1: la firma no se verifica (rc de ssh-keygen ignorado)", "boveda/conectores/orden_forzada.py",
     "    if rc != 0 or excedida:\n        raise Parada(RECHAZO, \"firma no válida para este nodo\")",
     "    if excedida:\n        raise Parada(RECHAZO, \"firma no válida para este nodo\")",
     f"{T}::test_firma_de_otra_clave_se_rechaza_y_no_toca_nada {T}::test_contenido_cambiado_tras_firmar_se_rechaza "
     f"{T}::test_firma_que_no_es_firma_se_rechaza"),
    ("E2: la bóveda firma con otro espacio de nombres", "boveda/nodos_config.py",
     '"-n", of.ESPACIO_FIRMA, ruta_msg', '"-n", "otro-espacio", ruta_msg',
     f"{N}::test_punta_a_punta_la_boveda_firma_y_el_nodo_acepta {N}::test_el_transporte_ssh_manda_el_verbo_y_lee_la_confirmacion"),
    ("E3: el CT no se comprueba contra los límites", "boveda/conectores/orden_forzada.py",
     '        if not guest_en_limites(l, ct):', "        if False:",
     f"{T}::test_ct_fuera_de_los_limites_se_rechaza"),
    ("E4: la raíz se compara por cadena, no por directorio", "boveda/conectores/orden_forzada.py",
     'if not ruta_ok(ruta) or not any(ruta.startswith(r + "/") or (igual and ruta == r) for r in raices):', 'if not ruta_ok(ruta) or not any(ruta.startswith(r) or (igual and ruta == r) for r in raices):',
     f"{T}::test_ruta_de_hermano_con_prefijo_parecido_se_rechaza"),
    ("E5: un enlace que sale de la raíz no se resuelve", "boveda/conectores/orden_forzada.py",
     "        real = os.path.realpath(ruta)", "        real = ruta",
     f"{T}::test_enlace_que_sale_de_los_limites_se_rechaza"),
    ("E6: `..` y rutas relativas admitidas (ambas capas)", "boveda/conectores/orden_forzada.py",
     (
         "    if not ruta_ok(ruta) or not isinstance(modo, str) or not MODO_CFG.fullmatch(modo):",
         '        if not ruta_ok(ruta) or not any(ruta.startswith(r + "/") or (igual and ruta == r) for r in raices):',
     ),
     (
         "    if not isinstance(modo, str) or not MODO_CFG.fullmatch(modo):",
         '        if not any(ruta.startswith(r + "/") or (igual and ruta == r) for r in raices):',
     ),
     f"{T}::test_ruta_con_dotdot_o_barras_dobles_se_rechaza {T}::test_ruta_relativa_se_rechaza"),
    ("E7: el registro no se limita a los límites (escritura arbitraria como root)", "boveda/conectores/orden_forzada.py",
     '    for clave in ("postfix_mapa", "registro", "cerrojo"):\n        if clave in c:\n            dentro_del_nodo(',
     '    for clave in ("postfix_mapa", "cerrojo"):\n        if clave in c:\n            dentro_del_nodo(',
     f"{T}::test_registro_fuera_de_los_limites_se_rechaza"),
    ("E8: una serie igual a la instalada se acepta", "boveda/conectores/orden_forzada.py",
     'if nueva["serie"] <= actual.get("serie", -1):', 'if nueva["serie"] < actual.get("serie", -1):',
     f"{T}::test_serie_igual_o_menor_se_rechaza {T}::test_reenviar_una_configuracion_ya_superada_se_rechaza"),
    ("E9: el contenido firmado sin tope de tamaño", "boveda/conectores/orden_forzada.py",
     "    if not contenido or len(contenido) > TOPE_NUEVA_CONFIG or not firma or len(firma) > TOPE_FIRMA:",
     "    if not contenido or not firma:",
     f"{T}::test_contenido_mayor_que_el_tope_se_rechaza"),
    ("E10: el envoltorio se lee sin tope", "boveda/conectores/orden_forzada.py",
     "        if len(entrada) > tope:", "        if False:",
     f"{T}::test_envoltorio_mayor_que_el_tope_se_corta"),
    ("E11: un nodo sin límites ni firmante acepta configuraciones", "boveda/conectores/orden_forzada.py",
     "    if not (os.path.lexists(ruta_limites) and os.path.lexists(ruta_firmante)):",
     "    if False:",
     f"{T}::test_nodo_sin_limites_o_firmante_se_niega"),
    ("E12: los binarios de fuera del sistema se admiten", "boveda/conectores/orden_forzada.py",
     "    # Los binarios que corren como root: solo los del sistema, nunca un directorio que pueda escribir la bóveda.\n"
     "    if \"ruta_binarios\" in c:\n        ajenos = [p for p in c[\"ruta_binarios\"].split(\":\") if p not in RUTA_BINARIOS_DEFECTO.split(\":\")]\n"
     "        if ajenos:",
     "    # Los binarios que corren como root: solo los del sistema, nunca un directorio que pueda escribir la bóveda.\n"
     "    if \"ruta_binarios\" in c:\n        ajenos = [p for p in c[\"ruta_binarios\"].split(\":\") if p not in RUTA_BINARIOS_DEFECTO.split(\":\")]\n"
     "        if False:",
     f"{T}::test_binarios_de_fuera_del_sistema_se_rechazan"),
    ("E13: no se guarda la copia previa", "boveda/conectores/orden_forzada.py",
     "        _escribir_atomico(ruta_config + CONFIG_PREVIA_SUFIJO, anterior, 0o600)", "        pass",
     f"{T}::test_configuracion_firmada_buena_se_acepta_y_deja_la_anterior"),
    ("E14: la firma se hace sin comprobar tmpfs (la clave puede ir a disco)", "boveda/nodos_config.py",
     "    if not _en_tmpfs(base_tmp):", "    if False:",
     f"{N}::test_firmar_solo_en_tmpfs"),
    ("E15: se firma sin identidad", "boveda/nodos_config.py",
     "    ids = _identidad(identidad)", "    ids = _identidad(identidad) if identidad else []",
     f"{N}::test_firmar_sin_identidad_no_firma"),
    ("E16: la pendiente en claro no se borra", "boveda/nodos_config.py",
     "    _borrar(str(pendiente))", "    pass",
     f"{N}::test_la_clave_no_queda_en_claro_tras_cifrar"),
    ("E17: el instalador duplica su línea de authorized_keys", "boveda/conectores/instalar_nodo.py",
     "            if not hecho:\n                salida.append(nueva)     # sustituye la primera; las repetidas se quitan", "            if False:\n                salida.append(nueva)     # sustituye la primera; las repetidas se quitan",
     f"{T}::test_instalar_es_idempotente_y_no_toca_otras_lineas {T}::test_la_linea_propia_queda_en_su_sitio_al_repetir"),
    ("E18: el instalador pierde otra línea de authorized_keys", "boveda/conectores/instalar_nodo.py",
     "    for linea in lineas:", "    for linea in lineas[:-1]:",
     f"{T}::test_instalar_es_idempotente_y_no_toca_otras_lineas"),
    ("E19: el instalador cambia un firmante ya fijado", "boveda/conectores/instalar_nodo.py",
     'raise ErrorInstalacion("ya hay otro firmante fijado en este nodo: no se cambia desde aquí")', "pass",
     f"{T}::test_instalar_no_cambia_un_firmante_ya_fijado"),
    ("E20: el instalador amplía sin mirar la configuración instalada", "boveda/conectores/instalar_nodo.py",
     'no se cambia desde aquí")\n    cfg_inicial = None\n    if os.path.exists(ruta_cfg):\n        cfg_actual = _leer_json(ruta_cfg, "la configuración instalada")\n'
     '        try:\n            of.validar_configuracion(cfg_actual)\n            of.comprobar_limites(cfg_actual, limites)\n'
     '        except of.ConfiguracionNoValida as e:\n            raise ErrorInstalacion(f"la configuración instalada no cabe en los límites nuevos: {e}")\n    else:\n        '
     'cfg_inicial = {"version": 1, "serie": 0, "nodo": nodo,',
     'no se cambia desde aquí")\n    cfg_inicial = None\n    if os.path.exists(ruta_cfg):\n        cfg_actual = _leer_json(ruta_cfg, "la configuración instalada")\n'
     '        try:\n            of.validar_configuracion(cfg_actual)\n            of.comprobar_limites(cfg_actual, limites)\n'
     '        except of.ConfiguracionNoValida as e:\n            pass\n    else:\n        '
     'cfg_inicial = {"version": 1, "serie": 0, "nodo": nodo,',
     f"{T}::test_instalar_no_amplia_si_la_configuracion_instalada_no_cabe"),
    ("E21: el instalador reduce los límites en vez de ampliarlos", "boveda/conectores/instalar_nodo.py",
     'sorted(set(previos.get("raices", [])) | set(raices))', "sorted(set(raices))",
     f"{T}::test_instalar_amplia_los_limites_y_no_los_reduce"),
    ("E22: el cliente acepta cualquier confirmación del nodo", "boveda/conectores/operaciones.py",
     "        if not re.fullmatch(r\"serie [0-9]{1,16} huella [0-9a-f]{16}\", texto):",
     "        if False:",
     f"{N}::test_una_confirmacion_que_no_es_la_del_nodo_se_rechaza"),
]
