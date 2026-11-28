"""Lo común a los conectores «tal cual» (paso 2b-2c del plan de la bóveda completa).

POR QUÉ «TAL CUAL»: el motor de las herramientas de antes llega a sus destinos de dos maneras,
y el motor trasladado tiene que llegar exactamente igual hasta el corte (paso 4),
porque la paridad compara el rastro de órdenes (`ssh`, `pct`, `docker`,
`systemctl`) del motor viejo con el del nuevo:

  · `script`: un guion por stdin a `sh -s` dentro del guest, con lo que haga
    falta escribir DENTRO del guion (escribir-destino.py). Nada en argv.
  · `orden`: una orden corta como texto de `pct exec CT -- …`, con el contenido,
    si lo hay, por stdin (desplegar-secretos.sh).

La clave de producción de la bóveda no podrá hacer ninguna de las dos: irá con
una orden forzada de lista cerrada (`boveda.conectores.orden_forzada`, paso 10).
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field

TIEMPO_AGOTADO = 124
# Una salida mayor que esto no es la de ninguna operación del motor: un guest
# comprometido puede devolver lo que quiera, y no se carga en memoria entero.
TOPE_SALIDA = 4 * 1024 * 1024


class ErrorConector(Exception):
    pass


@dataclass
class Resultado:
    rc: int
    salida: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0

    @property
    def todo(self) -> str:
        return (self.salida + self.error).strip()


def correr(argv: list[str], entrada: str | None, timeout: int, juntar: bool = False) -> Resultado:
    """Ejecuta argv con la entrada por stdin. Nunca una shell local. Con
    `juntar`, stderr va a la misma salida en el orden en que llega (el `2>&1`
    del desplegador)."""
    try:
        r = subprocess.run(argv, input=entrada if entrada is not None else "", stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT if juntar else subprocess.PIPE,
                           text=True, timeout=timeout, errors="replace")
    except subprocess.TimeoutExpired:
        return Resultado(TIEMPO_AGOTADO, "", "TIEMPO AGOTADO")
    except OSError as e:
        return Resultado(127, "", f"no se pudo ejecutar {argv[0]}: {e.strerror}")
    salida, error = r.stdout, r.stderr or ""
    if len(salida) > TOPE_SALIDA or len(error) > TOPE_SALIDA:
        return Resultado(r.returncode or 1, salida[:TOPE_SALIDA], "SALIDA DEMASIADO GRANDE: se corta")
    return Resultado(r.returncode, salida, error)


@dataclass
class Grabadora:
    """Doble de un conector para las pruebas: apunta cada llamada (argv y stdin
    por separado) y responde lo que se le diga."""
    respuestas: list = field(default_factory=list)
    llamadas: list = field(default_factory=list)

    def _responder(self) -> Resultado:
        if self.respuestas:
            r = self.respuestas.pop(0)
            return r(self.llamadas[-1]) if callable(r) else r
        return Resultado(0, "", "")

    def script(self, guest, script: str, timeout: int = 120) -> Resultado:
        self.llamadas.append({"tipo": "script", "guest": str(guest), "argv": ["sh", "-s"], "stdin": script})
        return self._responder()

    def orden(self, guest, comando: str, entrada: str | None = None, timeout: int = 120) -> Resultado:
        self.llamadas.append({"tipo": "orden", "guest": str(guest), "argv": [comando], "stdin": entrada or ""})
        return self._responder()
