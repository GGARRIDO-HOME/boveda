# Mutantes de la 0.5.4: la versión que instala «Versiones» (el ayudante, con UMask=0077) queda legible para la web.
# Misma forma que tests/mutantes.py: (nombre, fichero, texto original, texto mutado, pruebas que tienen que fallar).
I = "tests/test_instalador.py::"
INS = "empaquetado/instalar.sh"

MUTANTES = [
    ("054: la versión se construye con el umask de quien instala", INS,
     ('    umask 022\n    mkdir -p "$VENV/fuente"', '    chmod -R a+rX "$VENV"\n'),
     ('    mkdir -p "$VENV/fuente"', ''),
     f"{I}test_produccion_con_umask_077_deja_la_version_legible_para_la_web"),
]
