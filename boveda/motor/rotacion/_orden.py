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

import contextlib
import os
import signal
import subprocess
import sys

PROGRAMA_DESPLEGADOR = "ops/desplegar-secretos.sh"

# Auditoría 2026-12: con `python -m` a secas, el directorio actual va el primero en sys.path, y estas herramientas corren
# en la raíz del repo de datos con la identidad en el entorno: un `yaml.py` o un `boveda/` traído por git se ejecutaba
# con ella. -I (aislado) no se hereda del padre: hay que ponerlo en cada lanzamiento.
PYTHON = (sys.executable, "-I", "-B")


AGOTADO = 124          # el código de `timeout`: un paso que no acabó es un fallo como otro cualquiera
# Una rotación entera, con su vuelta atrás: si quien la lanza se cansa antes que la suma de sus pasos, la mata a medias.
TIEMPO_ROTACION = 3600
GRACIA = 60            # segundos, tras el aviso, para que el desplegador suelte el cerrojo del nodo


def entorno() -> dict:
    """El entorno de los procesos hijos: el de la bóveda, más el nombre del desplegador."""
    return {**os.environ, "BOVEDA_PROGRAMA": PROGRAMA_DESPLEGADOR}


def motivo(r) -> str:
    """Las últimas líneas de lo que dijo un hijo al fallar: por qué no se hizo, y no solo que no se hizo."""
    lineas = [l.strip() for l in (r.stderr or r.stdout or "").splitlines() if l.strip()]
    return " ".join(lineas[-3:])[:400] or f"código {r.returncode}"


def desplegador(ct, *args) -> list:
    return [*PYTHON, "-m", "boveda.motor.desplegador", str(ct), *args]


def _matar(p: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(p.pid, signal.SIGKILL)


def _parar(p: subprocess.Popen) -> None:
    """Primero se le pide (el desplegador suelta el cerrojo del nodo) y, si no acaba, a la fuerza y con todo su grupo."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(p.pid, signal.SIGINT)
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(timeout=GRACIA)                   # al hijo, no a la tubería: la puede retener un nieto que siga vivo
    _matar(p)


def correr(cmd, cwd, entrada: str | None = None, tiempo: int = 400) -> subprocess.CompletedProcess:
    """Como `subprocess.run`, pero NUNCA lanza por tiempo agotado: devuelve AGOTADO, y quien llama deshace por el mismo
    camino que con cualquier otro fallo.

    POR QUÉ EXISTE (auditoría 2026-12, S4b-05): TimeoutExpired mataba la rotación con la contraseña ya cambiada, sin
    vuelta atrás ni mensaje. Y `subprocess.run` solo mata al hijo: el ssh que ese hijo lanzó seguía escribiendo en la
    máquina a la vez que la vuelta atrás. Por eso el hijo va en su propio grupo y se para el grupo entero: primero con
    SIGINT (el desplegador suelta el cerrojo del nodo; si no, la vuelta atrás se lo encontraría tomado) y luego a la
    fuerza. Lo que ya corría DENTRO de la máquina no se puede parar desde aquí: el desplegador y los escritores vuelven
    a leer el fichero antes de escribir, y no escriben si cambió."""
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=entorno(), text=True, errors="replace", start_new_session=True,
                             stdin=subprocess.DEVNULL if entrada is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", f"no se pudo ejecutar {cmd[0]}: {e.strerror}")
    try:
        salida, error = p.communicate(entrada, timeout=tiempo)
        return subprocess.CompletedProcess(cmd, p.returncode, salida, error)
    except subprocess.TimeoutExpired:
        salida, error = "", ""
        _parar(p)
        with contextlib.suppress(subprocess.TimeoutExpired):
            salida, error = p.communicate(timeout=5)
        error = f"{error}\ntiempo agotado: no acabó en {tiempo} s".strip()
        return subprocess.CompletedProcess(cmd, AGOTADO, salida, error)
    except BaseException:                        # Ctrl+C en la consola: el hijo va en su propia sesión y no lo recibe
        _parar(p)
        p.wait()
        raise
