"""El asistente de arranque (G3): una bóveda desde cero, desde la web.

Solo puede correr cuando NO hay identidad ni repo de datos (`pendiente`). Crea:
  - la identidad «humano», cifrada con la frase (el mismo formato que boveda-crear-identidad);
  - una clave de RESCATE, que se devuelve UNA vez para que la persona la imprima. No se guarda
    en ningún sitio de la bóveda, ni en el diario, ni en la auditoría, ni en un log;
  - el repo de datos vacío (boveda/nuevo.py), cifrado para la identidad y el rescate.

Ya montada la bóveda, `pendiente` es falso y el asistente no se puede usar para pisar nada.
Mientras está pendiente, la web solo deja llegar aquí (app.py) y muestra `MotorVacio`: nada del
motor corre.
"""
from __future__ import annotations

import os
import pathlib
import secrets
import shutil
import threading

import pyrage

from . import nuevo as N
from . import seguridad as S
from .motor.contrato import CONTRATO, EstadoMotor

FRASE_MIN = 16
_cerrojo = threading.Lock()


class ErrorArranque(Exception):
    pass


def _hay_identidad(config) -> bool:
    return bool(config.identidad and config.identidad.exists())


def _hay_datos(ruta: pathlib.Path | None) -> bool:
    if ruta is None:
        return False
    return ruta.exists() and (not ruta.is_dir() or any(ruta.iterdir()))


def pendiente(config) -> bool:
    """Sin identidad y sin datos: el asistente es lo único que la web enseña."""
    return not _hay_identidad(config) and not _hay_datos(config.datos)


class MotorVacio:
    """Lo que la web mira mientras no hay bóveda: un motor desanclado que no hace nada."""
    contrato = CONTRATO

    def __init__(self, config):
        self.cfg = config

    def estado_motor(self) -> EstadoMotor:
        return EstadoMotor(False, motivo="todavía no hay bóveda: créala en Arranque")

    def mapa(self) -> dict:
        return {}

    def mapa_texto(self) -> str:
        return ""

    def plantilla(self, servicio: str):
        return None

    def huellas(self) -> dict:
        return {}

    def ocupado(self):
        return None


def crear_identidad(config, frase: str, repetida: str) -> tuple[str, str, str]:
    """Crea SOLO la identidad «humano» (cifrada con la frase) y la de rescate, que no se guarda.
    -> (clave de rescate AGE-SECRET-KEY-…, clave pública humana, clave pública de rescate).
    Las públicas van al repo de datos con `crear_repo`; la secreta de rescate se enseña una vez y ya no existe."""
    with _cerrojo:
        if _hay_identidad(config):
            raise ErrorArranque("ya hay una identidad: no se pisa")
        if len(frase or "") < FRASE_MIN:
            raise ErrorArranque(f"La frase tiene que tener al menos {FRASE_MIN} caracteres.")
        if frase != repetida:
            raise ErrorArranque("Las dos frases no coinciden.")
        humano = pyrage.x25519.Identity.generate()
        rescate = pyrage.x25519.Identity.generate()
        identidad = bytearray(str(humano).encode() + b"\n")
        try:
            cifrada = S.cifrar_identidad(bytes(identidad), frase)
        finally:
            S.borrar(identidad)
        ruta = config.identidad
        ruta.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise ErrorArranque("ya hay una identidad: no se pisa") from None
        with os.fdopen(fd, "wb") as f:
            f.write(cifrada)
        return str(rescate), str(humano.to_public()), str(rescate.to_public())


def crear_repo(config, publicas: list) -> None:
    """Crea el repo de datos vacío (esquema 1) cifrado para `publicas`. Si falla, deja la carpeta como estaba."""
    with _cerrojo:
        datos = config.datos
        creado = False
        try:
            creado = N.comprobar_destino(datos)
            N.preparar(datos, list(publicas))
            N.cifrar_vacios(datos)
            N.confirmar(datos, "bóveda: repo de datos creado desde el asistente (esquema 1)",
                        diario=config.diario, por="asistente", creacion=True)
        except Exception as e:
            # Lo que se creó, fuera: la próxima vez el asistente tiene que empezar igual.
            if creado:
                shutil.rmtree(datos, ignore_errors=True)
            raise ErrorArranque(str(e) or "no se pudo crear el repo de datos") from None


def crear(config, frase: str, repetida: str) -> str:
    """Crea la bóveda entera (identidad + repo). -> la clave de rescate, que quien llama enseña una sola vez."""
    if not pendiente(config):
        raise ErrorArranque("ya hay bóveda: el asistente no se usa para pisar nada")
    rescate, publica_humana, publica_rescate = crear_identidad(config, frase, repetida)
    try:
        crear_repo(config, [publica_humana, publica_rescate])
    except ErrorArranque:
        # Lo que se creó, fuera: la identidad también (así el asistente empieza igual la próxima vez).
        config.identidad.unlink(missing_ok=True)
        raise
    if config.modo == "personal":
        crear_pimienta(config)
    return rescate


def crear_pimienta(config) -> bool:
    """0.5.5: la pimienta de las huellas en modo personal, si falta. En producción la crea el asistente de instalación
    (pasos_recuperacion, paso «pimienta»); en personal no hay asistente, y sin pimienta Salud salía en rojo nada más
    crear la bóveda. Una que ya existe no se toca: cambiarla obliga a regenerar las huellas. NUNCA se enseña.
    -> True si se creó."""
    from .motor import huellas as H
    ruta = config.pimienta or H.ruta_pimienta()
    ruta.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_hex(32) + "\n")
    return True


def anclar_recien_creada(motor, config) -> bool:
    """Ancla la bóveda que el asistente acaba de crear, sin pasar por Salud.

    POR QUÉ ES SEGURO. Aceptar es decir «este es el commit de los datos y el del motor que he visto».
    Aquí lo que se acepta lo escribió esta misma petición, con el cerrojo del asistente: un repo vacío y
    cifrado para las claves nuevas, con su HEAD en el diario (la bóveda lo escribió). No hay nada ajeno que
    aceptar. El motor tiene que pasar su verificación (instalación de solo lectura, commit verificado, árbol
    limpio): si no, no se ancla nada y la web sigue en solo lectura hasta que lo mires en Salud. Y el ancla
    queda igual que cualquier otra: si después cambia `.sops.yaml`, `ops/` o los hooks, desancla.

    -> True si quedó anclada. Cualquier otra cosa deja la bóveda en solo lectura, como antes.
    """
    from . import propio as PR
    from .motor.contrato import CambiadoPorOtro, ErrorMotor
    e = motor.estado_motor()
    if e.anclado:
        return True
    # Solo lo que falta por aceptar: el motor sin ancla o los datos sin ancla. Otro motivo es un problema real.
    if not (e.motivo or "").startswith(("no hay ancla", "todavía no se ha aceptado ninguna versión")):
        return False
    if e.datos_head not in PR.heads_escritos(config.diario, config.datos):
        return False
    try:
        motor.aceptar_motor(e.head, e.datos_head)
    except (ErrorMotor, CambiadoPorOtro):
        return False
    return True

