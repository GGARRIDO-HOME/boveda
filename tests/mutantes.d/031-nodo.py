# Mutantes de la tercera ronda de la 0.3.0 (031-nodo), lado NODO: N-C2 (enlaces en la ruta), N-C4 (raíces y lista
# negra), N-C5 (salida del guion) y N7 (fallo de pmxcfs), más la rotación desde la consola (firmante y clave SSH).
# Misma forma que tests/mutantes.py: (nombre, fichero, viejo, nuevo, pruebas). Cada control nuevo tiene aquí su mutante.
A = "tests/test_031_nodo_enlaces.py::"
R = "tests/test_031_nodo_raices.py::"
K = "tests/test_031_nodo_rotacion.py::"
G = "tests/test_031_nodo_guion.py::"
OF = "boveda/conectores/orden_forzada.py"
IN = "boveda/conectores/instalar_nodo.py"
GU = "empaquetado/arranque-proxmox.sh"

MUTANTES = [
    # ── N-C2: ningún componente de la ruta DADA puede ser un enlace ───────────────────────────────────────────
    ("031-N-C2a: el bucle mira la ruta resuelta (la versión anterior)", OF,
     '    partes = [p for p in ruta.split("/") if p]\n    componentes = ["/"] + ["/" + "/".join(partes[:i + 1]) for i in range(len(partes))]\n    for i, comp in enumerate(componentes):',
     '    partes = [p for p in resuelta.split("/") if p]\n    componentes = ["/"] + ["/" + "/".join(partes[:i + 1]) for i in range(len(partes))]\n    for i, comp in enumerate(componentes):',
     f"{A}test_enlace_intermedio_dentro_de_la_raiz_se_rechaza"),

    # ── N-C4: directorios del sistema ─────────────────────────────────────────────────────────────────────────
    # /run y /var/lib también quedan cubiertos por sus entradas de la lista negra (son padres de /run/systemd y de
    # /var/lib/dpkg). Por eso cada mutante quita ambas protecciones a la vez: la pregunta es si hay una prueba que lo vea.
    ("031-N-C4a: /run deja de ser raíz vetada (ni directorio ni entradas de la lista negra)", OF,
     (
      '"/run", "/dev", "/proc", "/sys", "/var/lib")',
      '    "/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
      '"/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/run/systemd",',
     ),
     (
      '"/dev", "/proc", "/sys", "/var/lib")',
      '    "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
      '"/etc/default", "/etc/rc.local", "/var/lib/dpkg",',
     ),
     f"{R}test_directorio_del_sistema_no_es_raiz {R}test_entrada_nueva_de_la_lista_negra_del_nodo_no_es_raiz"),
    ("031-N-C4b: /var/lib deja de ser raíz vetada (ni directorio ni entradas de su estado)", OF,
     (
      '"/run", "/dev", "/proc", "/sys", "/var/lib")',
      '    "/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
      '"/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/run/systemd",',
     ),
     (
      '"/run", "/dev", "/proc", "/sys")',
      '    "/run/systemd", "/etc/default", "/etc/rc.local",',
      '"/etc/default", "/etc/rc.local", "/run/systemd",',
     ),
     f"{R}test_directorio_del_sistema_no_es_raiz {R}test_padres_de_las_entradas_nuevas_no_son_raiz"),

    # ── N-C4: lista negra del nodo y de los CT ────────────────────────────────────────────────────────────────
    ("031-N-C4c: /run/systemd sale de la lista negra del nodo", OF,
     '"/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
     '"/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
     f"{R}test_lista_negra_del_nodo_cubre_las_rutas_nuevas {R}test_entrada_nueva_de_la_lista_negra_del_nodo_no_es_raiz"),
    ("031-N-C4d: /etc/default sale de la lista negra del nodo", OF,
     '"/run/systemd", "/etc/default", "/etc/rc.local",', '"/run/systemd", "/etc/rc.local",',
     f"{R}test_lista_negra_del_nodo_cubre_las_rutas_nuevas"),
    ("031-N-C4e: /etc/rc.local sale de la lista negra del nodo", OF,
     '"/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",',
     '"/etc/default", "/var/lib/dpkg", "/var/lib/pve-cluster",',
     f"{R}test_lista_negra_del_nodo_cubre_las_rutas_nuevas"),
    ("031-N-C4f: /var/lib/pve-cluster sale de la lista negra del nodo", OF,
     '"/var/lib/dpkg", "/var/lib/pve-cluster",\n    "/etc/boveda"', '"/var/lib/dpkg",\n    "/etc/boveda"',
     f"{R}test_lista_negra_del_nodo_cubre_las_rutas_nuevas"),
    ("031-N-C4g: /etc/default sale de la lista negra de los CT", OF,
     '"/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/run/systemd",', '"/etc/rc.local", "/var/lib/dpkg", "/run/systemd",',
     f"{R}test_lista_negra_de_los_ct_cubre_las_rutas_nuevas"),
    ("031-N-C4h: /run/systemd sale de la lista negra de los CT", OF,
     '"/var/lib/dpkg", "/run/systemd",', '"/var/lib/dpkg",',
     f"{R}test_lista_negra_de_los_ct_cubre_las_rutas_nuevas"),

    # ── N-C5: el guion no imprime lo que el CT no ha validado ────────────────────────────────────────────────
    ("031-N-C5a: la salida de los en_ct no se filtra", GU,
     r"sin_control() { LC_ALL=C tr -cd '\11\12\40-\176'; }", "sin_control() { cat; }",
     f"{G}test_sin_control_quita_escapes_retornos_y_bel_y_deja_el_texto {G}test_salida_sin_captura_del_ct_va_sin_secuencias"),
    ("031-N-C5b: la salida de error del CT va sin filtrar", GU,
     "    2> >(sin_control >&2) | sin_control", "    | sin_control",
     f"{G}test_salida_sin_captura_del_ct_va_sin_secuencias"),
    ("031-N-C5c: el enlace de Tailscale se imprime sin la expresión cerrada", GU,
     '      if [ -n "$url" ] && [[ $url =~ $re_url ]]; then', '      if [ -n "$url" ]; then',
     f"{G}test_enlace_con_escapes_no_se_imprime {G}test_enlace_de_otro_dominio_no_se_imprime"),

    # ── N7: pmxcfs y los fallos al escribir ───────────────────────────────────────────────────────────────────
    ("031-N7a: un fallo al escribir sale como traza", IN,
     "            sin_deshacer = self.deshacer()\n            raise _error_escritura(ruta, e, sin_deshacer)",
     "            sin_deshacer = self.deshacer()\n            raise e",
     f"{K}test_pmxcfs_que_no_escribe_da_error_claro_y_deshace_lo_escrito {K}test_pmxcfs_por_consola_sale_con_2_y_sin_traza"),
    ("031-N7b: un fallo no deshace lo ya escrito en la ejecución", IN,
     "            sin_deshacer = self.deshacer()\n", "            sin_deshacer = []\n",
     f"{K}test_pmxcfs_que_no_escribe_da_error_claro_y_deshace_lo_escrito {K}test_fallo_en_el_firmante_no_deja_limites_ni_orden_a_medias"),
    ("031-N7c: sin aviso de quórum para /etc/pve", IN,
     '    if "/etc/pve/" in ruta:', '    if False:',
     f"{K}test_pmxcfs_que_no_escribe_da_error_claro_y_deshace_lo_escrito"),

    # ── (a) rotación del firmante ─────────────────────────────────────────────────────────────────────────────
    ("031-R-a: reemplazar conserva las claves viejas", IN,
     "        quedan = [nueva]", "        quedan = actuales + [nueva]",
     f"{K}test_reemplazar_firmante_deja_solo_la_nueva_y_no_toca_limites_ni_serie"),
    ("031-R-b: añadir repite una clave ya presente", IN,
     "        quedan = actuales if nueva in actuales else actuales + [nueva]", "        quedan = actuales + [nueva]",
     f"{K}test_anadir_firmante_suma_y_es_idempotente"),
    ("031-R-c: reemplazar no deja rastro en syslog", IN,
     "    if registrar is not None:\n        resumen =", "    if False:\n        resumen =",
     f"{K}test_reemplazar_firmante_deja_rastro_con_huellas_y_sin_la_clave"),

    # ── (b) retirar una clave SSH por su huella ───────────────────────────────────────────────────────────────
    ("031-B-a: retirar quita todas las claves", IN,
     '        if clave is not None and _huella(clave[1]) == huella:',
     "        if True:",
     f"{K}test_retirar_quita_solo_la_linea_de_esa_clave"),
    ("031-B-b: retirar mira también líneas que no son de la orden forzada de la bóveda", IN,
     'clave = _primera_clave(ln) if _linea_de_la_boveda(ln) else None',
     'clave = _primera_clave(ln)',
     f"{K}test_retirar_quita_solo_la_linea_de_esa_clave {K}test_una_clave_con_otra_orden_forzada_no_se_quita"),
    ("031-B-c: retirar no deja rastro en syslog", IN,
     '    if registrar is not None:\n        registrar(f"clave SSH retirada', '    if False:\n        registrar(f"clave SSH retirada',
     f"{K}test_retirar_la_clave_de_la_boveda_solo_por_su_huella"),
    ("031-B-d: la huella se admite con cualquier forma", IN,
     'if not isinstance(huella, str) or not HUELLA_SHA256.fullmatch(huella):', 'if False:',
     f"{K}test_retirar_huella_con_forma_ajena_se_niega"),
]
