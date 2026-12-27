# Mutantes de la verificación en vivo: el entorno de un contenedor con variables sin valor.
MUTANTES = [
    ("vivo: una variable sin valor cuenta como vacía", "boveda/motor/verificacion/vivo.py",
     "    if k and igual:\n", "    if k:\n",
     "tests/test_vivo_variables_sin_valor.py::test_una_variable_sin_valor_no_se_pega_a_la_anterior"),
]
