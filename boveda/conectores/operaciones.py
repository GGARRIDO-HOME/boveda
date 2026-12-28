"""Las operaciones del motor sobre un destino, con cualquier transporte (paso 10.9 del plan).

POR QUÉ EXISTE: el desplegador y los escritores dicen QUÉ quieren («leer este fichero», «escribir
este contenido con esta huella previa», «recrear este servicio», «qué contenedores hay»), no CÓMO se
hace. Esta clase es el único sitio donde se valida cada argumento, se comprueba lo que devuelve el
destino (un CT comprometido puede devolver lo que quiera) y se traduce cada código de salida a un
error. Los transportes solo llevan la orden y devuelven lo que dijo:

  · `Orden`: la clave de la bóveda por `ssh`, a la orden forzada del nodo (producción, paso 10).
  · `ProxmoxSsh` (`boveda.conectores.proxmox`): ssh al nodo y `pct exec`, como hoy (las herramientas de antes,
    hasta el paso 13).
  · `Local` (`boveda.conectores.local`): el taller y la demo.

Los tres ejecutan la MISMA definición de cada operación (`orden_forzada.ejecucion` y
`orden_forzada.traducir`). Lo único que cambia es quién lleva el guion al guest.

Un valor nunca va en argv: el contenido de un fichero, de una fila o de un cerrojo viaja por stdin.
Los argumentos son rutas, nombres y huellas, validados con las mismas expresiones que la orden forzada.

El lado de configuración (qué puede tocar la orden en cada nodo) sigue aquí abajo: `construir`,
`configuracion_nodo` y `serializar`, desde el registro de esquema 1 y la topología.
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import pathlib
import posixpath
import re
import shlex
import time

from boveda.conectores import orden_forzada as of
from boveda.motor import registro as _registro
from boveda.motor.escritores import formatos as of_formatos

TOPE_SALIDA = of.TOPE_SALIDA
TOPE_SALIDA_TEXTO = of.TOPE_SALIDA_TEXTO
TOPE_ENTRADA = of.TOPE_ENTRADA
ESTADO = re.compile(r"[a-z-]{1,20}")
MAX_UNIDADES_FALLIDAS = 100
MAX_CONTENEDORES = 500
FORMULA_POSTGRES = re.compile(r"([a-z_][a-z0-9_.]*)\.([a-z_][a-z0-9_]*):([a-z_][a-z0-9_]*)=([0-9]+)")
PRUEBA_CODIGO = re.compile(r"[0-9]{0,3}")
CERROJO_NODO = "nodo"


class ErrorOrden(Exception):
    """Base de los errores de las operaciones sobre un destino."""


class OrdenRechazada(ErrorOrden):
    """El destino (o el cliente antes de enviar) no aceptó la operación. Código 2 o argumentos no válidos."""


class NoExiste(ErrorOrden):
    pass


class NecesitaFirma(OrdenRechazada):
    """0.9.2: la máquina tiene passkeys registradas y la operación necesita la firma de una (código 10)."""


class FalloComando(ErrorOrden):
    pass


class SalidaExcesiva(ErrorOrden):
    pass


class ComprobacionFallida(ErrorOrden):
    pass


class CambioConcurrente(ErrorOrden):
    pass


class ConfiguracionNoValida(ErrorOrden):
    pass


class ErrorConexion(ErrorOrden):
    pass


class NoCubierto(ErrorOrden):
    """Un destino del registro que la orden forzada no puede servir (por ejemplo, una VM)."""


class CerrojoOcupado(ErrorOrden):
    """El cerrojo del desplegador lo tiene otro despliegue."""


MAPA_CODIGOS = {
    of.RECHAZO: OrdenRechazada,
    of.NO_EXISTE: NoExiste,
    of.FALLO: FalloComando,
    of.DEMASIADA: SalidaExcesiva,
    of.COMPROBACION: ComprobacionFallida,
    of.CAMBIO: CambioConcurrente,
    of.CONFIG_MALA: ConfiguracionNoValida,
    of.OCUPADO: CerrojoOcupado,
    of.FIRMA: NecesitaFirma,
}


@dataclasses.dataclass(frozen=True)
class Lugar:
    """Dónde corre una operación: un guest (número) de un nodo, o el propio nodo (`objetivo == "nodo"`)."""
    nodo: str
    objetivo: str


@dataclasses.dataclass(frozen=True)
class Escrito:
    """Lo que el destino confirma tras escribir: la huella del contenido, y el modo y el dueño reales."""
    huella: str
    modo: str
    dueno: str


@dataclasses.dataclass(frozen=True)
class Contenedores:
    """`docker ps -a` y el contador de reinicios. Sin Docker, `docker` es False y no hay nada que contar."""
    docker: bool
    estados: tuple            # ((nombre, estado), …)
    reinicios: dict           # nombre -> veces


def _validar(tipo: str, valor):
    if not isinstance(valor, str) or not of.VALIDOS[tipo](valor):
        raise OrdenRechazada(f"argumento no válido antes de enviar ({tipo})")
    return valor


def _sha(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def _contenido(contenido) -> bytes:
    if not isinstance(contenido, (bytes, bytearray)) or not contenido:
        raise OrdenRechazada("el contenido tiene que ser bytes no vacíos")
    if len(contenido) > TOPE_ENTRADA:
        raise OrdenRechazada("contenido demasiado grande para la orden")
    return bytes(contenido)


def _dueno_coincide(pedido: str, real: str) -> bool:
    """`dueno` pedido: «-» (no se toca), «usuario» o «usuario:grupo». `real` siempre es «usuario:grupo»."""
    if pedido == "-":
        return True
    usuario, _, grupo = real.partition(":")
    if ":" in pedido:
        return pedido == real
    return pedido == usuario


class Operaciones:
    """Las operaciones del motor. Cada transporte implementa `lugar` y `_correr`.

    `_correr(lugar, op, args, entrada, tope)` recibe la operación y sus argumentos SIN el objetivo
    (el objetivo ya va en `lugar`) y devuelve la salida ya comprobada por `of.traducir`, o lanza un
    `ErrorOrden`. Todo lo demás (validación, forma de las respuestas, huellas) vive aquí."""

    def lugar(self, ct) -> Lugar:
        raise NotImplementedError

    def en_ct(self, ct) -> Lugar:          # nombre de la primera versión; lo usan las pruebas
        return self.lugar(ct)

    def lugar_nodo(self, nodo: str) -> Lugar:
        if not of.NODO.fullmatch(nodo or ""):
            raise OrdenRechazada("nombre de nodo no válido")
        return Lugar(nodo, CERROJO_NODO)

    def lugar_maquina(self, nombre: str) -> Lugar:
        """Dónde van los FICHEROS de un destino con nombre (`ct: copias`, `ct: vps-web`): el propio nodo o host, como
        siempre. 0.7.1: en un destino de «Destinos», su objetivo `local` (`elegir.OrdenFirmada` lo cambia)."""
        return self.lugar_nodo(nombre)

    def _correr(self, lugar: Lugar, op: str, args: list, entrada, tope: int) -> bytes:
        raise NotImplementedError

    # ── ficheros ─────────────────────────────────────────────────────────────
    def leer(self, lugar: Lugar, ruta: str, dentro: str | None = None) -> bytes:
        """El contenido de `ruta` (dentro del contenedor `dentro`, si lo hay). NoExiste si no está."""
        _validar("ruta", ruta)
        if dentro is None:
            return self._correr(lugar, "leer", [ruta], None, TOPE_SALIDA)
        _validar("contenedor", dentro)
        return self._correr(lugar, "leer_dentro", [dentro, ruta], None, TOPE_SALIDA)

    def leer_dentro(self, lugar: Lugar, contenedor: str, ruta: str) -> bytes:
        return self.leer(lugar, ruta, dentro=contenedor)

    def escribir_dentro(self, lugar: Lugar, contenedor: str, ruta: str, contenido: bytes, modo: str,
                        previo: str, sello: str | None = None, dueno: str | None = None) -> Escrito:
        return self.escribir(lugar, ruta, contenido, modo, previo, sello, dueno, dentro=contenedor)

    def escribir(self, lugar: Lugar, ruta: str, contenido: bytes, modo: str, previo: str,
                 sello: str | None = None, dueno: str | None = None, dentro: str | None = None) -> Escrito:
        """Escribe `contenido` en `ruta`, si lo que hay sigue siendo `previo` (la huella de lo leído, o `nuevo`).

        `sello` pone el nombre de la copia previa (`ruta.bak-<sello>`). Devuelve la huella del contenido
        escrito, el modo y el dueño que el destino confirma. Un destino que confirma otra huella, otro modo
        u otro dueño no es un éxito: se lanza ComprobacionFallida."""
        _validar("ruta", ruta)
        _validar("modo", modo)
        _validar("previo", previo)
        sello = sello or time.strftime("%Y%m%d-%H%M%S")
        _validar("sello", sello)
        dueno = "-" if dueno is None else _validar("dueno", dueno)
        contenido = _contenido(contenido)
        huella = _sha(contenido)                 # el destino rechaza un contenido que no es el anunciado
        if dentro is None:
            op, args = "escribir", [ruta, modo, previo, dueno, sello, huella]
        else:
            _validar("contenedor", dentro)
            op, args = "escribir_dentro", [dentro, ruta, modo, previo, dueno, sello, huella]
        salida = self._correr(lugar, op, args, contenido, TOPE_SALIDA_TEXTO)
        return _escrito(salida, contenido, modo, dueno)

    # ── órdenes sobre el CT ──────────────────────────────────────────────────
    def recrear(self, lugar: Lugar, directorio: str) -> None:
        _validar("dir", directorio)
        self._correr(lugar, "recrear", [directorio], None, TOPE_SALIDA_TEXTO)

    def reiniciar(self, lugar: Lugar, unidad: str) -> None:
        _validar("unidad", unidad)
        self._correr(lugar, "reiniciar", [unidad], None, TOPE_SALIDA_TEXTO)

    def estado(self, lugar: Lugar, unidad: str) -> str:
        _validar("unidad", unidad)
        salida = self._correr(lugar, "estado", [unidad], None, TOPE_SALIDA_TEXTO)
        try:
            texto = salida.decode("ascii").strip()
        except UnicodeDecodeError:
            raise ComprobacionFallida("estado no ASCII")
        if not ESTADO.fullmatch(texto):
            raise ComprobacionFallida("estado de unidad no válido")
        return texto

    def en_fallo(self, lugar: Lugar) -> list:
        salida = self._correr(lugar, "en_fallo", [], None, TOPE_SALIDA_TEXTO)
        try:
            lineas = [linea for linea in salida.decode("ascii").splitlines() if linea.strip()]
        except UnicodeDecodeError:
            raise ComprobacionFallida("lista de unidades no ASCII")
        if len(lineas) > MAX_UNIDADES_FALLIDAS:
            raise ComprobacionFallida("demasiadas unidades en fallo para ser verdad")
        for linea in lineas:
            if not of.UNIDAD.fullmatch(linea):
                raise ComprobacionFallida("nombre de unidad no válido en la lista")
        return lineas

    def contenedores(self, lugar: Lugar) -> Contenedores:
        """El estado que pide el healthcheck: `docker ps -a` y los reinicios de cada contenedor."""
        salida = self._correr(lugar, "contenedores", [], None, TOPE_SALIDA_TEXTO)
        try:
            lineas = salida.decode("utf-8").split("\n")
        except UnicodeDecodeError:
            raise ComprobacionFallida("estado de contenedores no UTF-8")
        if lineas and lineas[-1] == "":
            lineas.pop()
        if not lineas or lineas[0] not in ("DOCKER", "SIN_DOCKER"):
            raise ComprobacionFallida("estado de contenedores mal formado")
        if lineas[0] == "SIN_DOCKER":
            if len(lineas) != 1:
                raise ComprobacionFallida("estado de contenedores mal formado")
            return Contenedores(False, (), {})
        if len(lineas) > MAX_CONTENEDORES:
            raise ComprobacionFallida("demasiados contenedores para ser verdad")
        estados, reinicios, en_reinicios = [], {}, False
        estado_ok = re.compile(r"[ -~]{0,200}")
        for linea in lineas[1:]:
            if linea == "--REINICIOS--":
                if en_reinicios:
                    raise ComprobacionFallida("estado de contenedores mal formado")
                en_reinicios = True
                continue
            if not en_reinicios:
                nombre, sep, estado = linea.partition("\t")
                if not sep or not of.CONTENEDOR.fullmatch(nombre) or not estado_ok.fullmatch(estado):
                    raise ComprobacionFallida("línea de contenedor mal formada")
                estados.append((nombre, estado))
            else:
                m = re.fullmatch(r"/?([A-Za-z0-9][A-Za-z0-9_.-]{0,62}) ([0-9]{1,9})", linea)
                if not m or not of.CONTENEDOR.fullmatch(m.group(1)):
                    raise ComprobacionFallida("línea de reinicios mal formada")
                reinicios[m.group(1)] = int(m.group(2))
        if not en_reinicios:
            raise ComprobacionFallida("falta la sección de reinicios")
        return Contenedores(True, tuple(estados), reinicios)

    def kubernetes_estado(self, lugar: Lugar, ruta: str) -> dict:
        """0.15.0: qué hay en un Secret (nombres), quién lo usa y si ya corre con lo último. Nunca un valor."""
        return kubernetes_valido(self._correr(lugar, "kubernetes_estado", [_validar("ruta_kubernetes", ruta)], None,
                                              of.TOPE_SALIDA))

    def kubernetes_reiniciar(self, lugar: Lugar, ruta: str) -> list:
        """0.15.0: reinicia lo que usa ese Secret. -> ["deployment/api", …]"""
        salida = self._correr(lugar, "kubernetes_reiniciar", [_validar("ruta_kubernetes", ruta)], None, of.TOPE_SALIDA_TEXTO)
        try:
            cargas = json.loads(salida.decode("utf-8"))["reiniciadas"]
        except (ValueError, KeyError, TypeError):
            cargas = None
        if not isinstance(cargas, list) or not all(isinstance(c, str) and CARGA.fullmatch(c) for c in cargas):
            raise ComprobacionFallida("la respuesta de Kubernetes no tiene la forma esperada")
        return cargas

    def prueba_http(self, lugar: Lugar, url: str, segundos: int) -> str:
        """El código HTTP que devuelve la prueba funcional, desde dentro del CT. «» si no respondió."""
        _validar("url", url)
        _validar("segundos", str(segundos))
        salida = self._correr(lugar, "prueba_http", [url, str(segundos)], None, TOPE_SALIDA_TEXTO)
        try:
            codigo = salida.decode("ascii").strip()
        except UnicodeDecodeError:
            raise ComprobacionFallida("código de prueba no ASCII")
        if not PRUEBA_CODIGO.fullmatch(codigo):
            raise ComprobacionFallida("código de prueba no válido")
        return codigo

    def postgres_fila(self, lugar: Lugar, base: str, relacion: str, columna: str, condicion: str,
                      valor: bytes) -> str:
        for tipo, v in (("base", base), ("relacion", relacion), ("columna", columna),
                        ("condicion", condicion)):
            _validar(tipo, v)
        valor = _contenido(valor)
        salida = self._correr(lugar, "postgres_fila", [base, relacion, columna, condicion, _sha(valor)], valor,
                              TOPE_SALIDA_TEXTO)
        return _huella_postgres(salida, valor)

    # ── 0.7.2: la contraseña de un rol de base de datos ──────────────────────
    @staticmethod
    def _clave_bd(clave) -> bytes:
        clave = _contenido(clave)
        if not of.CLAVE_BD.fullmatch(clave):
            raise OrdenRechazada("la contraseña de la base tiene que ser de 12 a 128 caracteres de A-Z a-z 0-9 . _ ~ + -")
        return clave

    def postgres_rol(self, lugar: Lugar, contenedor: str | None, rol: str, clave) -> None:
        """ALTER ROLE con la contraseña nueva (por stdin). Solo vuelve si el hash guardado cambió."""
        cont = contenedor or "-"
        _validar("contenedor_o_nada", cont)
        _validar("rol", rol)
        clave = self._clave_bd(clave)
        salida = self._correr(lugar, "postgres_rol", [cont, rol, _sha(clave)], clave, TOPE_SALIDA_TEXTO)
        if salida.strip() != b"CAMBIADO":
            raise ComprobacionFallida("el destino no confirmó el cambio de contraseña")

    def postgres_probar(self, lugar: Lugar, contenedor: str | None, base: str, rol: str, clave) -> bool:
        """¿Conecta `rol` a `base` con esa contraseña? Una conexión de verdad."""
        cont = contenedor or "-"
        for tipo, v in (("contenedor_o_nada", cont), ("base", base), ("rol", rol)):
            _validar(tipo, v)
        try:
            return self._correr(lugar, "postgres_probar", [cont, base, rol], self._clave_bd(clave),
                                TOPE_SALIDA_TEXTO).strip() == b"CONECTA"
        except ComprobacionFallida:
            return False

    def mysql_usuario(self, lugar: Lugar, rol: str, host: str, clave) -> None:
        _validar("rol", rol)
        _validar("host_mysql", host)
        clave = self._clave_bd(clave)
        salida = self._correr(lugar, "mysql_usuario", [rol, host, _sha(clave)], clave, TOPE_SALIDA_TEXTO)
        if salida.strip() != b"CAMBIADO":
            raise ComprobacionFallida("el destino no confirmó el cambio de contraseña")

    def mysql_probar(self, lugar: Lugar, base: str, rol: str, clave) -> bool:
        _validar("base", base)
        _validar("rol", rol)
        try:
            return self._correr(lugar, "mysql_probar", [base, rol], self._clave_bd(clave),
                                TOPE_SALIDA_TEXTO).strip() == b"CONECTA"
        except ComprobacionFallida:
            return False

    # ── el nodo ──────────────────────────────────────────────────────────────
    def postgres_estado(self, lugar: Lugar, base: str, relacion: str, columna: str,
                        condicion: str) -> tuple:
        """(filas que casan, longitud del valor) de solo lectura. El valor no sale del destino."""
        for tipo, v in (("base", base), ("relacion", relacion), ("columna", columna),
                        ("condicion", condicion)):
            _validar(tipo, v)
        salida = self._correr(lugar, "postgres_estado", [base, relacion, columna, condicion], None,
                              TOPE_SALIDA_TEXTO)
        m = re.fullmatch(r"([0-9]{1,9})\|([0-9]{1,9})\s*", salida.decode("ascii", errors="replace"))
        if not m:
            raise ComprobacionFallida("respuesta de consulta mal formada")
        return int(m.group(1)), int(m.group(2))

    # ── authorized_keys (0.7.3) ──────────────────────────────────────────────
    def autorizar(self, lugar: Lugar, usuario: str, comentario: str, linea: str, anadir: bool = False) -> list:
        """Pone la clave pública `linea` («tipo blob») con `comentario` en authorized_keys de `usuario`. Sin
        `anadir`, queda como la ÚNICA con ese comentario; con `anadir`, se suma a las que haya (rotación). -> las
        líneas de la bóveda con ese comentario tras escribir (la receptora ya comprobó que la nueva está)."""
        _validar("usuario", usuario)
        _validar("comentario", comentario)
        crudo = " ".join((linea or "").split()[:2]).encode("ascii", errors="replace")
        if not of.linea_autorizable(crudo):
            raise OrdenRechazada("eso no es una clave pública «tipo blob»")
        salida = self._correr(lugar, "autorizar", [usuario, comentario, "anadir" if anadir else "poner"],
                              crudo + b"\n", TOPE_SALIDA_TEXTO)
        return [l for l in salida.decode("ascii").split("\n") if l.endswith(" " + comentario)]

    def autorizadas(self, lugar: Lugar, usuario: str) -> list:
        """Las líneas «tipo blob boveda:x» de authorized_keys de `usuario` (las de la bóveda; las demás no salen)."""
        _validar("usuario", usuario)
        salida = self._correr(lugar, "autorizadas", [usuario], None, TOPE_SALIDA_TEXTO)
        return [l for l in salida.decode("ascii").split("\n") if l]

    def claves_listar(self, lugar: Lugar) -> dict:
        """0.9.1: las claves SSH de la máquina, por usuario: sus privadas (solo la pública o la huella) y las líneas de
        su authorized_keys. Nivel `lectura`. -> {"privadas": [...], "autorizadas": [...]}, cada una con su «huella»."""
        return claves_listar_valido(self._correr(lugar, "claves_listar", [], None, TOPE_SALIDA_TEXTO * 4))

    def entrada(self, lugar: Lugar, accion: str, linea: str | None = None, firmado=None) -> list:
        """0.7.3: las claves con las que la bóveda entra en una máquina («tipo blob», sin comentario). `anadir` suma
        `linea` con las mismas restricciones que la que hay; `dejar` deja solo `linea`. -> las que quedan."""
        _validar("accion_entrada", accion)
        crudo = b""
        if accion != "leer":
            crudo = " ".join((linea or "").split()[:2]).encode("ascii", errors="replace")
            if not of.linea_autorizable(crudo):
                raise OrdenRechazada("eso no es una clave pública «tipo blob»")
            crudo += b"\n"
        if firmado is not None:
            # 0.9.2: dentro de una orden firmada por la passkey: (lote, firma, índice de esta orden en el lote).
            salida = self.firmada(lugar, firmado, crudo)
        else:
            salida = self._correr(lugar, "entrada", [accion], crudo, TOPE_SALIDA_TEXTO)
        return claves_de_entrada_ok(salida, accion, crudo.strip().decode())

    def firmada(self, lugar: Lugar, firmado, contenido: bytes | None) -> bytes:
        """0.9.2: manda una orden del lote firmado (`firmado` = (lote en bytes, firma WebAuthn, índice)) con su
        contenido. La máquina comprueba la firma; aquí solo se arma el sobre."""
        lote, firma, indice = firmado
        if not isinstance(lote, bytes) or not isinstance(firma, dict) or not isinstance(indice, int) \
                or not 0 <= indice < of.MAX_ORDENES_LOTE:
            raise OrdenRechazada("orden firmada mal armada")
        sobre = json.dumps({"lote": base64.b64encode(lote).decode(), "firma": firma,
                            "contenido": base64.b64encode(contenido or b"").decode()}).encode()
        return self._correr(lugar, "firmada", [str(indice)], sobre, TOPE_SALIDA_TEXTO)

    def postfix_recargar(self, lugar: Lugar, mapa: str) -> None:
        if lugar.objetivo != CERROJO_NODO:
            raise OrdenRechazada("postfix_recargar va al nodo")
        _validar("ruta", mapa)
        self._correr(lugar, "postfix_recargar", [mapa], None, TOPE_SALIDA_TEXTO)

    def cerrojo_tomar(self, lugar: Lugar, quien: str) -> None:
        """El cerrojo del desplegador en el nodo. Si ya lo tiene otro: CerrojoOcupado."""
        _solo_nodo(lugar)
        _validar("quien", quien)
        self._correr(lugar, "cerrojo_tomar", [quien], None, TOPE_SALIDA_TEXTO)

    def cerrojo_leer(self, lugar: Lugar) -> tuple:
        """(tamaño en bytes, contenido). Un cerrojo de 0 bytes no identifica a nadie. NoExiste si no hay."""
        _solo_nodo(lugar)
        salida = self._correr(lugar, "cerrojo_leer", [], None, TOPE_SALIDA_TEXTO)
        cabeza, _, resto = salida.partition(b"\n")
        try:
            tamano = int(cabeza.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            raise ComprobacionFallida("tamaño del cerrojo no válido")
        return tamano, resto

    def cerrojo_soltar(self, lugar: Lugar, quien: str) -> None:
        """Quita el cerrojo SOLO si es de `quien` (o si está vacío y es huérfano). Si es de otro: CerrojoOcupado."""
        _solo_nodo(lugar)
        _validar("quien", quien)
        self._correr(lugar, "cerrojo_soltar", [quien], None, TOPE_SALIDA_TEXTO)


def _solo_nodo(lugar: Lugar) -> None:
    if lugar.objetivo != CERROJO_NODO:
        raise OrdenRechazada("esa operación va al nodo, no a un CT")


def _escrito(salida: bytes, contenido: bytes, modo: str, dueno: str) -> Escrito:
    """La respuesta de `escribir`: «sha256 HUELLA MODO USUARIO:GRUPO». Se comprueba todo contra lo pedido."""
    try:
        texto = salida.decode("ascii").strip()
    except UnicodeDecodeError:
        raise ComprobacionFallida("respuesta de escritura no ASCII")
    m = of.HUELLA_LINEA.fullmatch(texto)
    if not m:
        raise ComprobacionFallida("respuesta de escritura mal formada")
    huella, modo_real, dueno_real = m.group(1), m.group(2), m.group(3)
    if huella != _sha(contenido):
        raise ComprobacionFallida("la huella devuelta no es la del contenido enviado")
    if modo != "-" and int(modo_real, 8) != int(modo, 8):
        raise ComprobacionFallida(f"modo {modo_real} tras escribir; se esperaba {modo}")
    if not _dueno_coincide(dueno, dueno_real):
        raise ComprobacionFallida(f"dueño {dueno_real} tras escribir; se esperaba {dueno}")
    return Escrito(huella, modo_real, dueno_real)


def _huella_postgres(salida: bytes, valor: bytes) -> str:
    """La respuesta de `postgres_fila` es «sha256 HUELLA»: el hash del valor guardado. Tiene que ser el del enviado."""
    try:
        texto = salida.decode("ascii").strip()
    except UnicodeDecodeError:
        raise ComprobacionFallida("respuesta de postgres no ASCII")
    m = of.HUELLA_SOLA.fullmatch(texto)
    if not m:
        raise ComprobacionFallida("respuesta de postgres mal formada")
    if m.group(1) != _sha(valor):
        raise ComprobacionFallida("la huella devuelta no es la del valor enviado")
    return m.group(1)


def _traducir(op: str, rc: int, salida: bytes, entrada) -> bytes:
    """El código de salida de un guion ejecutado aquí (sin envoltorio) -> bytes o ErrorOrden.

    Usa la misma traducción que el envoltorio: el mismo código significa lo mismo en los dos sitios."""
    try:
        return of.traducir(op, rc, salida, entrada)
    except of.Parada as e:
        clase = MAPA_CODIGOS.get(e.codigo, ErrorOrden)
        raise clase(f"{op}: {e}") from None


def _exigir_receptor(op: str, args: list) -> None:
    """0.15.0: lo de Kubernetes lo hace el receptor, no un guion. Sin esto, un Secret acabaría siendo un fichero en el disco."""
    if op.startswith("kubernetes_") or any(of.de_kubernetes(a) for a in args):
        raise NoCubierto("Kubernetes necesita la máquina en «Destinos», en modo restringido y con sus espacios de nombres")


class Guiones(Operaciones):
    """Transporte que ejecuta el MISMO guion de la orden forzada con `sh -c`, en el guest o en el nodo.

    Lo usan `ProxmoxSsh` (ssh al nodo y `pct exec`, como hoy) y `Local`. Cada subclase dice cómo se
    construye el argv (`_argv`); el resto (códigos, huellas, salida) es el de `Operaciones`."""

    ssh = False                           # True si el argv pasa por ssh: un rc 255 es de la conexión

    def _argv(self, lugar: Lugar, guion: str, gargs: list, contenedor) -> list:
        raise NotImplementedError

    def _entorno(self, lugar: Lugar) -> dict | None:
        """El entorno del proceso de la orden; None = el de este proceso (lo de siempre)."""
        return None

    def _por_ssh(self, lugar: Lugar) -> bool:
        """Si la orden de `lugar` pasa por ssh: entonces, y solo entonces, un rc 255 es de la conexión."""
        return bool(self.ssh)

    def _correr(self, lugar: Lugar, op: str, args: list, entrada, tope: int) -> bytes:
        _exigir_receptor(op, args)
        guion, gargs, _tope, contenedor = of.ejecucion(op, [lugar.objetivo, *args])
        rc, salida, _error, excedida = of.correr_con_tope(self._argv(lugar, guion, gargs, contenedor),
                                                          entrada, tope, env=self._entorno(lugar))
        if excedida:
            raise SalidaExcesiva(f"{op}: la salida pasa del tope")
        if self._por_ssh(lugar) and rc == 255:
            raise ErrorConexion(f"ssh a {lugar.nodo} falló")
        return _traducir(op, rc, salida, entrada)


# ── transporte de la orden forzada (producción) ──────────────────────────────

@dataclasses.dataclass(frozen=True)
class Conexion:
    """Cómo llegar a un nodo: a qué host, con qué clave y qué `known_hosts`. Nada más."""
    host: str
    clave: pathlib.Path
    known_hosts: pathlib.Path
    usuario: str = "root"
    ssh: str = "ssh"
    puerto: int = 22
    con_vieja: bool = True       # 0.7.3: mientras dura una rotación de la clave de entrada, ofrecer también la vieja


SUFIJO_VIEJA = ".vieja"          # la clave de entrada anterior, mientras se retira (motor/clave_entrada.py)


def clave_vieja(clave: pathlib.Path) -> pathlib.Path:
    return clave.with_name(clave.name + SUFIJO_VIEJA)


def _opciones_ssh(c: Conexion) -> list:
    puerto = [] if c.puerto == 22 else ["-p", str(int(c.puerto))]
    # 0.7.3: con una rotación a medias, la nueva primero y la vieja después: un sitio que aún no tiene la nueva sigue
    # contestando, y uno que ya no tiene la vieja también.
    vieja = clave_vieja(pathlib.Path(c.clave)) if c.con_vieja else None
    otra = ["-i", str(vieja)] if vieja is not None and vieja.is_file() else []
    return [
        "-F", "/dev/null", "-T",
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "IdentityAgent=none",
        "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={c.known_hosts}",
        "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "ForwardAgent=no",
        "-o", "ForwardX11=no",
        "-o", "ClearAllForwardings=yes",
        "-o", "PasswordAuthentication=no",
        "-o", "KbdInteractiveAuthentication=no",
        "-o", "ConnectTimeout=10",
        "-i", str(c.clave),
        *otra,
        "-l", c.usuario,
        *puerto,
        "--", c.host,
    ]


def motivo_del_nodo(error) -> str:
    """0.5.2: el motivo que la orden forzada escribe en stderr («orden forzada: …»), para que el fallo se entienda (en
    nodo5, «código 4» tapaba «qm guest exec falló (¿agente parado?)»). Son textos fijos del nodo, sin contenidos; aun así
    solo se toma esa línea, sin caracteres de control y con tope."""
    texto = bytes(error or b"").decode("utf-8", "replace")
    for linea in texto.splitlines():
        if linea.startswith("orden forzada: "):
            limpia = re.sub(r"[^\w\s¿?¡!.,:;()«»/+=-]", "", linea[len("orden forzada: "):])
            return " ".join(limpia.split())[:160]
    return ""


def respuesta_de_acceso(salida: str) -> dict:
    """Lo que contesta el nodo a `dar_acceso` (que va firmada: motor/root.py) -> {"receptor", "clave_servidor"}: la clave
    de servidor del CT llega por el nodo, así no hace falta fiarse de la primera conexión."""
    try:
        d = json.loads(salida)
    except ValueError:
        raise ComprobacionFallida("dar_acceso: respuesta que no es JSON") from None
    clave = d.get("clave_servidor") if isinstance(d, dict) else None
    if not isinstance(clave, str) or not clave.startswith("ssh-ed25519 ") or not of.linea_autorizable(clave.encode()) \
            or not isinstance(d.get("receptor"), str) or not re.fullmatch(r"[0-9.]{1,20}", d["receptor"]):
        raise ComprobacionFallida("dar_acceso: respuesta sin una clave de servidor válida")
    return {"receptor": d["receptor"], "clave_servidor": clave}


class Orden(Operaciones):
    """Las operaciones por la orden forzada del nodo: la clave de la bóveda, sin shell ni `pct exec` libre."""

    def __init__(self, conexiones: dict, topologia):
        self.conexiones = dict(conexiones)
        self.topologia = topologia

    def lugar(self, ct) -> Lugar:
        ct = str(ct)
        if not re.fullmatch(r"[0-9]{1,9}", ct):
            raise OrdenRechazada("un CT es un número de guest")
        # 0.5: una VM va igual; el nodo decide si es CT (`pct exec`) o VM (`qm guest exec`) por /etc/pve.
        return Lugar(self.topologia.nodo_de(ct), ct)

    def _correr(self, lugar: Lugar, op: str, args: list, entrada, tope: int) -> bytes:
        c = self.conexiones.get(lugar.nodo)
        if c is None:
            raise ErrorConexion(f"no hay conexión configurada para el nodo {lugar.nodo}")
        orden = shlex.join([op, lugar.objetivo, *args])
        argv = [c.ssh, *_opciones_ssh(c), orden]
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}
        try:
            rc, salida, error, excedida = of.correr_con_tope(argv, entrada, tope, env=env)
        except OSError:
            raise ErrorConexion("no se pudo lanzar ssh")
        if excedida:
            raise SalidaExcesiva("la respuesta del nodo pasa del tope")
        if rc == 0:
            return salida
        if rc == 255:
            raise ErrorConexion(f"ssh a {lugar.nodo} falló")
        clase = MAPA_CODIGOS.get(rc)
        if clase is None:
            raise ErrorOrden(f"código de salida no previsto del nodo: {rc}")
        motivo = motivo_del_nodo(error)
        raise clase(f"{op} en {lugar.nodo}/{lugar.objetivo}: código {rc}" + (f" ({motivo})" if motivo else ""))

    # ── 0.5: lectura para adoptar, inventario y huellas de copias ──────────────
    def inventario(self, nodo: str) -> list:
        """Los CT y VM del nodo, tal como los da el nodo (`inventario nodo`). -> [dict] ya comprobados."""
        return self.inventario_nodo(nodo)["guests"]

    def inventario_nodo(self, nodo: str) -> dict:
        """0.9.1: el inventario con el nivel del propio nodo. -> {"guests": [...], "nivel": "lectura"|…|"", "fallos"}.
        0.9.10: `fallos`, lo que el nodo no pudo preguntar ([] si nada); None si su receptor es anterior y lo calla."""
        salida = self._correr(self.lugar_nodo(nodo), "inventario", [], None, TOPE_SALIDA_TEXTO * 4)
        try:
            d = json.loads(salida.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ComprobacionFallida("el inventario del nodo no es JSON") from None
        guests = d.get("guests") if isinstance(d, dict) else None
        if not isinstance(guests, list):
            raise ComprobacionFallida("el inventario del nodo no tiene la forma esperada")
        limpio = []
        for g in guests:
            if (isinstance(g, dict) and re.fullmatch(r"[0-9]{1,9}", str(g.get("id"))) and g.get("tipo") in ("ct", "vm")
                    and isinstance(g.get("permitido"), bool)):
                limpio.append({"id": str(g["id"]), "tipo": g["tipo"],
                               "nombre": str(g.get("nombre") or "")[:63],
                               "estado": str(g.get("estado") or "desconocido")[:20],
                               "permitido": g["permitido"],
                               **({"nivel": g["nivel"]} if g.get("nivel") in of.NIVELES else {}),
                               **({"agente": g.get("agente") if g.get("agente") in ("no", "activado", "responde")
                                   else "no"} if g["tipo"] == "vm" else {})})
        fallos = d.get("fallos")
        return {"guests": limpio, "nivel": d.get("nivel") if d.get("nivel") in of.NIVELES else "",
                "fallos": [re.sub(r"[^\w\s:/.-]", "", str(f))[:120] for f in fallos[:8]] if isinstance(fallos, list)
                else None}

    def buscar(self, lugar: Lugar) -> list:
        """Ficheros con aspecto de secretos del guest: [(ruta, tamaño, fecha epoch)]. Sin contenidos."""
        salida = self._correr(lugar, "buscar", [], None, TOPE_SALIDA)
        res = []
        for linea in salida.decode("utf-8", "replace").splitlines():
            partes = linea.split(" ", 2)
            if (len(partes) == 3 and re.fullmatch(r"[0-9]{1,12}", partes[0]) and re.fullmatch(r"[0-9]{1,12}", partes[1])
                    and of.ruta_ok(partes[2])):
                res.append((partes[2], int(partes[0]), int(partes[1])))
        return res

    def servicios(self, lugar: Lugar) -> dict:
        """0.7.2: los proyectos de docker compose y las unidades de systemd que corren en el guest o la máquina.
        -> {"compose": [{proyecto, dir, ficheros, contenedores, dentro}], "systemd": [unidad]}, validado otra vez aquí:
        lo que contesta el otro lado no se cree a ciegas."""
        salida = self._correr(lugar, "servicios", [], None, TOPE_SALIDA_TEXTO * 4)
        return servicios_validos(salida)

    def vivo(self, lugar: Lugar, variables, unidades=(), ficheros=()) -> dict:
        """0.7.2: lo que necesita «¿usa el proceso vivo lo que dice el vault?» (motor/verificacion/vivo.py): el entorno
        de los contenedores del guest o la máquina, solo con las `variables` pedidas; cuándo arrancó cada unidad y
        cuándo cambió cada fichero. Con el receptor, contenedores, unidades y ficheros los dice su configuración
        firmada (`unidades` y `ficheros` se ignoran: son para un destino libre).
        -> {"contenedores": [{"nombre", "entorno": {VAR: valor}}], "unidades": {u: epoch|None}, "ficheros": {...}}"""
        nombres = _nombres_vivo(variables)
        salida = self._correr(lugar, "vivo", [], ("\n".join(nombres) + "\n").encode(), TOPE_SALIDA)
        return vivo_valido(salida, set(nombres))

    def leer_adoptar(self, lugar: Lugar, ruta: str) -> bytes:
        """Un fichero del guest dentro de las carpetas permitidas del nodo (para adoptarlo)."""
        _validar("ruta", ruta)
        return self._correr(lugar, "leer_adoptar", [ruta], None, TOPE_SALIDA)

    def huellas_copias(self, lugar: Lugar, huellas) -> tuple[list, bool]:
        """Dónde aparece alguno de los valores de `huellas` (sha256): -> ([(huella, dónde)], completo). El nodo lee y
        compara; aquí solo llegan las huellas que casan."""
        pedidas = sorted({h for h in huellas})
        if not pedidas or len(pedidas) > of.TOPE_HUELLAS or not all(of.HUELLA_HEX.fullmatch(h) for h in pedidas):
            raise OrdenRechazada("huellas no válidas")
        salida = self._correr(lugar, "huellas_copias", [], ("\n".join(pedidas) + "\n").encode(), TOPE_SALIDA)
        lineas = salida.decode("utf-8", "replace").splitlines()
        if not lineas or lineas[-1] not in ("COMPLETO", "INCOMPLETO"):
            raise ComprobacionFallida("respuesta de huellas_copias sin final")
        res = []
        for l in lineas[:-1]:
            h, _, donde = l.partition(" ")
            if h in pedidas and (of.ruta_ok(donde) or re.fullmatch(r"docker:[0-9a-f]{6,64}", donde)):
                res.append((h, donde))
        return res, lineas[-1] == "COMPLETO"

    def inventario_maquina(self, nombre: str) -> dict:
        """0.7.1: lo que contesta el receptor de una máquina (`inventario nodo` en modo `maquina`): la versión del
        receptor y sus contenedores Docker. -> {"receptor", "docker", "contenedores": [{"nombre", "estado"}]}."""
        salida = self._correr(self.lugar_nodo(nombre), "inventario", [], None, TOPE_SALIDA_TEXTO * 4)
        try:
            d = json.loads(salida.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ComprobacionFallida("el inventario de la máquina no es JSON") from None
        if not isinstance(d, dict) or d.get("modo") != of.MODO_MAQUINA or not isinstance(d.get("contenedores"), list):
            raise ComprobacionFallida("esa máquina no contesta como un destino (¿es un nodo de Proxmox?)")
        receptor = str(d.get("receptor") or "")
        contenedores = [{"nombre": c["nombre"], "estado": c["estado"]} for c in d["contenedores"][:MAX_CONTENEDORES]
                        if isinstance(c, dict) and isinstance(c.get("nombre"), str)
                        and of.CONTENEDOR.fullmatch(c["nombre"]) and isinstance(c.get("estado"), str)
                        and ESTADO.fullmatch(c["estado"])]
        return {"receptor": receptor if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){1,3}", receptor) else "",
                "docker": d.get("docker") is True, "contenedores": contenedores,
                **({"nivel": d["nivel"]} if d.get("nivel") in of.NIVELES else {})}

    def configurar_nodo(self, nodo: str, envoltorio: bytes) -> str:
        """Manda al nodo una configuración firmada (`configurar nodo`, fase E). `envoltorio` es el JSON de
        `boveda.nodos_config.envolver`: el contenido firmado y su firma, por stdin. -> «serie N huella H»."""
        if not isinstance(envoltorio, (bytes, bytearray)) or not envoltorio:
            raise OrdenRechazada("la configuración firmada no puede estar vacía")
        salida = self._correr(self.lugar_nodo(nodo), of.OPERACION_CONFIGURAR, [], bytes(envoltorio),
                              TOPE_SALIDA_TEXTO)
        texto = salida.decode("utf-8", "replace").strip()
        if not re.fullmatch(r"serie [0-9]{1,16} huella [0-9a-f]{16}", texto):
            raise ComprobacionFallida("el nodo no confirmó la configuración con el formato esperado")
        return texto


CARGA = re.compile(r"[a-z]{1,63}/[a-z0-9][a-z0-9.-]{0,252}")
TEXTO_KUBERNETES = re.compile(r"[^\x00-\x1f\x7f<>]{0,300}")


def kubernetes_valido(salida: bytes) -> dict:
    """La respuesta de `kubernetes_estado`, campo a campo: viene de otra máquina y acaba en la web."""
    mal = ComprobacionFallida("la respuesta de Kubernetes no tiene la forma esperada")
    try:
        d = json.loads(salida.decode("utf-8"))
        numero = lambda x: x is None or (isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 10 ** 12)  # noqa: E731
        texto = lambda x: isinstance(x, str) and TEXTO_KUBERNETES.fullmatch(x) is not None                       # noqa: E731
        claves = lambda xs: isinstance(xs, list) and all(isinstance(x, str) and of.CLAVE_DE_SECRET.fullmatch(x) for x in xs)  # noqa: E731
        if not (isinstance(d["existe"], bool) and texto(d["impide"]) and texto(d["repone"]) and numero(d["cambiado"])
                and claves(d["claves"]) and claves(d["fuera"]) and isinstance(d["usan"], list) and len(d["usan"]) <= 1000):
            raise mal
        usan = [{k: c[k] for k in ("carga", "reinicia", "listos", "quiere", "lista", "motivo", "desde", "exige")} for c in d["usan"]]
        if not all(CARGA.fullmatch(c["carga"]) and isinstance(c["reinicia"], bool) and isinstance(c["lista"], bool)
                   and numero(c["listos"]) and numero(c["quiere"]) and texto(c["motivo"]) and numero(c["desde"]) and claves(c["exige"]) for c in usan):
            raise mal
    except (ValueError, KeyError, TypeError):
        raise mal from None
    return {**{k: d[k] for k in ("existe", "impide", "repone", "cambiado", "claves", "fuera")}, "usan": usan}


def servicios_validos(salida: bytes) -> dict:
    try:
        d = json.loads(salida.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ComprobacionFallida("la lista de servicios no es JSON") from None
    if not isinstance(d, dict) or not isinstance(d.get("compose"), list) or not isinstance(d.get("systemd"), list):
        raise ComprobacionFallida("la lista de servicios no tiene la forma esperada")
    compose = []
    for p in d["compose"][:of.MAX_SERVICIOS]:
        if not (isinstance(p, dict) and isinstance(p.get("proyecto"), str) and of.PROYECTO_COMPOSE.fullmatch(p["proyecto"])
                and isinstance(p.get("dir"), str) and of.ruta_ok(p["dir"]) and isinstance(p.get("ficheros"), list)
                and isinstance(p.get("contenedores"), list) and isinstance(p.get("dentro"), bool)):
            continue
        ficheros = [f for f in p["ficheros"][:8] if isinstance(f, str) and of.ruta_ok(f)]
        contenedores = [c for c in p["contenedores"][:50] if isinstance(c, str) and of.CONTENEDOR.fullmatch(c)]
        compose.append({"proyecto": p["proyecto"], "dir": p["dir"], "ficheros": ficheros,
                        "contenedores": contenedores, "dentro": p["dentro"]})
    systemd = [u for u in d["systemd"][:of.MAX_SERVICIOS] if isinstance(u, str) and of.UNIDAD.fullmatch(u)]
    return {"compose": compose, "systemd": systemd}


def _nombres_vivo(variables) -> list:
    nombres = sorted(set(variables))
    if not nombres or len(nombres) > of.MAX_VIVO_VARIABLES or not all(isinstance(n, str) and of.VARIABLE_VIVO.fullmatch(n)
                                                                    for n in nombres):
        raise OrdenRechazada("variables no válidas para vivo")
    return nombres


def vivo_valido(salida: bytes, pedidas: set) -> dict:
    """La respuesta de `vivo`, validada otra vez aquí, con los valores ya decodificados (nunca se imprimen)."""
    import base64
    try:
        d = json.loads(salida.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ComprobacionFallida("la respuesta de vivo no es JSON") from None
    if not isinstance(d, dict) or not isinstance(d.get("contenedores"), list) \
            or not isinstance(d.get("unidades"), dict) or not isinstance(d.get("ficheros"), dict):
        raise ComprobacionFallida("la respuesta de vivo no tiene la forma esperada")
    contenedores = []
    for c in d["contenedores"][:of.MAX_VIVO_CONTENEDORES]:
        if not (isinstance(c, dict) and isinstance(c.get("nombre"), str) and of.CONTENEDOR.fullmatch(c["nombre"])
                and isinstance(c.get("entorno"), dict)):
            continue
        entorno = {}
        for k, v in c["entorno"].items():
            if k in pedidas and isinstance(v, str):
                try:
                    entorno[k] = base64.b64decode(v, validate=True).decode("utf-8", "replace")
                except ValueError:
                    continue
        contenedores.append({"nombre": c["nombre"], "entorno": entorno})

    def epochs(x, valido):
        return {k: v for k, v in list(x.items())[:of.MAX_SERVICIOS]
                if valido(k) and (v is None or (isinstance(v, int) and not isinstance(v, bool) and v >= 0))}
    return {"contenedores": contenedores,
            "unidades": epochs(d["unidades"], lambda u: isinstance(u, str) and bool(of.UNIDAD.fullmatch(u))),
            "ficheros": epochs(d["ficheros"], lambda f: isinstance(f, str) and of.ruta_ok(f))}


def armar_lote(ordenes: list, ahora: int, vida: int = 300) -> bytes:
    """0.9.2: el lote que firma la passkey: [(nodo, op, args, contenido en bytes)] -> JSON canónico (lo que se firma
    es sha256 de estos bytes, tal cual). Cada orden se manda después con `firmada OBJETIVO ÍNDICE`."""
    import secrets
    if not ordenes or len(ordenes) > of.MAX_ORDENES_LOTE or not 0 < vida <= of.MAX_VIDA_LOTE:
        raise OrdenRechazada("lote vacío, demasiado grande o con una vida que no vale")
    lote = {"v": 1, "tipo": "boveda-lote", "emitido": int(ahora), "caduca": int(ahora) + vida,
            "nonce": secrets.token_hex(16),
            "ordenes": [{"nodo": n, "op": o, "args": list(a), "contenido": hashlib.sha256(c or b"").hexdigest()}
                        for n, o, a, c in ordenes]}
    return json.dumps(lote, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def huella_de_blob(blob: str) -> str:
    """«SHA256:…», la de `ssh-keygen -lf`, del blob en base64 de una clave pública."""
    import base64
    try:
        crudo = base64.b64decode(blob, validate=True)
    except ValueError:
        return ""
    return "SHA256:" + base64.b64encode(hashlib.sha256(crudo).digest()).decode("ascii").rstrip("=")


def claves_listar_valido(salida: bytes) -> dict:
    """0.9.1: la respuesta de `claves_listar`, validada otra vez aquí campo a campo (lo que contesta el otro lado no
    se cree a ciegas) y con la huella de cada clave. Ningún blob que no sea base64 de una pública sale."""
    try:
        d = json.loads(salida.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ComprobacionFallida("la lista de claves no es JSON") from None
    if not isinstance(d, dict) or not isinstance(d.get("privadas"), list) or not isinstance(d.get("autorizadas"), list):
        raise ComprobacionFallida("la lista de claves no tiene la forma esperada")
    privadas, autorizadas = [], []
    for p in d["privadas"][:of.MAX_CLAVES_LISTAR]:
        if not (isinstance(p, dict) and isinstance(p.get("usuario"), str) and of.USUARIO_SSH.fullmatch(p["usuario"])
                and isinstance(p.get("ruta"), str) and of.ruta_ok(p["ruta"])):
            continue
        if isinstance(p.get("blob"), str) and p.get("tipo") in of.TIPOS_LISTAR and of.BLOB_LISTAR.fullmatch(p["blob"]):
            h = huella_de_blob(p["blob"])
        else:
            h = p.get("huella") if isinstance(p.get("huella"), str) and of.HUELLA_SHA256_TXT.fullmatch(p["huella"]) \
                else ""
        privadas.append({"usuario": p["usuario"], "ruta": p["ruta"], "huella": h,
                         "tipo": p.get("tipo") if p.get("tipo") in of.TIPOS_LISTAR else ""})
    for a in d["autorizadas"][:of.MAX_CLAVES_LISTAR]:
        if not (isinstance(a, dict) and isinstance(a.get("usuario"), str) and of.USUARIO_SSH.fullmatch(a["usuario"])
                and a.get("tipo") in of.TIPOS_LISTAR and isinstance(a.get("blob"), str)
                and of.BLOB_LISTAR.fullmatch(a["blob"])):
            continue
        h = huella_de_blob(a["blob"])
        if not h:
            continue
        desde = a.get("desde") if isinstance(a.get("desde"), str) and of.DESDE_LISTAR.fullmatch(a["desde"]) else ""
        com = a.get("comentario") if isinstance(a.get("comentario"), str) \
            and of.COMENTARIO_LISTAR.fullmatch(a["comentario"]) else ""
        autorizadas.append({"usuario": a["usuario"], "tipo": a["tipo"], "huella": h, "desde": desde,
                            "command": a.get("command") is True, "comentario": com})
    return {"privadas": privadas, "autorizadas": autorizadas}


class SshLibre(Guiones):
    """0.7.1, un destino en modo libre: el MISMO guion de cada operación, por ssh directo con la clave y el known_hosts
    de la bóveda (las opciones cerradas de `_opciones_ssh`), sin orden forzada en el destino. Quien tenga la clave
    tiene una shell de ese usuario: por eso la web lo marca en rojo."""

    ssh = True
    # 0.7.2: Explorar e importar, con la misma lectura de la respuesta que la orden forzada (ver `_explorar`).
    buscar = Orden.buscar
    servicios = Orden.servicios
    leer_adoptar = Orden.leer_adoptar
    huellas_copias = Orden.huellas_copias      # 0.7.2: buscar copias antes de rotar, también en un destino libre
    claves_listar = Orden.claves_listar        # 0.9.1: el mismo guion; la salida se filtra aquí

    def __init__(self, conexiones: dict):
        self.conexiones = dict(conexiones)

    def lugar(self, ct) -> Lugar:
        return Lugar(str(ct), of.OBJETIVO_LOCAL)

    def _entorno(self, lugar: Lugar) -> dict:
        return {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}

    def _argv(self, lugar: Lugar, guion: str, gargs: list, contenedor) -> list:
        c = self.conexiones.get(lugar.nodo)
        if c is None:
            raise ErrorConexion(f"no hay conexión configurada para el destino {lugar.nodo}")
        prefijo = ["docker", "exec", "-i", contenedor] if contenedor is not None else []
        return [c.ssh, *_opciones_ssh(c), shlex.join([*prefijo, "sh", "-c", guion, "_", *gargs])]

    def _correr(self, lugar: Lugar, op: str, args: list, entrada, tope: int) -> bytes:
        _exigir_receptor(op, args)
        if op in ("buscar", "servicios", "leer_adoptar", "huellas_copias"):
            return self._explorar(lugar, op, args, tope, entrada)
        if op == "claves_listar":
            # 0.9.1: sin receptor que filtre allí, se filtra aquí con la misma función.
            rc, salida, _error, excedida = of.correr_con_tope(
                self._argv(lugar, of.GUION_CLAVES_LISTAR, [], None), None, tope, env=self._entorno(lugar))
            if excedida:
                raise SalidaExcesiva("claves_listar: la salida pasa del tope")
            if rc == 255:
                raise ErrorConexion(f"ssh a {lugar.nodo} falló")
            if rc != 0:
                raise FalloComando(f"claves_listar en {lugar.nodo}: código {rc}")
            return of.claves_listadas(salida)
        if op == "entrada":
            # 0.7.3: sin receptor, la línea `boveda-libre` del usuario, con el mismo contrato que `entrada` del receptor.
            rc, salida, _error, excedida = of.correr_con_tope(
                self._argv(lugar, GUION_ENTRADA_LIBRE, [args[0]], None), entrada, tope, env=self._entorno(lugar))
            if excedida:
                raise SalidaExcesiva("entrada: la salida pasa del tope")
            if rc == 255:
                raise ErrorConexion(f"ssh a {lugar.nodo} falló")
            if rc != 0:
                raise {3: NoExiste, 7: CambioConcurrente}.get(rc, OrdenRechazada if rc in (2, 8, 9) else FalloComando)(
                    f"entrada en {lugar.nodo}: " + MOTIVOS_ENTRADA_LIBRE.get(rc, f"código {rc}"))
            return salida
        guion, gargs, _tope, contenedor = of.ejecucion(op, [lugar.objetivo, *args])
        if op.startswith("cerrojo_"):
            gargs = [of.CERROJO_MAQUINA, *gargs[1:]]          # el de una máquina, como con el receptor
        rc, salida, _error, excedida = of.correr_con_tope(self._argv(lugar, guion, gargs, contenedor),
                                                          entrada, tope, env=self._entorno(lugar))
        if excedida:
            raise SalidaExcesiva(f"{op}: la salida pasa del tope")
        if rc == 255:
            raise ErrorConexion(f"ssh a {lugar.nodo} falló")
        return _traducir(op, rc, salida, entrada)

    def vivo(self, lugar: Lugar, variables, unidades=(), ficheros=()) -> dict:
        """0.7.2, en modo libre: el mismo guion por ssh. Sin configuración firmada que diga qué contenedores son de la
        bóveda, se miran todos (quien tiene la clave ya tiene una shell allí); unidades y ficheros, los que diga el
        cliente, y nada de la lista negra de una máquina."""
        nombres = _nombres_vivo(variables)
        unidades = [u for u in unidades if isinstance(u, str) and of.UNIDAD.fullmatch(u)][:of.MAX_SERVICIOS]
        ficheros = [f for f in ficheros if isinstance(f, str) and of.ruta_ok(f) and not of.bloqueada(f, nodo=False)
                    and not of.bloqueada_maquina(f)][:of.MAX_SERVICIOS]
        argv = self._argv(lugar, of.GUION_VIVO, [str(len(unidades)), *unidades, *ficheros], None)
        rc, salida, _error, excedida = of.correr_con_tope(argv, None, TOPE_SALIDA, env=self._entorno(lugar))
        if excedida:
            raise SalidaExcesiva("vivo: la salida pasa del tope")
        if rc == 255:
            raise ErrorConexion(f"ssh a {lugar.nodo} falló")
        if rc != 0:
            raise FalloComando(f"vivo en {lugar.nodo}: código {rc}")
        return vivo_valido(of.vivo_de(salida, set(nombres), None, None, unidades, ficheros), set(nombres))

    def _explorar(self, lugar: Lugar, op: str, args: list, tope: int, entrada: bytes | None = None) -> bytes:
        """0.7.2: Explorar en modo libre. Los mismos guiones que el receptor, por ssh, con las raíces de exploración
        de un destino libre (no tiene límites propios) y la misma lista negra de una máquina, aplicada aquí.
        `huellas_copias`: sin receptor que compare allí, la cosecha llega aquí y se compara en memoria (la bóveda ya
        tiene una shell en esa máquina); solo salen las huellas que casan, como con el receptor."""
        raices = list(of.RAICES_EXPLORAR_LIBRE)
        if op == "huellas_copias":
            pedidas = of._huellas_pedidas(entrada)
            raices = [*raices, *(r for r in of.RAICES_BUSQUEDA_EXTRA if r not in raices)]
            guion, gargs = of.GUION_COSECHA, [str(of.COSECHA_CT), str(of.COSECHA_FICHERO), *raices]
            tope = of.COSECHA_CT * 4 // 3 + (1 << 20)
        elif op == "leer_adoptar":
            ruta = args[0]
            if not of.ruta_ok(ruta) or of.bloqueada(ruta, nodo=False) or of.bloqueada_maquina(ruta) \
                    or not any(ruta.startswith(r + "/") for r in raices):
                raise OrdenRechazada("ruta que la bóveda no lee en una máquina")
            guion, gargs = of.GUION_LEER_ADOPTAR, [ruta]
        elif op == "buscar":
            guion, gargs = of.GUION_BUSCAR, [str(of.BUSCAR_PROFUNDIDAD), str(of.BUSCAR_MAX), *raices]
        else:
            guion, gargs = of.GUION_SERVICIOS, []
        rc, salida, _error, excedida = of.correr_con_tope(self._argv(lugar, guion, gargs, None), None, tope,
                                                          env=self._entorno(lugar))
        if excedida:
            raise SalidaExcesiva(f"{op}: la salida pasa del tope")
        if rc == 255:
            raise ErrorConexion(f"ssh a {lugar.nodo} falló")
        if op == "leer_adoptar":
            return _traducir("leer", rc, salida, None)
        if rc != 0:
            raise FalloComando(f"{op} en {lugar.nodo}: código {rc}")
        if op == "buscar":
            return of.filtrar_busqueda(salida, raices, maquina=True)
        if op == "huellas_copias":
            return of.huellas_en_cosecha(salida, pedidas, raices, maquina=True)
        return of.servicios_de(salida, raices, maquina=True)


# ── 0.7.3: la clave de entrada ──────────────────────────────────────────────

def claves_de_entrada_ok(salida: bytes, accion: str, linea: str) -> list:
    """Lo que devolvió `entrada`, comprobado: líneas «tipo blob» válidas, como mucho dos, y con `anadir` la nueva entre
    ellas; con `dejar`, solo ella."""
    try:
        lineas = [l for l in salida.decode("ascii").split("\n") if l]
    except UnicodeDecodeError:
        raise ComprobacionFallida("entrada: respuesta que no es texto")
    if len(lineas) > of.MAX_CLAVES_ENTRADA or not all(of.linea_autorizable(l.encode()) for l in lineas):
        raise ComprobacionFallida("entrada: respuesta que no son claves de la bóveda")
    if accion == "anadir" and linea not in lineas or accion == "dejar" and lineas != [linea]:
        raise ComprobacionFallida("entrada: la clave no quedó como se pidió")
    return lineas


# Modo libre: la misma operación sobre ~/.ssh/authorized_keys del usuario y su línea `restrict,from="IP" tipo blob
# boveda-libre` (instalar_nodo.LINEA_AK_LIBRE). $1: leer|anadir|dejar; la clave, por stdin. Salida: «tipo blob» de las
# líneas de la bóveda que quedan. 2 no es una clave · 3 no hay línea de la bóveda · 7 ya está en otra línea ·
# 8 ya hay dos · 9 enlace o no es un fichero.
GUION_ENTRADA_LIBRE = r'''
set -u
umask 077
d="$HOME/.ssh"; ak="$d/authorized_keys"
{ [ -L "$d" ] || [ -L "$ak" ] || [ ! -d "$d" ]; } && exit 9
[ -f "$ak" ] || exit 3
nueva=$(head -c 9000 | head -n 1)
case "$1" in leer) ;; *) printf '%s\n' "$nueva" | grep -Eq '^[a-z0-9-]{7,32} [A-Za-z0-9+/]{16,}={0,2}$' || exit 2 ;; esac
tmp=$(mktemp "$d/.boveda-XXXXXX") || exit 4
awk -v acc="$1" -v nueva="$nueva" '
  function suya(l) { return l ~ /^restrict,from="[0-9A-Fa-f:.]+" [a-z0-9-]+ [A-Za-z0-9+\/=]+ boveda-libre$/ }
  { l[NR] = $0; if (suya($0)) { n++; s[NR] = 1; if ($3 == nb) esta = 1 } else if ($0 !~ /^[ \t]*#/) {
      for (i = 1; i <= NF; i++) if ($i == nb) otra = 1 } }
  BEGIN { split(nueva, p, " "); nt = p[1]; nb = p[2] }
  END {
    if (acc != "leer") { if (otra) exit 7; if (!n) exit 3 }
    if (acc == "anadir" && !esta && n >= 2) exit 8
    if (acc == "dejar" && !esta) exit 2
    for (i = 1; i <= NR; i++) {
      if (acc == "dejar" && s[i]) { split(l[i], q, " "); if (q[3] != nb) continue }
      print l[i]
      if (s[i] && !primera) primera = i
    }
    if (acc == "anadir" && !esta) { split(l[primera], q, " "); print q[1] " " nt " " nb " boveda-libre" }
  }' "$ak" > "$tmp" || { rc=$?; rm -f "$tmp"; exit "$rc"; }
if [ "$1" != leer ]; then chmod 600 "$tmp" && mv -f "$tmp" "$ak" || { rm -f "$tmp"; exit 4; }; else rm -f "$tmp"; fi
awk '/^restrict,from="[0-9A-Fa-f:.]+" [a-z0-9-]+ [A-Za-z0-9+\/=]+ boveda-libre$/ { print $2 " " $3 }' "$ak"
'''
MOTIVOS_ENTRADA_LIBRE = {2: "eso no es una clave de la bóveda aquí", 3: "no hay línea de la bóveda (boveda-libre)",
                         7: "esa clave ya está en otra línea de authorized_keys", 8: "ya hay dos claves de la bóveda",
                         9: "~/.ssh o authorized_keys es un enlace o no es lo que debe"}


# ── configuración del nodo, desde el registro ───────────────────────────────

@dataclasses.dataclass
class Construccion:
    """Lo que sale de construir la configuración de un nodo: la configuración, lo que no se cubre y
    cuántos destinos son manuales (la bóveda no los escribe, por diseño)."""
    configuracion: dict
    no_cubiertos: list
    manuales: int


@dataclasses.dataclass
class _Contexto:
    """Lo que se va acumulando mientras se clasifican los destinos de un nodo."""
    nodo: str
    topo: object
    desp: dict
    cts: dict = dataclasses.field(default_factory=dict)
    nodo_ficheros: dict = dataclasses.field(default_factory=dict)
    postfix_mapa: str | None = None
    faltan: list = dataclasses.field(default_factory=list)
    manuales: int = 0
    maquina: bool = False                 # 0.7.1: `nodo` es un destino (una máquina), no un nodo de Proxmox

    def falta(self, donde, motivo):
        self.faltan.append((donde, motivo))

    def ct(self, ct) -> dict:
        return self.cts.setdefault(str(ct), {"ficheros": {}, "directorios_compose": set(), "unidades": set(),
                                             "contenedores": {}, "postgres": {}})


def _fijar(mapa: dict, ruta: str, valor: str, ctx, donde) -> None:
    """Guarda el modo de una ruta. Si dos destinos la nombran, el que fija el modo gana a «-»; dos modos
    fijados distintos son un conflicto (no se adivina cuál vale)."""
    previo = mapa.get(ruta)
    if previo is None or previo == valor:
        mapa[ruta] = valor
        return
    if valor == "-":
        return
    if previo == "-":
        mapa[ruta] = valor
        return
    ctx.falta(donde, f"la ruta {ruta} tiene dos modos fijados distintos: {previo} y {valor}")


def _valor_cfg(modo: str, dueno: str | None) -> str:
    """Lo que la configuración guarda por ruta: «0600», o «0640 usuario:grupo» si la ruta tiene dueño."""
    return modo if not dueno else f"{modo} {dueno}"


def construir(datos, nodo: str, *, maquina: bool = False) -> Construccion:
    """La configuración de la orden forzada para `nodo`, a partir del registro y la topología.

    Cada destino se clasifica una vez: manual (no es de la bóveda), no cubierto (sale en la lista con
    su motivo) o una entrada de la configuración. El resultado pasa por `validar_configuracion`, la
    misma validación que hace el nodo al cargarla: lo que se genera siempre se puede cargar.

    0.7.1, `maquina`: `nodo` es un destino de «Destinos» (`ct: vps-web` en el mapa). Lo suyo, ficheros, contenedores,
    programas y bases, va en la entrada `maquina` de la configuración, con la forma de un CT (clave «local»)."""
    reg = _registro.cargar(datos.mapa)
    # Una bóveda recién creada aún no tiene la sección `despliegues` (sale con el primer programa): sin programas, la
    # configuración del nodo no tiene destinos. Una sección que está pero no vale sigue fallando cerrado.
    sin_programas = "despliegues" not in (_registro._leer(datos.mapa) or {})
    ctx = _Contexto(nodo=nodo, topo=datos.topologia, desp={} if sin_programas else _registro.despliegues(datos.mapa),
                    maquina=maquina)

    for nombre, e in ctx.desp.items():
        ct = str(e["ct"])
        if maquina:
            if ct != nodo:
                continue
            ct = of.OBJETIVO_LOCAL
        elif not re.fullmatch(r"[0-9]{1,9}", ct):
            continue        # 0.4.15: una máquina con nombre (`ct: web1`) no es un guest de ningún nodo
        elif ctx.topo.nodo_de(ct) != nodo:
            continue
        if of.de_kubernetes(e["env"]):
            # 0.15.0: un Secret. No tiene carpeta ni unidad: la receptora reinicia lo que lo usa.
            if not maquina:
                ctx.falta(nombre, "un Secret de Kubernetes va en una máquina de «Destinos», no en un CT")
                continue
            entrada = ctx.ct(ct)
            _fijar(entrada["ficheros"], e["env"], "0600", ctx, nombre)
            entrada.setdefault("kubernetes", {})[e["env"]] = nombre
            continue
        unidad = e["unidad"] or nombre
        if not of.ruta_ok(e["env"]):
            ctx.falta(nombre, f"ruta del .env no permitida por la orden: {e['env']!r}")
            continue
        if not of.UNIDAD.fullmatch(unidad):
            ctx.falta(nombre, f"unidad no permitida por la orden: {unidad!r}")
            continue
        entrada = ctx.ct(ct)
        _fijar(entrada["ficheros"], e["env"], "0600", ctx, nombre)
        entrada["directorios_compose"].add(posixpath.dirname(e["env"]))
        entrada["unidades"].add(unidad)

    for seccion in ("services", "infrastructure"):
        for secreto, s in (reg.get(seccion) or {}).items():
            for d in s.get("destinos") or []:
                if _clasificar(secreto, d, ctx):
                    ctx.manuales += 1
    _roles_de_bases(datos, ctx)

    cfg: dict = {"version": 1, "cts": {}}
    for ct, e in sorted(ctx.cts.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else -1):
        # 0.7.1: lo de una máquina va en `maquina`; lo de un CT, en `cts`.
        donde, clave = (cfg, "maquina") if ct == of.OBJETIVO_LOCAL else (cfg["cts"], ct)
        donde[clave] = {
            "ficheros": dict(sorted(e["ficheros"].items())),
            "directorios_compose": sorted(e["directorios_compose"]),
            "unidades": sorted(e["unidades"]),
            "contenedores": {c: dict(sorted(f.items())) for c, f in sorted(e["contenedores"].items())},
            "postgres": {b: {r: {"columnas": sorted(t["columnas"]), "condiciones": sorted(t["condiciones"])}
                             for r, t in sorted(rels.items())}
                         for b, rels in sorted(e["postgres"].items())},
        }
        if e.get("kubernetes"):
            donde[clave]["kubernetes"] = dict(sorted(e["kubernetes"].items()))
        if e.get("roles"):
            # 0.7.2: solo si hay alguno; así la configuración de quien no rota bases no cambia.
            donde[clave]["roles"] = {k: dict(sorted(v.items())) for k, v in sorted(e["roles"].items()) if v}
        if e.get("autorizadas"):
            # 0.7.3: lo mismo con las claves SSH que se ponen en authorized_keys.
            donde[clave]["autorizadas"] = {u: sorted(c) for u, c in sorted(e["autorizadas"].items())}
    if maquina:
        cfg.setdefault("maquina", {"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {},
                                   "postgres": {}})
    if ctx.nodo_ficheros:
        cfg["nodo_ficheros"] = dict(sorted(ctx.nodo_ficheros.items()))
    if ctx.postfix_mapa:
        cfg["postfix_mapa"] = ctx.postfix_mapa
    of.validar_configuracion(cfg)
    return Construccion(configuracion=cfg, no_cubiertos=ctx.faltan, manuales=ctx.manuales)


def _donde_en_nodo(ct, ctx: _Contexto) -> str | None:
    """La clave de `ct` en la configuración de este nodo («local» en una máquina), o None si no es suyo."""
    s = str(ct)
    if ctx.maquina:
        return of.OBJETIVO_LOCAL if s == ctx.nodo else None
    if re.fullmatch(r"[0-9]{1,9}", s) and ctx.topo.nodo_de(s) == ctx.nodo:
        return s
    return None


def _roles_de_bases(datos, ctx: _Contexto) -> None:
    """0.7.2: los roles de `bases_de_datos` (boveda.yaml) cuya base vive en este nodo o máquina: la bóveda puede
    cambiarles la contraseña por las operaciones (`postgres_rol`, `mysql_usuario`) y probarla."""
    bases = getattr(datos, "bases", None)
    if bases is None:
        return
    for rol, spec in (bases.postgres or {}).items():
        ct_bd = (spec[3] if len(spec) > 3 else None) or bases.postgres_ct
        if ct_bd is None:
            continue
        donde = _donde_en_nodo(ct_bd, ctx)
        if donde is None:
            continue
        rol_real = (spec[5] if len(spec) > 5 else None) or rol
        x = {"contenedor": (spec[4] if len(spec) > 4 else None) or "-", "base": spec[2]}
        pg = ctx.ct(donde).setdefault("roles", {}).setdefault("postgres", {})
        if pg.get(rol_real, x) != x:
            ctx.falta(f"bases_de_datos.postgres.{rol}", f"el rol {rol_real} está dos veces con otra base o contenedor")
            continue
        pg[rol_real] = x
    for rol, (_clave, ct, base, host) in (bases.mysql or {}).items():
        donde = _donde_en_nodo(ct, ctx)
        if donde is not None:
            ctx.ct(donde).setdefault("roles", {}).setdefault("mysql", {})[f"{rol}@{host}"] = {"base": base}


def _clasificar(secreto: str, d, ctx: _Contexto) -> bool:
    """Clasifica un destino para el nodo de `ctx`. Devuelve True si es manual (la bóveda no lo escribe)."""
    if not isinstance(d, dict):
        ctx.falta(secreto, "destino que no es un diccionario")
        return False
    if str(d.get("escritura") or "").startswith("manual"):
        return True
    ct = d.get("ct")
    donde = f"{secreto} -> {ct}"
    if ct is None:
        ctx.falta(donde, "destino sin ct")
        return False
    es_nodo = isinstance(ct, str)
    ct_mapa = ct                          # como lo dice el mapa (en una máquina, su nombre)
    if ctx.maquina:
        # 0.7.1: solo lo de esta máquina, y como en un CT (su clave en la configuración es «local»).
        if not es_nodo or ct != ctx.nodo:
            return False
        es_nodo, ct = False, of.OBJETIVO_LOCAL
    else:
        lugar = ct if es_nodo else ctx.topo.nodo_de(ct)
        if lugar != ctx.nodo:
            return False
    formato = d.get("formato")
    modo = d.get("modo", "0600")
    if not isinstance(modo, str) or not of.MODO_ARG.fullmatch(modo):
        ctx.falta(donde, f"modo no permitido: {modo!r}")
        return False
    # El modo y el dueño solo los fija la bóveda en un fichero entero (fichero, pem); en un formato
    # parcial el modo del fichero se deja como está, como hacían los guiones (`-`). Lo dice la entrega (5c).
    if formato not in of_formatos.FIJA_MODO:
        modo = "-"
    dueno = d.get("dueno") if formato in of_formatos.FICHERO_ENTERO else None
    if dueno is not None and not (isinstance(dueno, str) and of.DUENO_CFG.fullmatch(dueno)):
        ctx.falta(donde, f"dueño no permitido: {dueno!r}")
        return False
    valor = _valor_cfg(modo, dueno)

    if formato == "postgres_fila":
        if es_nodo:
            ctx.falta(donde, "postgres_fila en un nodo")
            return False
        base, var = d.get("fichero"), d.get("var") or ""
        m = FORMULA_POSTGRES.fullmatch(var)
        if not base or not m:
            ctx.falta(donde, "postgres_fila sin base o con una var que no se entiende")
            return False
        rel, col, cond_col = m.group(1), m.group(2), m.group(3)
        t = ctx.ct(ct)["postgres"].setdefault(base, {}).setdefault(rel, {"columnas": set(), "condiciones": set()})
        t["columnas"].add(col)
        t["condiciones"].add(cond_col)
        return False

    if formato == "authorized_keys":
        # 0.7.3: no es una ruta sino un usuario; la receptora lo escribe con `autorizar`, y solo si sus límites
        # (`ssh_usuarios`, que pone la persona en la máquina) lo dejan.
        usuario = d.get("fichero")
        if es_nodo:
            ctx.falta(donde, "authorized_keys en un nodo: va en una máquina o en un CT")
            return False
        if not (isinstance(usuario, str) and of.USUARIO_SSH.fullmatch(usuario)) or not of.COMENTARIO_AUT.fullmatch(
                f"boveda:{secreto}"):
            ctx.falta(donde, f"authorized_keys sin un usuario válido: {usuario!r}")
            return False
        ctx.ct(ct).setdefault("autorizadas", {}).setdefault(usuario, set()).add(f"boveda:{secreto}")
        return False

    if "dentro" in d:
        if es_nodo:
            ctx.falta(donde, "destino dentro de un contenedor en un nodo")
            return False
        ruta = d.get("fichero")
        if not of.ruta_ok(ruta):
            ctx.falta(donde, f"ruta dentro del contenedor no permitida: {ruta!r}")
            return False
        _fijar(ctx.ct(ct)["contenedores"].setdefault(d["dentro"], {}), ruta, valor, ctx, donde)
        return False

    if ctx.maquina and formato == "postfix_sasl" and of.ruta_ok(d.get("fichero")):
        ctx.postfix_mapa = d["fichero"]       # postfix en la propia máquina: el mapa que se recarga es este

    if es_nodo:
        ruta = d.get("fichero")
        if not of.ruta_ok(ruta):
            ctx.falta(donde, f"ruta del nodo no permitida: {ruta!r}")
            return False
        _fijar(ctx.nodo_ficheros, ruta, valor, ctx, donde)
        if formato == "postfix_sasl":
            ctx.postfix_mapa = ruta
        return False

    ruta = d.get("fichero")
    if not ruta:
        servicio = d.get("servicio")
        if servicio in ctx.desp and str(ctx.desp[servicio]["ct"]) == str(ct_mapa):
            ruta = ctx.desp[servicio]["env"]
        else:
            ctx.falta(donde, "sin fichero ni servicio que diga dónde está")
            return False
    if not of.ruta_ok(ruta):
        ctx.falta(donde, f"ruta no permitida por la orden: {ruta!r}")
        return False
    _fijar(ctx.ct(ct)["ficheros"], ruta, valor, ctx, donde)
    return False


def configuracion_nodo(datos, nodo: str, *, ignorar_no_cubiertos: bool = False, maquina: bool = False) -> dict:
    """La configuración de `nodo` (o de la máquina `nodo`, 0.7.1). Si hay destinos no cubiertos, se niega salvo que se
    pida lo contrario."""
    res = construir(datos, nodo, maquina=maquina)
    if res.no_cubiertos and not ignorar_no_cubiertos:
        lista = "; ".join(f"{d}: {m}" for d, m in res.no_cubiertos)
        raise NoCubierto(f"el nodo {nodo} tiene destinos que la orden no cubre: {lista}")
    return res.configuracion


def serializar(configuracion: dict) -> str:
    """El JSON que se instala en el nodo, con claves ordenadas: dos generaciones iguales dan el mismo texto."""
    return json.dumps(configuracion, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
