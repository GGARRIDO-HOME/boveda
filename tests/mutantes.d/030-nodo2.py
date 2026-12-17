# Mutantes de la segunda ronda de la revisión de la 0.3.0, lado NODO: N1 (IP de from=), N3 (raíces y lista negra),
# N4 (comprobación por escritura), N9 (DNS y código en el guion) y N10 (criterio de funnel). Misma forma que
# tests/mutantes.py: (nombre, fichero, viejo, nuevo, pruebas). Cada control nuevo tiene aquí su mutante y su prueba.
A = "tests/test_arranque_nodo.py::"
P = "tests/test_arranque_proxmox.py::"
C = "tests/test_configuracion_firmada.py::"
N = "tests/test_escritura_nodo_enlace_tardio.py::"
R = "tests/test_raices_sistema.py::"
I = "tests/test_instalar_nodo_ip.py::"
F = "tests/test_funnel.py::"
G = "empaquetado/arranque-proxmox.sh"
OF = "boveda/conectores/orden_forzada.py"
IN = "boveda/conectores/instalar_nodo.py"
FN = "boveda/funnel.py"

MUTANTES = [
    # ── N1: la IP de from= ──────────────────────────────────────────────────────────────────────────────
    ("R2-N1a: la primera barrera de la IP no mira la forma (solo ipaddress)", IN,
     "    if not isinstance(ip, str) or not IP_FORMA.fullmatch(ip):",
     "    if not isinstance(ip, str):",
     f"{I}test_ip_con_caracteres_ajenos_se_niega_en_la_primera_barrera"),
    ("R2-N1b: la forma de la IP admite identificador de zona (%)", IN,
     'IP_FORMA = re.compile(r"[0-9A-Fa-f:.]{2,45}")',
     'IP_FORMA = re.compile(r"[0-9A-Fa-f:.%a-z0-9]{2,45}")',
     f"{I}test_ip_con_caracteres_ajenos_se_niega_en_la_primera_barrera"),
    ("R2-N1c: la línea de authorized_keys se escribe sin la expresión cerrada", IN,
     "    if not (LINEA_AK_LIBRE if libre else LINEA_AK).fullmatch(nueva):",
     "    if False:",
     f"{I}test_la_linea_cerrada_niega_una_ip_que_pasara_la_primera_barrera"),
    ("R2-N1d: from= toma la IP que dice el CT, no la que ve el nodo", G,
     "IP_CT=$(ip_del_nodo)",
     "IP_CT=${IP_CIDR%/*}",
     f"{P}test_dhcp_si_el_nodo_ve_otra_ip_que_el_ct_se_niega {A}test_from_de_authorized_keys_es_la_ip_que_ve_el_nodo_con_el_instalador_real"),
    ("R2-N1e: lo que dice el CT no se comprueba que tenga forma IPv4/NN", G,
     '[[ $IP_CIDR =~ $re_cidr ]] || fallo "el CT $CTID devolvió una dirección que no es IPv4/NN"',
     "true || fallo \"el CT $CTID devolvió una dirección que no es IPv4/NN\"",
     f"{P}test_ip_que_devuelve_el_ct_con_comillas_o_saltos_se_niega_antes_del_instalador"),
    ("R2-N1f: el nodo no compara la IP que ve con la que dice el CT", G,
     '[ "$IP_CT" = "${IP_CIDR%/*}" ] || fallo',
     "true || fallo",
     f"{P}test_dhcp_si_el_nodo_ve_otra_ip_que_el_ct_se_niega"),
    ("R2-N1g: IP fija sin mirar la configuración del CT (pct config)", G,
     '    if [ "$linea" = "$IP" ]; then echo "${IP%/*}"; fi',
     '    echo "${IP%/*}"',
     f"{P}test_ip_fija_que_la_configuracion_del_ct_no_confirma_se_niega"),

    # ── N3: raíces de sistema y lista negra ─────────────────────────────────────────────────────────────
    ("R2-N3a: /etc vuelve a admitirse como raíz de límites", OF,
     '    if not ruta_ok(valor) or valor == "/" or bloqueada(valor, nodo) or _raiz_del_sistema(valor):',
     '    if not ruta_ok(valor) or valor == "/" or bloqueada(valor, nodo) or (_raiz_del_sistema(valor) and valor != "/etc"):',
     f"{R}test_raiz_del_sistema_o_su_padre_no_se_admite"),
    ("R2-N3b: /usr/local/bin sale de la lista negra del nodo", OF,
     '"/usr/local/bin", "/usr/local/sbin",\n)\nLISTA_NEGRA_CT = (',
     '"/usr/local/sbin",\n)\nLISTA_NEGRA_CT = (',
     f"{R}test_lista_negra_ampliada_con_lo_de_la_revision"),
    ("R2-N3c: la lista negra de los CT pierde /etc/apt", OF,
     '    "/etc/passwd", "/etc/shadow", "/etc/group",\n    # Lo mismo que en el nodo: en un CT el root también es root.\n    "/etc/logrotate.d", "/etc/apt", ',
     '    "/etc/passwd", "/etc/shadow", "/etc/group",\n    # Lo mismo que en el nodo: en un CT el root también es root.\n    "/etc/logrotate.d", ',
     f"{C}test_ruta_de_ct_en_la_lista_negra_se_rechaza"),
    ("R2-N3d: un padre de una entrada bloqueada se admite como raíz", OF,
     "    return any(_dentro(p, raiz) for p in concretas)",
     "    return any(p == raiz for p in concretas)",
     f"{R}test_raiz_del_sistema_o_su_padre_no_se_admite"),
    ("R2-N3e: el CT vuelve a tener /etc como raíz por defecto", G,
     "RAICES=/opt,/srv,/etc/postfix,/etc/ssl/private",
     "RAICES=/opt,/etc,/srv",
     f"{P}test_instalar_nodo_recibe_el_contrato {R}test_raices_por_defecto_del_ct_son_validas_y_no_incluyen_etc_entero"),

    # ── N4: comprobación por escritura ──────────────────────────────────────────────────────────────────
    ("R2-N4a: en cada operación del nodo no se vuelve a comprobar la ruta", OF,
     "        comprobar_fichero_nodo(args[1], _raices_nodo(ruta_config))",
     "        pass",
     f"{N}test_enlace_creado_despues_de_configurar_no_lleva_la_escritura_fuera {N}test_directorio_convertido_en_enlace_no_crea_ficheros_fuera"),
    ("R2-N4b: un componente de otro dueño se admite", OF,
     "        if st.st_uid not in duenos or escribible_por_otros:",
     "        if escribible_por_otros:",
     f"{N}test_componente_de_otro_dueno_se_rechaza"),
    ("R2-N4c: un componente escribible por otros se admite", OF,
     "        escribible_por_otros = st.st_mode & 0o022 and not (stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX)",
     "        escribible_por_otros = False",
     f"{N}test_componente_escribible_por_otros_se_rechaza_salvo_sticky"),
    ("R2-N4d: la ruta resuelta no se mira contra las raíces del nodo", OF,
     '    if not any(resuelta.startswith(os.path.realpath(r) + "/") for r in raices_nodo):',
     "    if False:",
     f"{N}test_enlace_creado_despues_de_configurar_no_lleva_la_escritura_fuera {N}test_leer_tambien_se_comprueba_en_el_nodo "
     "tests/test_031_nodo_enlaces.py::test_fichero_fuera_de_las_raices_sin_enlaces_se_rechaza"),
    ("R2-N4e: no se comprueba la lista negra en el nodo antes de operar (ruta ni resuelta)", OF,
     "    if not maquina and (bloqueada(ruta, nodo=True) or bloqueada(resuelta, nodo=True)):",
     "    if False:",
     f"{N}test_enlace_a_zona_bloqueada_despues_de_configurar_se_niega_al_leer {N}test_enlace_a_zona_bloqueada_se_niega_aunque_la_raiz_la_contenga "
     "tests/test_031_nodo_enlaces.py::test_lista_negra_en_el_nodo_se_niega_aunque_la_raiz_la_contenga"),
    ("R2-N4f: _permiso_fichero no niega la lista negra al operar (solo al configurar)", OF,
     '    if objetivo == "nodo" and contenedor is None and bloqueada(ruta, nodo=True):',
     "    if False:",
     f"{N}test_permisos_niega_una_ruta_bloqueada_aunque_la_configuracion_la_liste"),

    # ── N9: DNS y código antes de imprimirlos ───────────────────────────────────────────────────────────
    ("R2-N9a: el nombre DNS se imprime sin filtrar", G,
     "[[ $DNS =~ $re_dns ]] || fallo",
     "[[ $DNS =~ .* ]] || fallo",
     f"{P}test_dns_con_secuencias_de_escape_no_se_imprime"),
    ("R2-N9b: el código se imprime sin filtrar", G,
     "[[ $CODIGO =~ $re_codigo ]] || fallo",
     "[[ $CODIGO =~ .* ]] || fallo",
     f"{P}test_codigo_con_escapes_o_con_caracteres_fuera_del_alfabeto_no_se_imprime {P}test_codigo_fuera_del_alfabeto_no_se_imprime"),

    # ── N10: criterio único de funnel ───────────────────────────────────────────────────────────────────
    ("R2-N10a: el criterio de funnel no baja a los niveles anidados", FN,
     "            if hay_funnel(valor):\n                return True",
     "            if False:\n                return True",
     f"{F}test_vectores_de_hay_funnel {A}test_funnel_anidado_en_el_estado_de_serve_se_niega"),
    ("R2-N10b: un mapa «host:puerto» -> bool no se mira por dentro (AllowFunnel:{h:true} no cuenta)", FN,
     "    if isinstance(valor, dict):\n        return any(_hay_true(v) for v in valor.values())",
     "    if isinstance(valor, dict):\n        return False",
     f"{F}test_vectores_de_hay_funnel {A}test_criterio_de_funnel_del_guion"),
    ("R2-N10d: un true dentro de una lista bajo una clave Funnel no cuenta", FN,
     "    if isinstance(valor, list):\n        return any(_hay_true(v) for v in valor)",
     "    if isinstance(valor, list):\n        return False",
     f"{F}test_vectores_de_hay_funnel {A}test_criterio_de_funnel_del_guion"),
    ("R2-N10e: un estado ilegible se toma por vacío (falla abierto)", FN,
     '    except (TypeError, ValueError, RecursionError):\n        raise ValueError("el estado de tailscale serve no es JSON")',
     "    except (TypeError, ValueError, RecursionError):\n        return {}",
     f"{F}test_entrada_ilegible_o_que_no_es_objeto_falla_cerrado {A}test_estado_de_serve_que_no_es_json_falla_cerrado"),
    ("R2-N10c: solo cuenta la clave «AllowFunnel», no cualquiera que contenga «Funnel»", FN,
     '            if isinstance(clave, str) and "Funnel" in clave and _hay_true(valor):',
     '            if isinstance(clave, str) and clave == "AllowFunnel" and _hay_true(valor):',
     f"{F}test_vectores_de_hay_funnel {A}test_criterio_de_funnel_del_guion"),
]
