# Mutantes de la 0.8.9: «configuración» en Importar secretos detectados copia la línea del CT (boveda/app.py).
T = "tests/test_089_adoptar_configuracion.py::"
AP = "boveda/app.py"

MUTANTES = [
    ("089: la configuración no se copia", AP,
     '            motor().editar_plantilla(svc, lambda t, x=var, l=linea: MT.fijar_linea_plantilla(t, x, l))',
     '            pass',
     f"{T}test_configuracion_copia_la_linea_del_ct {T}test_configuracion_y_secretos_a_la_vez"),
    ("089: no se tapan las demás variables", AP,
     '            tapadas = {n: "oculto" for n in gestionables if n not in pedidas}',
     '            tapadas = {next(iter(n for n in gestionables if n not in pedidas)): "oculto"}',
     f"{T}test_configuracion_copia_la_linea_del_ct"),
    ("089: un valor del vault se copia como configuración", AP,
     '                    if coincidencias_con_vault(linea.split("=", 1)[1]):', '                    if False:',
     f"{T}test_un_valor_del_vault_no_se_copia_como_configuracion"),
    ("089: con secretos, la configuración se pierde", AP,
     '                _poner_configuracion(lineas_conf)\n                r = motor().capturar(ctv, g.sesion.clave())',
     '                r = motor().capturar(ctv, g.sesion.clave())',
     f"{T}test_configuracion_y_secretos_a_la_vez"),
]
