# Mutantes de la 0.8.10: simular los pendientes desde Diagnóstico y el botón del inventario del nodo.
T = "tests/test_088_diagnostico.py::"
AP = "boveda/app.py"
NO = "boveda/templates/nodo.html"

MUTANTES = [
    ("0810: simular los pendientes no simula nada", AP,
     '        for ct in cts:\n            ensayar(ct)\n', '',
     f"{T}test_simular_los_pendientes_de_una_vez"),
    ("0810: se vuelven a simular los ya simulados", AP,
     '            if (todo or (str(e["ct"]), n) not in hechos or str(e["ct"]) in desalineados) and e["ct"] not in cts:',
     '            if e["ct"] not in cts:',
     f"{T}test_simular_los_pendientes_no_repite_los_ya_simulados"),
    ("0810: sin botón del inventario", NO,
     '<button type="submit" class="secundario">Actualizar la lista de CT y VM</button>',
     '<span>Actualizar la lista de CT y VM</span>',
     f"{T}test_el_nodo_tiene_el_boton_del_inventario"),
]
