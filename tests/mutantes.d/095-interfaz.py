# Mutantes de la 0.9.5: el tipo de canal elegido con un botón, los estilos de los campos y la passkey nueva a la vista.
T = "tests/test_095_interfaz.py::"

MUTANTES = [
    ("095 salen todos los formularios", "boveda/templates/avisos.html",
     "{% for t, nombre_tipo in tipos.items() if t == tipo_elegido %}",
     "{% for t, nombre_tipo in tipos.items() %}",
     f"{T}test_sin_elegir_tipo_solo_salen_los_botones"),
    ("095 la página no lee el tipo", "boveda/avisos_web.py",
     'tipo = request.args.get("tipo", "")',
     'tipo = ""',
     f"{T}test_cada_boton_saca_solo_su_formulario"),
    ("095 el error no vuelve con su formulario", "boveda/avisos_web.py",
     "return _pagina(400, error=str(e), tipo_elegido=tipo)",
     "return _pagina(400, error=str(e))",
     f"{T}test_un_error_vuelve_con_su_formulario"),
    ("095 los campos sin tipo sin estilo", "boveda/static/estilo.css",
     "input:not([type]), input[type=text], input[type=password], input[type=number], input[type=search], input[type=email], input[type=url], input[type=tel], select, textarea {\n  width",
     "input[type=text], input[type=password], input[type=number], input[type=search], input[type=email], input[type=url], input[type=tel], select, textarea {\n  width",
     f"{T}test_los_campos_sin_tipo_tienen_estilo"),
    ("095 las hojas en fila", "boveda/static/estilo.css",
     "dialog:where(:not(.hoja)) form { margin-top",
     "dialog form { margin-top",
     f"{T}test_los_formularios_de_las_hojas_no_van_en_fila"),
    ("095 la passkey nueva no se ve", "boveda/static/firma.js",
     "      window.location.reload();\n",
     "",
     f"{T}test_la_passkey_nueva_se_ve_sin_recargar_a_mano"),
]

MUTANTES += [
    ("095 la mínima baja de la última de seguridad", "tests/regla_version_minima.py",
     'elif otra == "sí" and _num(v) < _num(version) and _tupla(minima) < _num(v):',
     'elif False:',
     "tests/test_031_ayudante.py::test_con_seguridad_no_la_minima_no_baja_de_la_ultima_que_arreglo_seguridad"),
]
