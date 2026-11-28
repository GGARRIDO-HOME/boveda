"""Cómo llaman las herramientas de rotación a las demás (paso 3c).

POR QUÉ EXISTE: `ops/rotar.py` llamaba a `ops/desplegar-secretos.sh`, `ops/verificar-vivo.py`,
`ops/escribir-destino.py`… por su ruta. En el paquete esas herramientas son módulos
(`python -m boveda.motor.…`), y se llaman con el mismo intérprete que las llama. Quien
llama no adivina nada: `sys.executable` es el de la bóveda, sea el del taller o el de producción.

`BOVEDA_PROGRAMA` es el nombre con el que se llama al desplegador. Sus mensajes de uso
citan ese nombre; sin la variable dirían `python -m boveda.motor.desplegador`, que nadie
en las herramientas de antes escribe. Lo fija el envoltorio `ops/desplegar-secretos.sh` con su propio `$0`,
y aquí se fija el mismo texto que citan las instrucciones de siempre.
"""
from __future__ import annotations

import os

PROGRAMA_DESPLEGADOR = "ops/desplegar-secretos.sh"


def entorno() -> dict:
    """El entorno de los procesos hijos: el de la bóveda, más el nombre del desplegador."""
    return {**os.environ, "BOVEDA_PROGRAMA": PROGRAMA_DESPLEGADOR}
