# Mutantes de la 0.8.10: simular los pendientes desde Diagnóstico y el botón del inventario del nodo.
T = "tests/test_088_diagnostico.py::"
AP = "boveda/app.py"
NO = "boveda/templates/nodo.html"

MUTANTES = [
    ("0810: simular los pendientes no simula nada", 'boveda/comparar.py',
     '        hechos |= {ct: f.result() for ct, f in resto.items()}\n', '        hechos |= {ct: f.result() for ct, f in resto.items()}\n        cts = []\n',
     'tests/test_088_diagnostico.py::test_comparar_todas_de_una_vez'),
    ("0810: sin botón del inventario", NO,
     '<button type="submit" class="secundario">Actualizar la lista de CT y VM</button>',
     '<span>Actualizar la lista de CT y VM</span>',
     f"{T}test_el_nodo_tiene_el_boton_del_inventario"),
]
