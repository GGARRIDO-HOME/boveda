"""Las líneas de un .env que cambian al rotar UN secreto, sin descifrar los demás.

Trasladado tal cual de las herramientas de antes (`ops/lib/parche_env.py`, paso 2a).

POR QUE EXISTE (fase 2 del plan de la bóveda, 2026-10-09): rotar un secreto de
un .env obligaba a volver a generar el fichero entero desde su plantilla, y eso
exige TODOS sus valores. Cuando la única llave que descifra sea la contraseña
del dueño (fase 3), una rotación desatendida no podría hacerlo. Aquí se toman de
la plantilla solo las líneas que nombran ese secreto, se renderizan con el valor
nuevo, y escribir-destino.py (formato env_linea) sustituye cada una en su sitio.

Se niega, y hay que volver al despliegue completo, si una línea mezcla ese
secreto con otro: renderizarla exigiría el otro valor.

La sustitución es la misma que hace vault-render.py (`${SECRET:id}` con id en
minúsculas), para que el fichero quede idéntico byte a byte al que generaría un
despliegue completo.
"""
import re

P_SECRET = re.compile(r"\$\{SECRET:([a-z0-9_]+)\}")   # el mismo que vault-render.py


class NoSePuedeParchear(Exception):
    pass


def lineas_para(plantilla: str, secreto: str, valor: str) -> dict:
    """-> {VARIABLE: línea renderizada} de cada línea que usa ${SECRET:secreto}.

    Lanza NoSePuedeParchear si una de esas líneas usa además otro secreto, o si
    el valor tiene un salto de línea (eso va por env_ml, no por aquí).
    """
    secreto = secreto.lower()
    if "\n" in valor or "\r" in valor:
        raise NoSePuedeParchear("el valor tiene saltos de línea: va por env_ml")
    salida = {}
    for linea in plantilla.splitlines():
        if linea.startswith("#") or not linea.strip() or "=" not in linea:
            continue
        refs = {m.group(1) for m in P_SECRET.finditer(linea)}
        if secreto not in refs:
            continue
        otros = refs - {secreto}
        variable = linea.split("=", 1)[0]
        if otros:
            raise NoSePuedeParchear(f"{variable} mezcla {secreto} con {', '.join(sorted(otros))}")
        if variable in salida:
            raise NoSePuedeParchear(f"{variable} aparece dos veces en la plantilla")
        salida[variable] = P_SECRET.sub(lambda m: valor, linea)
    return salida
