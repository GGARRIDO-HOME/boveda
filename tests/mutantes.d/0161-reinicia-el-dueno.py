# Mutantes de rotar la clave de un servicio que reinicia su dueño (0.16.1).
T = "tests/test_0161_reinicia_el_dueno.py::"
MUTANTES = [
    ("rotar pide el reinicio de un servicio que reinicia su dueño", "boveda/motor/rotacion/boveda_cli.py",
     "if f\"{s}@CT{c}\" not in suyos]", "if True]", T + "test_rotar_reinicia_solo_los_que_le_tocan_y_termina"),
    ("rotar prueba el valor nuevo contra un proceso sin reiniciar", "boveda/motor/rotacion/boveda_cli.py",
     "if not suyos and not funciona_tras_arrancar", "if not funciona_tras_arrancar",
     T + "test_rotar_reinicia_solo_los_que_le_tocan_y_termina"),
    ("tras rotar, el proceso viejo cuenta como deriva", "boveda/motor/rotacion/boveda_cli.py",
     "secreto=nombre, recien=True", "secreto=nombre", T + "test_rotar_reinicia_solo_los_que_le_tocan_y_termina"),
    ("rotar.py deshace la rotación de un servicio sin reiniciar", "boveda/motor/rotacion/rotar.py",
     "    mal, sin = mirar_vivo(cts, nombre, recien=True)\n    if mal:\n        revertir(",
     "    mal, sin = mirar_vivo(cts, nombre)\n    if mal:\n        revertir(", T + "test_rotar_py_tampoco_lo_deshace"),
    ("la pasada de cada día calla que un proceso corre con lo viejo", "boveda/motor/verificacion/vivo.py",
     "if RECIEN in sys.argv else set()", "if True else set()", T + "test_la_comprobacion_de_cada_dia_si_dice_que_corre_con_lo_viejo"),
    ("un valor que no llegó al fichero se da por pendiente", "boveda/motor/verificacion/vivo.py",
     "if real is not None and not vault.coincide(clave, real, plantilla, tolerante=fmt == \"env_ml\"):", "if False:",
     T + "test_si_el_valor_no_llego_al_fichero_es_un_fallo"),
    ("la web no dice que falta reiniciar", "boveda/app.py",
     "    suyos = los_reinicia_su_dueno(nombre)\n    if suyos:\n", "    suyos = los_reinicia_su_dueno(nombre)\n    if False:\n",
     T + "test_la_web_dice_que_falta_reiniciar"),
]
