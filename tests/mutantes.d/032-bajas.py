# Mutantes de la 0.3.2: bajas de la cuarta ronda (revisión de la 0.3.1, ronda 4, §2): B1, B3, B5 y B6.
# Misma forma que tests/mutantes.py: (nombre, fichero, viejo, nuevo, pruebas). Pruebas en tests/test_032_bajas.py.
B = "tests/test_032_bajas.py::"
NC = "boveda/nodos_config.py"
OF = "boveda/conectores/orden_forzada.py"
AY = "boveda/ayudante.py"
PR = "boveda/pasos_recuperacion.py"

MUTANTES = [
    # ── B1: rotar-firma ───────────────────────────────────────────────────────────────────────────────────────
    ("032-B1a: un destinatario ajeno a la instalación se acepta", NC,
     "    if ajenos:\n        raise ErrorNodos(", "    if False:\n        raise ErrorNodos(",
     f"{B}test_una_clave_ajena_no_recibe_la_firma_y_no_se_toca_nada"),
    ("032-B1b: la rotación con éxito no queda en auditoría", NC,
     '            auditoria.anotar("rotar-firma", "consola", huella=huella, destinatarios=len(a.destinatario))\n', "",
     f"{B}test_rotar_firma_por_consola_audita_el_exito_con_la_huella"),
    ("032-B1c: el rechazo no queda en auditoría", NC,
     '                auditoria.anotar("rotar-firma-rechazada", "consola", motivo=str(e))\n', "",
     f"{B}test_rotar_firma_por_consola_audita_el_rechazo_sin_guardar_la_clave"),
    ("032-B1d: firmas-retiradas se crea con el umask (sin chmod ni modo)", NC,
     "        retiradas.mkdir(mode=0o700, exist_ok=True)\n        os.chmod(retiradas, 0o700)\n",
     "        retiradas.mkdir(exist_ok=True)\n",
     f"{B}test_firmas_retiradas_es_0700_aunque_el_umask_sea_0002"),
    ("032-B1e: la pública se escribe después de sustituir la clave", NC,
     ('        _escribir(estado / CLAVE_PUB, (publica + "\\n").encode("ascii"), 0o644)\n        # 3) la nueva',
      "        os.replace(nueva, activa)\n"),
     ("        # 3) la nueva",
      '        os.replace(nueva, activa)\n        _escribir(estado / CLAVE_PUB, (publica + "\\n").encode("ascii"), 0o644)\n'),
     f"{B}test_la_publica_nueva_se_escribe_antes_de_sustituir_la_clave"),
    ("032-B1f: la vieja se archiva después de sustituir la clave", NC,
     ("        _escribir(nueva, cifrado, 0o600)\n        os.replace(nueva, activa)\n",
      "        _escribir(archivo / CLAVE_AGE, activa.read_bytes(), 0o600)\n"),
     ("",
      '        _escribir(nueva, cifrado, 0o600)\n        os.replace(nueva, activa)\n        _escribir(archivo / CLAVE_AGE, activa.read_bytes(), 0o600)\n'),
     f"{B}test_un_fallo_al_archivar_no_sustituye_la_clave_activa"),
    ("032-B1g: un sello repetido sobrescribe la vieja ya archivada", NC,
     "archivo.mkdir(mode=0o700, exist_ok=False)", "archivo.mkdir(mode=0o700, exist_ok=True)",
     f"{B}test_un_sello_repetido_no_pisa_la_vieja_ya_archivada"),

    # ── B3: raíces del nodo en árboles del sistema ────────────────────────────────────────────────────────────
    ("032-B3a: /usr deja de ser árbol vetado para el nodo", OF,
     '"/dev", "/usr", "/run")', '"/dev", "/run")',
     f"{B}test_el_nodo_no_admite_raices_en_los_arboles_del_sistema"),
    ("032-B3c: /run vuelve a admitirse como raíz del nodo", OF,
     '"/proc", "/sys", "/dev", "/usr", "/run")', '"/proc", "/sys", "/dev", "/usr")',
     f"{B}test_el_nodo_no_admite_raices_en_los_arboles_del_sistema"),
    ("032-B3b: el veto mira solo la ruta dada, no la resuelta", OF,
     "        return True\n    resuelta = os.path.realpath(valor)\n    if _raiz_del_sistema(resuelta):\n        return False\n    return not any(_dentro(r, base) for r in (valor, resuelta) for base",
     "        return True\n    resuelta = os.path.realpath(valor)\n    if _raiz_del_sistema(resuelta):\n        return False\n    return not any(_dentro(r, base) for r in (valor,) for base",
     f"{B}test_una_raiz_del_nodo_que_resuelve_a_un_arbol_del_sistema_no_vale"),

    # ── B5: ramas sin prueba ──────────────────────────────────────────────────────────────────────────────────
    ("032-B5a: descargas/ se abre siguiendo un enlace", AY,
     "siguiente = os.open(parte, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)",
     "siguiente = os.open(parte, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)",
     f"{B}test_descargas_como_enlace_no_se_sigue_para_copiar_el_paquete"),
    ("032-B5b: el fetch del ayudante no comprueba los objetos", AY,
     '    "-c", "fetch.fsckObjects=true",\n]', "\n]",
     f"{B}test_el_fetch_del_ayudante_rechaza_un_objeto_mal_formado"),
    ("032-B5c: la firma del kit no se compara con la de disco", PR,
     '    if firma.exists() and miembros.get("firma-nodos.age") != firma.read_bytes():',
     "    if False:",
     f"{B}test_el_kit_con_una_firma_de_nodos_distinta_de_la_de_disco_no_se_escribe"),
    ("032-B5d: un componente escribible por el grupo se admite", OF,
     "st.st_mode & 0o022 and not", "st.st_mode & 0o002 and not",
     f"{B}test_un_componente_escribible_por_el_grupo_no_vale"),

    # ── B6: kit --salida ──────────────────────────────────────────────────────────────────────────────────────
    ("032-B6a: sin terminal se pide la frase igualmente", PR,
     "    if not _hay_terminal():", "    if False:",
     f"{B}test_sin_terminal_no_se_pide_la_frase"),
    ("032-B6b: un ErrorNodos en el kit sale con traza", PR,
     "    except (ErrorRecuperacion, ErrorConfig, nodos_config.ErrorNodos) as e:",
     "    except (ErrorRecuperacion, ErrorConfig) as e:",
     f"{B}test_kit_con_identidad_en_un_fichero_que_no_existe_sale_limpio"),
]
