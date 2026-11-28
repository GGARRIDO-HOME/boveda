# Mutantes de la 0.4, fase 3: máquinas por ssh o local (docs/MAQUINAS.md). Pruebas en tests/test_040_maquinas.py.
T = "tests/test_040_maquinas.py::"

MUTANTES = [
    ("042-01: ssh de una máquina sin validar (opción inyectada)", "boveda/motor/datos.py",
     "    if not isinstance(ssh, str) or not SSH_OK.match(ssh):", "    if not isinstance(ssh, str):",
     f"{T}test_maquina_mal_declarada_no_vale"),
    ("042-02: sin «--» antes de la máquina", "boveda/conectores/proxmox.py",
     '        return [self.ssh, *self.opciones, *puerto, "--", m.ssh]', '        return [self.ssh, *self.opciones, *puerto, m.ssh]',
     f"{T}test_por_ssh_con_usuario_y_puerto"),
    ("042-03: el puerto declarado no se usa", "boveda/conectores/proxmox.py",
     '        puerto = ["-p", str(m.puerto)] if m.puerto else []', "        puerto = []",
     f"{T}test_por_ssh_con_usuario_y_puerto"),
    ("042-04: la web acepta una máquina no declarada", "boveda/seguridad.py",
     "    if s not in maquinas:\n        raise EntradaInvalida(f\"La máquina", "    if False:\n        raise EntradaInvalida(f\"La máquina",
     f"{T}test_la_web_admite_ct_o_maquina_declarada {T}test_programa_nuevo_en_una_maquina"),
    ("042-05: los agentes usan máquinas con nombre", "boveda/agentes.py",
     "    if not str(ct).isdigit():\n        return True", "    if False:\n        return True",
     f"{T}test_los_agentes_no_usan_maquinas_con_nombre"),
    ("042-06: el desplegador acepta cualquier texto como destino", "boveda/motor/paquete.py",
     "        if not MAQUINA_ARG.fullmatch(s):", "        if not s:",
     f"{T}test_el_desplegador_recibe_ct_o_maquina"),
    # 042-07 (una máquina con número) se quitó: es equivalente desde que el nombre tiene que cumplir MAQUINA_OK
    # (empieza por letra), que ya rechaza un número. La comprobación se queda por su mensaje más claro.
]

MUTANTES += [
    ("042-08: local toca el estado de la bóveda", "boveda/conectores/proxmox.py",
     "            if contenedor is None:\n                _fuera_de_la_boveda(gargs)\n", "",
     f"{T}test_local_no_toca_el_estado_ni_las_claves"),
    ("042-09: local sigue los enlaces sin resolverlos", "boveda/conectores/proxmox.py",
     "            real = os.path.realpath(a)", "            real = a",
     f"{T}test_local_no_toca_el_estado_ni_las_claves"),
    ("042-10: local hereda el entorno del motor", "boveda/conectores/proxmox.py",
     "        if not self._local(lugar):\n            return None\n        return {k:",
     "        if True:\n            return None\n        return {k:",
     f"{T}test_local_no_hereda_la_identidad"),
    ("042-11: una máquina tapa un nodo", "boveda/motor/datos.py",
     "        if nombre in ocupados:", "        if False:",
     f"{T}test_una_maquina_no_tapa_un_nodo_ni_un_host"),
    ("042-12: agentes: int() sobre una máquina (500 en vez de Prohibido)", "boveda/agentes.py",
     '        ct = d["ct"]                 # un CT', '        ct = int(d["ct"])  # un CT',
     f"{T}test_agente_con_programa_en_maquina_es_prohibido_no_500"),
]

MUTANTES += [
    ("044-01: boveda.yaml no se vigila (máquinas y bases cambian sin aceptar)", "boveda/motor/paquete.py",
     '"ops/", ".sops.yaml", "boveda.yaml", ".githooks/"', '"ops/", ".sops.yaml", ".githooks/"',
     "tests/test_040_demo.py::test_cambiar_boveda_yaml_desancla"),
    ("044-02: la tabla de roles vuelve a no exigir postgres_ct", "boveda/motor/rotacion/rotar_clave_bd.py",
     "    if not ct:\n        raise _datos.ErrorDatos(", "    if False:\n        raise _datos.ErrorDatos(",
     f"{T}test_sin_bases_de_datos_no_hay_roles"),
]
