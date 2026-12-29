# Mutantes de la 0.16.0: de quién es cada clave y qué servicios la usan.
R = "tests/test_0160_proveedores.py::"
P = "boveda/proveedores.py"

MUTANTES = [
    ("0160 un dominio que solo acaba igual cuela", P, 'host == d or host.endswith("." + d)', "host.endswith(d)", f"{R}test_la_direccion_se_mira_entera"),
    ("0160 una IP hace de proveedor", P, """elif not re.fullmatch(r"[0-9.:a-f]*[.:][0-9.:a-f]*", host):""", "elif True:", f"{R}test_la_direccion_se_mira_entera"),
    ("0160 el dominio .co.uk se queda corto", P, "n = 3 if len(trozos) > 2", "n = 2 if len(trozos) > 2", f"{R}test_de_donde_sale_el_proveedor"),
    ("0160 las bases de datos salen", P, 's["modo"] not in MODOS_DE_DENTRO and s["tipo"]', 's["tipo"]', f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 un identificador sale", P, 'elif s["es_secreto"] and s["modo"]', 'elif s["modo"]', f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 la clave de uno mismo sale", P, "any(d != t for d in destinos or [set()]) and ", "", f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 un trozo del nombre hace de proveedor", P, " and not any(t < d <= set(palabras) for d in destinos)]", "]", f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 la ficha no manda", P, '        if s.get("proveedor"):', "        if False:", f"{R}test_la_ficha_manda"),
    ("0160 «ninguno» no la saca", P, '            if _plano(s["proveedor"]) != NINGUNO:', "            if True:", f"{R}test_la_ficha_manda"),
    ("0160 no mira la misma dirección", P, "        if igual:", "        if False:", f"{R}test_de_donde_sale_el_proveedor"),
    ("0160 el proveedor cuenta como quien la usa", P, 'if _plano(x["svc"]) != _plano(p["nombre"])]', "]", f"{R}test_quien_la_usa_y_si_la_comparten"),
    ("0160 un servicio con dos variables cuenta dos veces", P, 'vistos.setdefault(svc or f"ct:{ct}",', 'vistos.setdefault(len(vistos),', f"{R}test_quien_la_usa_y_si_la_comparten"),
    ("0160 toda la que va al proveedor es la suya propia", P, ' and s["modo"] == "interna")', ")", f"{R}test_la_que_da_un_proveedor_no_es_su_clave_propia"),
    ("0160 no dice las que no conoce", P, 'sin.append(s["nombre"])', "pass", f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 la contraseña de la web de casa sale", P, 'if g["tema"] != CASA or any(', "if True or any(", f"{R}test_lo_que_no_es_de_un_proveedor_no_sale"),
    ("0160 cualquier texto vale", P, "if t and not NOMBRE_VALIDO.fullmatch(t):", "if False:", f"{R}test_un_nombre_que_no_vale_no_se_escribe"),
    ("0160 vacío no lo quita", "boveda/proveedores_web.py", 'MT.quitar_campo(t, nombre, "proveedor"))', "t)", f"{R}test_poner_y_quitar_el_proveedor"),
    ("0160 escribe aunque no cambie", "boveda/proveedores_web.py", '    if nuevo != ficha["proveedor"]:', "    if True:", f"{R}test_si_no_cambia_no_se_escribe"),
    ("0160 se cambia sin abrir la bóveda", "boveda/proveedores_web.py", "@A.requiere_desbloqueo\n@A.escritura()", "@A.escritura()", f"{R}test_cerrada_no_se_cambia"),
    ("0160 el alta lo pierde", "boveda/app.py", '            extra["proveedor"] = proveedor', "            pass", f"{R}test_el_alta_lo_guarda"),
    ("0160 el registro admite una lista", "boveda/motor/registro.py", 'if "proveedor" in e and not isinstance(e["proveedor"], str):', "if False:", f"{R}test_el_registro_lo_admite_solo_como_texto"),
    ("0160 quita también otros campos", "boveda/mapa_texto.py", 'if not re.match(rf"^    {re.escape(campo)}:", x)]', 'if not re.match(r"^    [a-z]+:", x)]', f"{R}test_quitar_campo_solo_quita_ese"),
]
