# Mutantes de la 0.4, fase 4: «Cambiar valor». Pruebas en tests/test_040_valor.py.
T = "tests/test_040_valor.py::"
A = "boveda/app.py"

MUTANTES = [
    ("043-01: el pendiente de otro secreto se aplica", A,
     '        p = tomar_pendiente("valor")\n        if p.datos["nombre"] != nombre:',
     '        p = tomar_pendiente("valor")\n        if False:',
     f"{T}test_el_pendiente_es_del_secreto"),
    ("043-02: infrastructure se cambia desde la web", A,
     '        if f["seccion"] != "services":\n            return error("Los secretos de infrastructure no se cambian',
     '        if False:\n            return error("Los secretos de infrastructure no se cambian',
     f"{T}test_infrastructure_no_se_cambia"),
    ("043-03: un pendiente de rotación sirve para cambiar el valor", A,
     '        p = tomar_pendiente("valor")', '        p = tomar_pendiente("rotar")',
     f"{T}test_un_pendiente_de_rotacion_no_sirve_para_valor"),
    ("043-04: no se despliega tras cambiar el vault", "boveda/app.py",
     '        for ct in p.datos["cts"]:\n            rr = motor().desplegar(ct, clave, de=nombre)',
     '        for ct in []:\n            rr = motor().desplegar(ct, clave, de=nombre)',
     f"{T}test_cambiar_valor_pegado"),
]
