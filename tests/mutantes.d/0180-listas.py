# Mutantes de las listas: Secretos por grupos, Infraestructura, «Nuevo servicio» y Miembros (0.18.0).
T = "tests/test_0180_listas.py::"
G, W, VW = "boveda/agrupar.py", "boveda/app.py", "boveda/vistas_web.py"
MUTANTES = [
    ("0.18 un secreto sin destinos se pierde", G, "        if not donde:\n            sueltos.append(", "        if False:\n            sueltos.append(", T + "test_por_servicio_cada_secreto_sale_donde_se_usa"),
    ("0.18 un compartido solo sale en su primer servicio", G, "        for svc, ct in donde:\n", "        for svc, ct in donde[:1]:\n", T + "test_por_servicio_cada_secreto_sale_donde_se_usa"),
    ("0.18 no dice dónde más está", G, "otros = [nombre(*x) for x in donde if x != (svc, ct)]", "otros = []", T + "test_por_servicio_cada_secreto_sale_donde_se_usa"),
    ("0.18 el grupo dice que está al día con uno que falta", G, "return max((f", "return min((f", T + "test_los_grupos_dicen_lo_peor_que_tienen"),
    ("0.18 las claves sin proveedor conocido se callan", G, "    if sin:\n", "    if False:\n", "tests/test_0160_proveedores.py::test_la_lista_por_proveedor"),
    ("0.18 pedir un servicio enseña también los otros", W, '                    grupos = [x for x in grupos if x["titulo"] == prog]', "                    pass", T + "test_los_filtros_valen_en_todas_las_vistas"),
    ("0.18 los grupos salen siempre abiertos", W, "abiertos=bool(q) or len(grupos) == 1 or len(filtrados) <= ABRE_SOLOS", "abiertos=True", T + "test_plegados_si_son_muchos_y_abiertos_si_se_busca"),
    ("0.18 al buscar siguen plegados", W, "abiertos=bool(q) or len(grupos)", "abiertos=len(grupos)", T + "test_plegados_si_son_muchos_y_abiertos_si_se_busca"),
    ("0.18 las pestañas cuentan lo que no sale", W, '            del_tipo = [s for s in del_tipo if s["nombre"] in dadas]', "            pass", T + "test_por_proveedor_las_pestanas_cuentan_lo_que_sale"),
    ("0.18 un orden se pierde en los grupos", W, 'else "lista" if orden != "nombre" else "servicio"', 'else "servicio"', T + "test_el_orden_lleva_a_la_lista"),
    ("0.18 una máquina sin comparar sale igual", "boveda/comparar.py", '            out[k] = ("sin comparar", "")\n            continue\n', '            out[k] = ("igual", "ok")\n            continue\n', T + "test_cada_maquina_dice_si_coincide"),
    ("0.18 comparar desde Infraestructura lleva a otra página", W, 'if request.form.get("volver") == "infraestructura" else', "if False else", T + "test_cada_maquina_dice_si_coincide"),
    ("0.18 la dirección del nodo se ve sin desbloquear", "boveda/templates/nodo.html", "{% if n.conectado and desbloqueada %} en <code>", "{% if n.conectado %} en <code>", T + "test_la_pagina_del_nodo_cerrada_no_da_nada_que_hacer"),
    ("0.18 se ofrece una máquina en la que la bóveda no entra", W, ' if m.get("alcanzable") is not False]\n            return render_template("nuevo_donde.html"', ']\n            return render_template("nuevo_donde.html"', T + "test_nuevo_servicio_empieza_por_la_maquina"),
    ("0.18 elegir la máquina no abre «Añadir servicio»", W, "buscado=buscado or anadir,", "buscado=buscado,", T + "test_nuevo_servicio_empieza_por_la_maquina"),
]
