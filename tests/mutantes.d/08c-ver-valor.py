# Mutantes de la 0.8.11: el ojo de «Ver el valor» en la ficha y en «Cambiar valor».
T = "tests/test_0811_ver_valor.py::"

MUTANTES = [
    ("0811: «Cambiar valor» sin el ojo", "boveda/templates/valor.html",
     '<p><a class="boton secundario" id="ver-actual"', '<p hidden><a class="boton secundario" id="ver-actuall"',
     f"{T}test_cambiar_valor_tiene_el_ojo_para_ver_el_de_ahora"),
    ("0811: «Ver el valor» vuelve a esconderse", "boveda/templates/secreto.html",
     '  <a class="boton secundario" id="ver-valor"', '  <a class="boton secundario" id="ver-valorx"',
     f"{T}test_la_ficha_ensena_ver_el_valor_fuera_de_mas_acciones"),
    ("0811: el formulario pierde «volver»", "boveda/templates/revelar.html",
     '<input type="hidden" name="volver" value="valor">', '',
     f"{T}test_ver_el_actual_pide_la_frase_y_vuelve_a_cambiar_el_valor"),
]
