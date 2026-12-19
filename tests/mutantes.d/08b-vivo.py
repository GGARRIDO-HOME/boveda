# Mutantes de la 0.8.11: «Comprobar los destinos» con varios programas por CT y PEM en un .env (vivo.py).
T = "tests/test_0811_vivo.py::"
VI = "boveda/motor/verificacion/vivo.py"

MUTANTES = [
    ("0811: el secundario se busca en el .env del principal", VI,
     '    return fichero or rutas.get((str(ct), servicio)) or rutas.get(str(ct))',
     '    return fichero or rutas.get(str(ct))',
     f"{T}test_la_variable_de_un_secundario_se_busca_en_su_fichero {T}test_la_ruta_de_cada_programa"),
    ("0811: un PEM escapado en un .env vuelve a ser DISTINTO", VI,
     '                        if vault.coincide(clave, real, plantilla, tolerante=fmt == "env_ml"):',
     '                        if vault.coincide(clave, real, plantilla, tolerante=False):',
     f"{T}test_un_pem_escapado_en_un_env_es_el_mismo_valor"),
    ("0812: el nodo mismo vuelve a pedir `vivo`", VI,
     '    if lugar.objetivo == _op.CERROJO_NODO:', '    if False:',
     f"{T}test_el_sasl_passwd_del_nodo_se_lee_sin_pedir_vivo"),
]
