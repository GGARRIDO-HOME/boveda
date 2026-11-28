# Mutantes de la 0.4, fase 1: acceso con usuario, contraseña y passkeys (docs/ACCESO.md).
# Misma forma que tests/mutantes.py: (nombre, fichero, viejo, nuevo, pruebas). Pruebas en tests/test_040_acceso.py.
T = "tests/test_040_acceso.py::"
AC = "boveda/acceso.py"
AW = "boveda/acceso_web.py"
PK = "boveda/passkeys.py"
APP = "boveda/app.py"
CF = "boveda/config.py"

MUTANTES = [
    # ── La puerta ─────────────────────────────────────────────────────────────────────────────────────────────
    ("040-01: la puerta deja pasar sin sesión de acceso", AW,
     "    if request.endpoint in LIBRES:\n        return None\n", "    return None\n",
     f"{T}test_sin_sesion_todo_lleva_a_entrar_y_los_post_son_403"),
    ("040-02: con BOVEDA_LOGINS, la cabecera de Tailscale ya no se exige", AW,
     "        if login_ts not in permitidos:", "        if False:",
     f"{T}test_con_boveda_logins_hace_falta_tambien_la_cabecera"),
    ("040-03: la web en modo clave no llama a la puerta", APP,
     '        if cfg().acceso == "clave":\n            # 0.4', '        if False:\n            # 0.4',
     f"{T}test_sin_sesion_todo_lleva_a_entrar_y_los_post_son_403"),
    # 040-04 (la sesión de la frase sin atar a la de acceso) se quitó: es equivalente. Volver a entrar pasa siempre
    # por /entrar, que cambia la cookie por una sesión anónima, así que la frase vieja ya no se alcanza. El atado
    # queda como defensa en profundidad; test_si_la_consola_cierra_la_sesion_la_frase_no_se_hereda_al_volver vigila
    # el comportamiento.
    # ── Contraseña y sesiones ─────────────────────────────────────────────────────────────────────────────────
    ("040-05: bcrypt solo con los 72 primeros bytes (sin sha256 delante)", AC,
     '    return base64.b64encode(hashlib.sha256(contrasena.encode("utf-8")).digest())',
     '    return contrasena.encode("utf-8")[:72]',
     f"{T}test_bcrypt_cuenta_mas_alla_de_72_bytes"),
    ("040-06: un usuario pendiente (sin contraseña) entra con cualquiera", AC,
     "        return bool(hash_) and bueno", "        return bueno or not hash_",
     f"{T}test_contrasena_buena_mala_y_usuario_inexistente"),
    ("040-07: la sesión no caduca por la vida máxima", AC,
     '                       and t - s.get("creada", 0) <= DIAS_MAXIMOS * 86400\n', "",
     f"{T}test_la_sesion_tiene_vida_maxima_aunque_se_use"),
    ("040-08: cambiar la contraseña no cierra las demás sesiones", AC,
     '            u["hash"] = hash_\n            self._cerrar(d, usuario, salvo=salvo_sesion)',
     '            u["hash"] = hash_',
     f"{T}test_cambiar_contrasena_cierra_las_demas_sesiones"),
    ("040-09: el enlace no se gasta al usarlo", AC,
     '            e = d["enlaces"].pop(huella(testigo), None)', '            e = d["enlaces"].get(huella(testigo))',
     f"{T}test_el_enlace_es_de_un_solo_uso_y_caduca"),
    ("040-10: el límite de intentos por usuario no se aplica", AW,
     '    if usuario is not None:\n        origenes.append(f"usuario:{usuario}")', "    pass",
     f"{T}test_limite_de_intentos_por_usuario"),
    ("040-11: la contraseña pegada en «usuario» va a la auditoría", AW,
     '        _auditar("acceso-fallo", usuario=_usuario_auditable(usuario))',
     '        _auditar("acceso-fallo", usuario=usuario)',
     f"{T}test_la_contrasena_pegada_en_usuario_no_va_a_la_auditoria"),
    ("040-12: las sesiones anónimas comparten almacén con las de dentro", APP,
     '        ses = ext("sesiones_anon") if anonimo else ext("sesiones")', '        ses = ext("sesiones")',
     f"{T}test_un_aluvion_anonimo_no_expulsa_a_quien_esta_dentro"),
    ("040-13: cerrar las demás sesiones no bloquea su frase", AW,
     '    soltar_frases_huerfanas(usuario)\n    _auditar("acceso-cerrar-sesiones", cerradas=n)',
     '    _auditar("acceso-cerrar-sesiones", cerradas=n)',
     f"{T}test_cerrar_las_demas_bloquea_la_frase_de_esas_sesiones"),
    ("040-14: el aviso de «Mi acceso» refleja la URL", AW,
     'aviso=AVISOS.get(request.args.get("aviso", ""), ""),', 'aviso=request.args.get("aviso", ""),',
     f"{T}test_el_aviso_no_refleja_texto_de_la_url"),
    # ── Passkeys ──────────────────────────────────────────────────────────────────────────────────────────────
    ("040-15: alta de passkey sin volver a pedir la contraseña", AW,
     '    fallo = _reautenticar(usuario)\n    if fallo:\n        return jsonify(',
     '    fallo = ""\n    if fallo:\n        return jsonify(',
     f"{T}test_registrar_passkey_exige_la_contrasena"),
    ("040-16: el reto de entrada no se gasta", PK,
     "            v = self._d.pop((sid, proposito), None)", "            v = self._d.get((sid, proposito))",
     f"{T}test_el_reto_es_de_un_solo_uso {T}test_un_reto_se_toma_una_sola_vez"),
    ("040-17: el contador de firmas no se compara (comparar e intercambiar)", AC,
     "                        if int(p.get(\"contador\", 0)) != int(visto) or (contador and contador <= visto):\n"
     "                            return False\n", "",
     f"{T}test_dos_firmas_con_el_mismo_contador_no_pasan_las_dos"),
    ("040-18: borrar la passkey no cierra sus sesiones", AC,
     "            self._cerrar(d, usuario, passkey=id_)\n            return True", "            return True",
     f"{T}test_borrar_passkey_cierra_sus_sesiones"),
    ("040-19: un id de passkey raro llega al almacén", PK,
     r'    if not isinstance(id_, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", id_):',
     "    if not isinstance(id_, str) or not id_:",
     f"{T}test_id_de_passkey_solo_base64url"),
    ("040-20: BOVEDA_URL con una IP se acepta como RP ID", PK,
     '    if esquema == "https" and _es_ip(host) or esquema == "http" and host != "localhost":',
     '    if esquema == "http" and host != "localhost":',
     f"{T}test_boveda_url_que_no_sirve_para_webauthn"),
    # ── Configuración ─────────────────────────────────────────────────────────────────────────────────────────
    ("040-21: con BOVEDA_LOGINS el defecto pasa a clave (cambia instalaciones viejas)", CF,
     '                    or ("tailscale" if logins or _bool("BOVEDA_SIN_TAILSCALE", False) else "clave")),',
     '                    or "clave"),',
     f"{T}test_por_defecto_clave_y_tailscale_si_hay_logins_o_es_taller"),
]
