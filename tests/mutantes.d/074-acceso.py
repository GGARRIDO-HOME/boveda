# Mutantes de la 0.7.4: «Darle acceso directo» a un CT por su nodo (`dar_acceso` del receptor, el cliente, el motor,
# la web y el instalador que se queda en el nodo). Misma forma que tests/mutantes.py.
T = "tests/test_074_acceso.py::"
OF = "boveda/conectores/orden_forzada.py"
OP = "boveda/conectores/operaciones.py"
DW = "boveda/destinos_web.py"

# Quitados por equivalentes: «dar_acceso en una máquina» (tipo_de_guest ya rechaza `local`) y «el cliente acepta una
# clave de servidor que no es ed25519» (linea_autorizable ya rechaza lo que no tiene su tipo dentro, y el receptor solo
# devuelve ed25519).
MUTANTES = [
    ("074: dar_acceso en una VM", OF,
     '    if tipo_de_guest(limites, ct) != "ct":', "    if False:",
     f"{T}test_dar_acceso_se_niega"),
    ("074: dar_acceso con una clave con opciones", OF,
     '        raise Parada(RECHAZO, "eso no es una clave pública «tipo blob» sin opciones")\n    raices = ',
     '        pass\n    raices = ',
     f"{T}test_dar_acceso_se_niega"),
    ("074: dar_acceso pone otro from= en el CT", OF,
     "    desde = _desde_de_la_boveda(ruta_config)", '    desde = "192.0.2.1"',
     f"{T}test_dar_acceso_instala_el_receptor_con_lo_que_el_nodo_permite"),
    ("074: dar_acceso amplía las raíces", OF,
     '[nombre, desde, ",".join(raices)]', '[nombre, desde, ",".join([*raices, "/opt"])]',
     f"{T}test_dar_acceso_instala_el_receptor_con_lo_que_el_nodo_permite"),
    ("074: dar_acceso se fía de cualquier clave de servidor", OF,
     '    if len(clave) != 2 or clave[0] != "ssh-ed25519" or not linea_autorizable(" ".join(clave).encode()):',
     "    if len(clave) != 2:",
     f"{T}test_dar_acceso_no_se_fia_de_la_clave_de_servidor_que_da_el_ct"),
    ("074: dar_acceso no dice lo que le falta al CT", OF,
     "    if rc in FALTA_EN_EL_CT:", "    if False:",
     f"{T}test_dar_acceso_dice_lo_que_le_falta_al_ct"),
    ("074: dar_acceso sin la línea de la bóveda en el nodo", OF,
     '    raise Parada(NO_EXISTE, "este nodo no tiene la línea de la bóveda en authorized_keys de root")',
     '    return "192.0.2.1"',
     f"{T}test_dar_acceso_sin_la_linea_de_la_boveda_en_el_nodo"),
    ("074: el cliente acepta cualquier versión del receptor", OP,
     're.fullmatch(r"[0-9.]{1,20}", d["receptor"])', "True",
     f"{T}test_el_cliente_comprueba_lo_que_devuelve_dar_acceso"),
    ("074: la web da acceso a lo que no es un CT", DW,
     '    if m is None or m.get("tipo") != "CT" or not m.get("nodo"):', "    if m is None:",
     f"{T}test_la_web_no_da_acceso_a_lo_que_no_vale"),
    ("074: la web da de alta con el nombre de un nodo", DW,
     "        if nombre in DS.ocupados(_estado()) or nombre in DS.cargar(_estado()):", "        if False:",
     f"{T}test_la_web_no_da_acceso_a_lo_que_no_vale"),
    ("074: el nodo no se queda con el instalador", "boveda/conectores/instalar_nodo.py",
     "    # 0.7.4: el instalador también se queda en el nodo: «Darle acceso directo» lo lleva desde aquí a un CT.\n"
     '    for nombre_f, origen in (("orden_forzada.py", of.__file__), ("instalar_nodo.py", os.path.abspath(__file__))):',
     '    for nombre_f, origen in (("orden_forzada.py", of.__file__),):',
     f"{T}test_la_instalacion_del_nodo_deja_el_instalador"),
    ("074: el motor no valida el nombre del destino", "boveda/motor/nodos.py",
     '            or not op.of.VALIDOS["destino"](args[2]):', "            or False:",
     f"{T}test_el_motor_valida_la_peticion"),
]
