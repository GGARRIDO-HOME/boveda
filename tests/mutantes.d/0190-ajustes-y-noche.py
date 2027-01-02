# Mutantes de las propuestas de ajustes y de la comprobación nocturna que dice qué cambió (0.19.0).
A, N = "tests/test_0190_ajustes.py::", "tests/test_0190_noche.py::"
AG, AGW, W = "boveda/agentes.py", "boveda/agentes_web.py", "boveda/app.py"
AV, C, SC = "boveda/avisos_web.py", "boveda/comparar.py", "boveda/motor/sin_clave.py"
RECHAZA, VE = A + "test_lo_que_no_es_un_ajuste_se_rechaza_sin_repetirlo", A + "test_se_ve_el_valor_de_ahora_y_se_guarda_lo_que_se_vio"
SUELTO, GUARDA = N + "test_un_fichero_suelto_solo_cuenta_si_lo_de_la_boveda_ha_cambiado", N + "test_solo_se_guarda_lo_que_se_vio_y_no_es_un_secreto"
HUELLA, NOMBRES = N + "test_un_secreto_se_reconoce_por_su_huella_tambien_dentro_de_un_texto", N + "test_el_motor_dice_nombres_y_nunca_valores"
MUTANTES = [
    # propuestas
    ("0.19 un ajuste pisa la variable de un secreto", AG, "        if var in secretas:", "        if False:", RECHAZA),
    ("0.19 una clave entra como ajuste", AG, '        if parece_clave(x["valor"]):', "        if False:", RECHAZA),
    ("0.19 un ajuste admite cualquier texto", AG, '        if not VALOR_PLANO.fullmatch(x["valor"]):', "        if False:", RECHAZA),
    ("0.19 un salto de línea al final de un ajuste", AG, 'VALOR_PLANO.fullmatch(x["valor"])', 'VALOR_PLANO.match(x["valor"])', RECHAZA),
    ("0.19 sin tope de ajustes", AG, "not 1 <= len(lista) <= MAX_VARIABLES", "not 1 <= len(lista)", RECHAZA),
    ("0.19 un ajuste repetido", AG, '        if var in {o["variable"] for o in out}:', "        if False:", RECHAZA),
    ("0.19 ajustes en una máquina vetada", AG, '''        if ct_prohibido(d["ct"], despliegues, fijos, topo):
            raise Prohibido()
        return {"programa": svc, "ajustes"''', '''        if False:
            raise Prohibido()
        return {"programa": svc, "ajustes"''', A + "test_la_plantilla_y_la_maquina_mandan"),
    ("0.19 ajustes sin plantilla", AG, "    if plantilla is None:\n", "    if False:\n", A + "test_la_plantilla_y_la_maquina_mandan"),
    ("0.19 al revisar no se vuelve a mirar si es un secreto", AGW, 'A.valor_de_configuracion(x["valor"])', 'x["valor"]', A + "test_un_valor_que_entro_en_la_boveda_despues_no_se_guarda_en_claro"),
    ("0.19 al revisar pisa la variable de un secreto", AGW, "        if secretas & {v for v, _ in ajustes}:", "        if False:", A + "test_si_ahora_la_rellena_un_secreto_ya_no_vale"),
    ("0.19 una propuesta que no cambia nada se aplica", AGW, "        if not cambian:", "        if False:", A + "test_lo_que_ya_es_asi_no_se_toca_y_si_no_cambia_nada_se_dice"),
    ("0.19 no se ve el valor de ahora", AGW, '"ahora": A._mostrar_valor(ahora.get(x["variable"]))', '"ahora": ""', VE),
    ("0.19 no avisa de un nombre de secreto", AGW, 'S.parece_secreto(x["variable"]) and not', "False and not", A + "test_si_por_el_nombre_parece_un_secreto_se_avisa_a_quien_decide"),
    ("0.19 tras guardar no sale «Ver y aplicar»", AGW, 'if plan["svc"] and p["tipo"] != "programa" else {}', "if False else {}", VE),
    ("0.19 la barra no vale en un ajuste", W, '%?&|~-]{1,512}$")      #', '%?&~-]{1,512}$")      #', A + "test_la_web_admite_la_barra_en_un_ajuste"),
    # la noche, en la web
    ("0.19 de noche no se guarda lo que se vio", AV, "        visto.guardar_noche(ct, bloques)\n", "", N + "test_un_ajuste_cambiado_a_mano_sale_con_su_nombre"),
    ("0.19 de noche no se pregunta quién cambió", AV, "        CMP.quien_cambio(m, ct, bloques, [", "        (lambda *x: 0)(m, ct, bloques, [", N + "test_un_ajuste_cambiado_a_mano_sale_con_su_nombre"),
    ("0.19 de noche no se mira lo que usa el proceso", AV, "        visto.guardar_filas(filas, ok=r.ok)\n", "", N + "test_el_proceso_con_lo_de_antes_tambien_se_mira"),
    ("0.19 una pasada que no miró nada borra lo de antes", AV, "        if not filas and not r.ok:", "        if False:", N + "test_si_no_se_puede_mirar_lo_que_usan_los_servicios_no_se_borra_lo_de_antes"),
    ("0.19 de noche avisa de lo que falta por aplicar", AV, 'if not x.get("nuestro")]', "if True]", N + "test_lo_que_falta_por_aplicar_no_es_una_novedad_de_la_noche"),
    ("0.19 la fecha avisa aunque esté igual", AV, "MARGEN and not _ya_comparado(ct, ruta, env, filas):", "MARGEN:", N + "test_si_el_fichero_dice_lo_mismo_su_fecha_no_importa"),
    ("0.19 un fichero que nadie ha mirado se da por bueno", AV, "    return bool(nombres) and all(x & vistas", "    return all(x & vistas", SUELTO),
    ("0.19 uno que no se pudo mirar se da por bueno", AV, ' and f.get("estado") in VISTO}', "}", SUELTO),
    ("0.19 vale la fila de otra máquina", AV, 'for f in filas if str(f.get("ct")) == ct and f.get("estado")', 'for f in filas if f.get("estado")', SUELTO),
    ("0.19 un fallo al leer borra lo que se sabía", AV, 'and not b.get("error") and b.get("veredicto") != "ERROR"]', "]", N + "test_lo_que_no_se_pudo_leer_no_borra_lo_que_se_sabia"),
    ("0.19 comparado, y dice que no se pudo mirar", AV, "            if env.get(ct):    ", "            if False:    ", N + "test_sin_la_fecha_pero_comparado_no_es_un_fallo"),
    ("0.19 lo de la noche manda sobre lo comparado después", C, "    if not noche.get(\"bloques\") or _momento", "    if not noche.get(\"bloques\") or False and _momento", N + "test_comparar_o_aplicar_despues_manda_sobre_lo_de_la_noche"),
    ("0.19 no cuenta que ya se aplicó", C, 'max(_momento(ensayo.get("cuando")), _momento(ensayo.get("entregado")))', '_momento(ensayo.get("cuando"))', N + "test_ultimo"),
    ("0.19 un servicio que no se miró de noche se pierde", C, 'if b.get("servicio") not in vistos and', "if False and", N + "test_ultimo"),
    ("0.19 una variable quitada de la máquina parece de la bóveda", C, 'nuestro = nuestro and f"{svc}:{var}" not in antes_igual', "pass", N + "test_una_variable_que_alguien_quito_de_la_maquina_si_se_avisa"),
    ("0.19 un ajuste cambiado a mano sale como de la bóveda", C, ' and q.get("ajuste"):', " and False:", N + "test_un_ajuste_cambiado_a_mano_sale_con_su_nombre"),
    ("0.19 un servicio no marca su ajuste", W, '"ajuste": "cambió en la máquina", "reiniciar"', '"reiniciar"', N + "test_un_ajuste_cambiado_a_mano_sale_con_su_nombre"),
    ("0.19 lo de la noche no se puede guardar", W, 'CMP.ultimo(ext("ensayos").leer().get(str(ct)) or {}, ext("verificacion").lugar(ct)).get("bloques", [])', '(ext("ensayos").leer().get(str(ct)) or {}).get("bloques", [])', N + "test_un_secreto_y_una_variable_de_mas_tambien"),
    ("0.19 el Resumen escribe «lOG_LEVEL»", "boveda/pendiente.py", "return frase if frase[1:2].isupper() else ", "return ", N + "test_un_ajuste_cambiado_a_mano_sale_con_su_nombre"),
    ("0.19 no dice que falta un canal", "boveda/pendiente.py", "        if halladas and not av.canales():", "        if False:", N + "test_si_encuentra_algo_y_no_hay_canal_se_dice"),
    ("0.19 dice que falta un canal y lo hay", "boveda/pendiente.py", "        if halladas and not av.canales():", "        if halladas:", N + "test_si_encuentra_algo_y_no_hay_canal_se_dice"),
    # «El de la máquina»
    ("0.19 se guarda otro valor del que se vio", W, 'if not pim or not hmac.compare_digest(request.form.get("huella", ""), ', "if False and hmac.compare_digest(\"\", ", GUARDA),
    ("0.19 una clave de la máquina se guarda como ajuste", W, "        if parece_clave(linea):", "        if False:", GUARDA),
    ("0.19 vale un servicio de otra máquina", W, 'if svc not in dep or str(dep[svc]["ct"]) != destino or str(dep[svc]["env"])', 'if svc not in dep or str(dep[svc]["env"])', N + "test_solo_un_ajuste_de_un_servicio_de_esa_maquina"),
    ("0.19 vale una variable que no es un ajuste", W, "        if var not in {v[\"var\"] for v in MT.valores_plantilla(motor().plantilla(svc) or \"\")}:", "        if False:", N + "test_solo_un_ajuste_de_un_servicio_de_esa_maquina"),
    ("0.19 quedarse con el ajuste sin desbloquear", W, "    @requiere_desbloqueo\n    @escritura()\n    def ajuste_de_la_maquina", "    @escritura()\n    def ajuste_de_la_maquina", N + "test_sin_desbloquear_no_hay_boton_ni_se_puede"),
    # el motor
    ("0.19 un secreto distinto se da por bueno", SC, "_huellas.hp(real[pos:j], ind.pimienta) == huella)", "True)", HUELLA),
    ("0.19 lo que va antes del secreto no cuenta", SC, " or not real.startswith(fijos[0]):", ":", HUELLA),
    ("0.19 lo que va detrás del secreto no cuenta", SC, "real.startswith(sigue, j) and ", "", HUELLA),
    ("0.19 un nombre raro de la máquina se repite", SC, "k if NOMBRE.fullmatch(k) else RARA", "k", NOMBRES),
    ("0.19 una variable repetida en la máquina no se nota", SC, "None if k.strip() in out else v", "v", N + "test_el_motor_con_comillas_varias_lineas_y_huellas_viejas"),
    ("0.19 con huellas viejas se acusa a un secreto", SC, "or INI in local[k] and not al_dia:", "or False:", N + "test_el_motor_con_comillas_varias_lineas_y_huellas_viejas"),
    ("0.19 las comillas de un secreto cuentan como cambio", SC, "and coincide(de_aqui[k], de_alli[k], ind):", "and False:", N + "test_el_motor_con_comillas_varias_lineas_y_huellas_viejas"),
    ("0.19 una variable de varias líneas sale cambiada", SC, "        if k in varias or ", "        if ", N + "test_el_motor_con_comillas_varias_lineas_y_huellas_viejas"),
    ("0.19 mira máquinas que no se han pedido", SC, "        if ct not in cts or ruta.startswith(KUBERNETES):", "        if ruta.startswith(KUBERNETES):", N + "test_el_motor_recorre_los_servicios_de_las_maquinas_pedidas"),
    ("0.19 el error de una máquina sale entero", SC, '({type(x).__name__})"', '({x})"', N + "test_el_motor_recorre_los_servicios_de_las_maquinas_pedidas"),
    ("0.19 sin pimienta compara igual", SC, '    if not ind.pimienta or any("pimienta" in p for p in ind.problemas):', "    if False:", N + "test_el_motor_recorre_los_servicios_de_las_maquinas_pedidas"),
]
