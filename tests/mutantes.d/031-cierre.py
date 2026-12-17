# Mutantes del cierre de la 0.3.1 (revisión de la 0.3.1, ronda 4: M3, M2, M1 y B2, más la huella de rotar-firma).
# Misma forma que tests/mutantes.py: (nombre, fichero, texto original, texto mutado, pruebas que tienen que fallar).
# Cada control nuevo tiene su mutante aquí.
C = "tests/test_031_cierre.py::"
N = "tests/test_031_nodo_rotacion.py::"
RVM = "tests/regla_version_minima.py"
CFG = "boveda/config.py"
NC = "boveda/nodos_config.py"
PR = "boveda/pasos_recuperacion.py"
NU = "boveda/nuevo.py"
IN = "boveda/conectores/instalar_nodo.py"

MUTANTES = [
    # ── M3: la regla de la versión mínima no se salta con una errata ──────────────────────────────────────────
    ("031-M3 las líneas «Seguridad» que no son exactas pasan", RVM,
     "        if CANDIDATA.match(linea) and not EXACTA.fullmatch(linea):",
     "        if False:",
     f"{C}test_una_errata_en_la_linea_de_seguridad_no_cumple {C}test_una_errata_en_una_version_anterior_tambien_cuenta"),
    ("031-M3 la marca se acepta sin mayúsculas exactas", RVM,
     'EXACTA = re.compile(r"Seguridad: (sí|no)")',
     'EXACTA = re.compile(r"Seguridad: (sí|no)", re.IGNORECASE)',
     f"{C}test_una_errata_en_la_linea_de_seguridad_no_cumple"),
    ("031-M3 una versión posterior a la 0.3.0 sin línea pasa", RVM,
     "    if _num(version) > BASE_REGLA and marca is None:",
     "    if False:",
     f"{C}test_una_version_posterior_a_la_0_3_0_sin_linea_no_cumple"),
    ("031-M3 otra versión posterior sin línea pasa", RVM,
     "        if otra is None:",
     "        if False:",
     f"{C}test_una_seccion_posterior_a_la_version_sin_linea_tampoco_cumple"),
    ("031-M3 con Seguridad: sí la mínima puede ser anterior (la de la versión actual)", RVM,
     '    if marca == "sí" and minima != etiqueta:',
     "    if False:",
     f"{C}test_con_seguridad_si_y_la_minima_en_0_3_0_no_cumple"),
    ("031-M3 dos marcas exactas en una sección pasan", RVM,
     "    if len(marcas) > 1:",
     "    if False:",
     f"{C}test_dos_marcas_exactas_en_la_seccion_no_cumplen"),

    # ── M2: el dueño del estado ───────────────────────────────────────────────────────────────────────────────
    ("031-M2 la guarda del dueño no se mira (config)", CFG,
     "    if os.geteuid() == dueno:",
     "    if True:",
     f"{C}test_rotar_firma_se_niega_si_no_es_el_dueno_y_no_escribe {C}test_kit_y_huellas_se_niegan_como_otro_usuario"),
    ("031-M2 rotar-firma no comprueba el dueño", NC,
     "            exigir_dueno_del_estado(cfg.estado)\n            datos_dir = a.datos or cfg.datos",
     "            datos_dir = a.datos or cfg.datos",
     f"{C}test_rotar_firma_se_niega_si_no_es_el_dueno_y_no_escribe"),
    ("031-M2 kit --salida no comprueba el dueño", PR,
     "    exigir_dueno_del_estado(cfg.estado)\n    falta = _falta_para_el_kit(cfg)",
     "    falta = _falta_para_el_kit(cfg)",
     f"{C}test_kit_y_huellas_se_niegan_como_otro_usuario"),
    ("031-M2 huellas regenerar no comprueba el dueño", PR,
     "    exigir_dueno_del_estado(cfg.estado)\n    if not cfg.datos or not propio.creado(cfg.diario, cfg.datos):",
     "    if not cfg.datos or not propio.creado(cfg.diario, cfg.datos):",
     f"{C}test_kit_y_huellas_se_niegan_como_otro_usuario"),
    ("031-M2 la guarda llega después de pedir la frase", PR,
     "            exigir_dueno_del_estado(cfg.estado)   # antes de pedir la frase: como root, ni eso\n",
     "",
     f"{C}test_kit_y_huellas_no_piden_la_frase_si_no_son_el_dueno"),

    # ── M1: huellas regenerar ─────────────────────────────────────────────────────────────────────────────────
    ("031-M1 un HEAD que la bóveda no escribió se confirma", PR,
     "        if not propio.head_aceptable(cfg.diario, datos, head_previo):",
     "        if False:",
     f"{C}test_un_head_que_la_boveda_no_escribio_se_niega"),
    ("031-M1 la marca de boveda.yaml basta para ser propio", PR,
     "    if not cfg.datos or not propio.creado(cfg.diario, cfg.datos):",
     "    if not cfg.datos or not propio.es_propio(cfg.diario, cfg.datos):",
     f"{C}test_una_marca_de_boveda_yaml_sin_registro_no_basta"),
    ("031-M1 huellas regenerar no toma el cerrojo del motor", PR,
     '    with _cerrojo_de_consola(cfg, "huellas regenerar"):',
     "    with contextlib.nullcontext():",
     f"{C}test_dos_escritores_no_se_pisan"),
    ("031-M1 el commit ejecuta los hooks del repo", NU,
     '"-c", "core.hooksPath=/dev/null",',
     '"-c", "core.pager=cat",',
     f"{C}test_los_hooks_del_repo_no_se_ejecutan_al_confirmar"),
    ("031-M1 el git desarmado lee la configuración global", NU,
     '"GIT_CONFIG_GLOBAL": os.devnull, ',
     "",
     f"{C}test_el_git_desarmado_no_lee_la_configuracion_global"),

    # ── B2: instalar_nodo.py ──────────────────────────────────────────────────────────────────────────────────
    ("031-B2 retirar acepta cualquier orden forzada", IN,
     "    return linea.lstrip().startswith('command=\"' + CMD_REAL + '\"')",
     "    return linea.lstrip().startswith('command=\"')",
     f"{N}test_una_clave_con_otra_orden_forzada_no_se_quita"),
    ("031-B2 retirar mira todas las claves de la línea, no la primera", IN,
     "        if clave is not None and _huella(clave[1]) == huella:",
     "        if _linea_de_la_boveda(ln) and huella in [_huella(b) for _, b in _claves_de_linea(ln)]:",
     f"{N}test_una_clave_citada_en_el_comentario_de_la_orden_no_se_quita"),
    ("031-B2 retirar puede dejar authorized_keys sin claves", IN,
     "    if not any(_es_clave(ln) for ln in nuevas) and not _es_maquina(raiz):",
     "    if False and not _es_maquina(raiz):",
     f"{N}test_retirar_no_deja_authorized_keys_sin_claves"),
    ("031-B2 reemplazar sin solape pasa", IN,
     "        if nueva not in actuales:",
     "        if False:",
     f"{N}test_reemplazar_sin_solape_se_niega {N}test_main_reemplazar_sin_solape_sale_con_2"),

    # ── rotar-firma imprime la huella de la clave nueva ───────────────────────────────────────────────────────
    ("031-huella rotar-firma no imprime la huella", NC,
     '            print(f"huella de la clave nueva: {huella} (compárala con ssh-keygen -lf de firma-nodos.pub)")',
     "            pass",
     f"{C}test_rotar_firma_imprime_la_huella_de_la_clave_nueva"),
]
