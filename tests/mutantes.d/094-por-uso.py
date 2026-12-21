# Mutantes de la 0.9.4: la ayuda que lleva a la guía de una clave por uso.
T = "tests/test_094_por_uso.py::"

MUTANTES = [
    ("094 el aviso no lleva a la ayuda", "boveda/templates/claves_ssh.html",
     'mejor una clave por uso{{ ayuda("claves.por_uso") }}.',
     'mejor una clave por uso.',
     f"{T}test_la_clave_que_entra_en_todo_lleva_a_la_ayuda"),
]
