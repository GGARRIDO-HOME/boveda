"""Ensayo de un destino: dónde escribiría la bóveda, sin escribir nada (paso 5, tarea B1).

POR QUÉ EXISTE (plan de la bóveda completa, paso 5): los destinos los propondrán agentes (paso
6), y antes de guardar un destino la web tiene que enseñar, con el fichero REAL del guest, la
línea que tocaría o lo que falta. Esto no escribe nada.

Uso (lo llama el driver `boveda.motor.paquete`, con el destino en JSON por stdin):

    python -I -B -m boveda.motor.localizar < destino.json

Salida: UNA línea JSON por stdout y nada más. Código 0 si la bóveda sabe dónde escribir, 1 si
no puede (y dice por qué), 2 si el destino no es válido (no se ha tocado el guest).

REGLAS:
  · El valor NO sale del guest: el guion remoto solo devuelve metadatos (estado, línea, número
    de caracteres, modo, filas). El valor actual se tapa en el texto: `CLAVE=•••• (24 caracteres)`.
  · La respuesta del guest es entrada no confiable: solo se aceptan claves de una lista cerrada,
    con tipos y rangos, y los estados son códigos. El texto que ve la persona lo escribe ESTE
    módulo, nunca el guest.
  · Las entradas (destino) son no confiables: se validan con los juegos de caracteres de
    `escritores._comun.entrada_valida` antes de que nada se interpole en un guion. Lo que el
    esquema no admite se rechaza, sin valores de reserva.
  · Solo lectura: ningún guion escribe, reinicia ni recarga. `postfix_sasl` y `postgres_fila`
    solo consultan.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass

from . import datos as _datos
from . import registro as _registro
from .escritores import entrada_valida
from .escritores.formatos import diagnostico

CAMPOS = frozenset({"ct", "servicio", "formato", "fichero", "var", "clave", "seccion", "dentro", "modo", "dueno"})
TOPE_ENTRADA = 4096
TOPE_LINEAS = 64
CT_OK = re.compile(r"^(?:[0-9]{1,9}|[a-z][a-z0-9-]{0,62})\Z")
SERVICIO_OK = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
MODO_OK = re.compile(r"^0[0-7]{3}\Z")
FORMULA_POSTGRES = re.compile(r"^[a-z_][a-z0-9_.]*\.[a-z_][a-z0-9_]*:[a-z_][a-z0-9_]*=[0-9]{1,18}\Z")
ESTADOS_GUEST = frozenset({"ok", "no_existe", "dentro", "anadir", "ambiguo", "sin_clave", "sin_seccion",
                           "formato", "error_guest", "fuera"})
LIMITES = {"LINEA": 10**9, "LONGITUD": 10**9, "FILAS": 10**9}


class Rechazado(ValueError):
    """El destino no es válido: se dice qué campo y no se toca nada."""


@dataclass(frozen=True)
class Destino:
    ct: str
    formato: str | None
    ruta: str                 # fichero, ruta del .env (resuelta por servicio) o nombre de la base
    nombre: str | None        # la clave (yaml, php, env_ml, yaml_lista) o la variable del .env
    seccion: str | None
    dentro: str | None
    modo: str | None
    servicio: str | None
    dueno: str | None = None


# ── validación ───────────────────────────────────────────────────────────────

def validar(crudo) -> Destino:
    if not isinstance(crudo, dict):
        raise Rechazado("el destino tiene que ser un objeto")
    desconocidos = set(crudo) - CAMPOS
    if desconocidos:
        raise Rechazado(f"campos que no existen: {', '.join(sorted(map(str, desconocidos)))}")
    for k, v in crudo.items():
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (str, int)):
            raise Rechazado(f"{k}: tiene que ser texto o número")
        if isinstance(v, str) and len(v) > 256:
            raise Rechazado(f"{k}: demasiado largo")

    ct = str(crudo.get("ct") if crudo.get("ct") is not None else "")
    if not CT_OK.match(ct):
        raise Rechazado("ct: un número de guest o el nombre de un nodo")

    formato = crudo.get("formato") or None
    if formato is not None and formato not in _registro.FORMATOS:
        raise Rechazado(f"formato desconocido: {formato!r}")

    nombre = crudo.get("clave") or None
    var = crudo.get("var") or None
    if nombre and var and nombre != var:
        raise Rechazado("clave y var no coinciden: dime solo una")
    nombre = nombre or var

    seccion = crudo.get("seccion") or None
    dentro = crudo.get("dentro") or None
    modo = crudo.get("modo")
    servicio = crudo.get("servicio") or None
    fichero = crudo.get("fichero") or None
    if modo is not None and (not isinstance(modo, str) or not MODO_OK.match(modo)):
        raise Rechazado("modo: octal entre comillas, como '0600'")
    if seccion and formato != "yaml":
        raise Rechazado("seccion solo vale con el formato yaml")
    dueno = crudo.get("dueno") or None
    if dueno is not None and (not isinstance(dueno, str) or not _registro.DUENO_OK.match(dueno)):
        raise Rechazado("dueno: un usuario de sistema (minúsculas, cifras, _ y -)")
    if dueno and formato not in _registro.FICHERO_ENTERO:
        raise Rechazado("dueno solo vale en un fichero entero (formato fichero, pem o clave_ssh)")

    if formato is None:
        # Una línea de .env: la ruta sale del despliegue del servicio, no del destino.
        if fichero is not None:
            raise Rechazado("un destino .env no lleva fichero: la ruta sale del despliegue del servicio")
        if dentro is not None:
            raise Rechazado("un .env no se escribe dentro de un contenedor")
        if not nombre:
            raise Rechazado("un destino .env necesita var")
        if not servicio or not SERVICIO_OK.match(servicio):
            raise Rechazado("un destino .env necesita servicio (para saber en qué fichero está)")
        try:
            despliegue = _registro.despliegues().get(servicio)
        except (_registro.ErrorRegistro, _datos.ErrorDatos, OSError) as e:
            raise Rechazado(f"no se pudo leer el registro: {e}") from None
        if not despliegue:
            raise Rechazado(f"el servicio {servicio} no está en despliegues")
        if str(despliegue["ct"]) != ct:
            raise Rechazado(f"el servicio {servicio} vive en el CT {despliegue['ct']}, no en el {ct}")
        ruta = despliegue["env"]
    else:
        if not fichero:
            raise Rechazado(f"el formato {formato} necesita fichero (o nombre de la base en postgres_fila)")
        ruta = str(fichero)
        if formato in ("env_ml", "yaml", "yaml_lista", "php", "postgres_fila", "wireguard_par") and not nombre:
            raise Rechazado(f"el formato {formato} necesita clave")
        if formato in ("fichero", "pem", "postfix_sasl", "clave_ssh", "wireguard", "authorized_keys") and nombre:
            raise Rechazado(f"el formato {formato} no lleva clave")
        if formato == "authorized_keys" and dentro:
            raise Rechazado("authorized_keys no va dentro de un contenedor")
        if formato == "postgres_fila" and not FORMULA_POSTGRES.match(nombre):
            raise Rechazado("postgres_fila: la clave tiene que ser tabla.columna:id=N")

    malo = entrada_valida(ruta, nombre, dentro, seccion,
                          formato if formato in ("postgres_fila", "authorized_keys") else None)
    if malo:
        raise Rechazado(f"{malo}: caracteres no permitidos")
    return Destino(ct=ct, formato=formato, ruta=ruta, nombre=nombre, seccion=seccion, dentro=dentro,
                   modo=modo, servicio=servicio, dueno=dueno)


# ── guiones de solo lectura ──────────────────────────────────────────────────

# ── interpretación: qué se diría al persona ──────────────────────────────────

NO_PUEDE = {
    "no_existe": "no existe {ruta}",
    "dentro": "un .env no se escribe dentro de un contenedor",
    "sin_clave": "no hay la clave {nombre} en {ruta}",
    "sin_seccion": "no hay la sección {seccion} en {ruta}",
    "formato": "{ruta} no tiene el formato que espera {formato}",
    "fuera": "{ruta} está fuera de las carpetas que esa máquina deja a la bóveda",
    "error_guest": "el guest no respondió como se esperaba (¿llega el CT? ¿está el servicio?)",
}


def _mascara(n: int, unidad: str) -> str:
    return f"•••• ({n} {unidad})"


def interpretar(d: Destino, lectura: dict) -> dict:
    estado = lectura["ESTADO"]
    base = {"ok": False, "accion": None, "formato": d.formato or "env_linea", "clave": d.nombre,
            "linea": None, "longitud": None, "unidad": None, "filas": None, "modo_actual": None,
            "texto": "", "motivo": ""}

    def no(motivo: str) -> dict:
        base["motivo"] = motivo
        base["texto"] = f"no puede: {motivo}"
        return base

    if estado in NO_PUEDE:
        return no(NO_PUEDE[estado].format(ruta=d.ruta, nombre=d.nombre, seccion=d.seccion, formato=d.formato))
    if estado == "ambiguo":
        return no(f"{d.nombre} aparece {lectura.get('FILAS', '?')} veces en {d.ruta} (se esperaba 1)")

    nombre = d.nombre or ""
    if d.formato == "authorized_keys":
        n = lectura.get("FILAS", 0)
        base.update(ok=True, accion="autorizar", filas=n)
        base["texto"] = (f"authorized_keys de {d.ruta}: la bóveda tiene {n} línea(s) suya(s); se pone la de este "
                         "secreto y no se toca nada más.")
        return base
    if d.formato in ("fichero", "pem", "clave_ssh"):
        base["formato"] = d.formato
        if lectura.get("EXISTE") == 0:
            base.update(ok=True, accion="crear", texto=f"{d.ruta} no existe: se crea entero.")
            return base
        n = lectura.get("LONGITUD", 0)
        base.update(ok=True, accion="reemplazar", longitud=n, unidad="bytes", modo_actual=lectura.get("MODO"))
        extra = f", modo {lectura['MODO']}" if "MODO" in lectura else ""
        base["texto"] = f"{d.ruta} se reemplaza entero ({n} bytes ahora{extra})."
        return base

    if d.formato == "postgres_fila":
        filas = lectura.get("FILAS", 0)
        if filas == 0:
            return no(f"ninguna fila de {d.ruta} cumple {d.nombre.partition(':')[2]}")
        n = lectura.get("LONGITUD")
        base.update(ok=True, accion="fila", filas=filas, unidad="caracteres", longitud=n)
        aviso = "" if filas == 1 else f" ATENCIÓN: {filas} filas, no una."
        base["texto"] = f"fila de {d.nombre} en la base {d.ruta}: {filas} fila(s)" + \
            (f", valor de {n} caracteres" if n is not None else "") + f".{aviso}"
        return base

    if d.formato is None and estado == "anadir":
        base.update(ok=True, accion="anadir", texto=f"{nombre} no está en {d.ruta}: se añade al desplegar.")
        return base

    if estado != "ok" or "LINEA" not in lectura or "LONGITUD" not in lectura:
        return no("respuesta incompleta del guest")
    n = lectura["LONGITUD"]
    base.update(ok=True, accion="parchear", linea=lectura["LINEA"], longitud=n, unidad="caracteres")
    etiqueta = nombre if nombre else "valor"
    base["texto"] = f"línea {lectura['LINEA']} de {d.ruta}: {etiqueta}={_mascara(n, 'caracteres')}. Se parchea."
    return base


def _leer(d: Destino, conector, lugar, _op) -> bytes:
    """0.16.2: un destino que aún no está en el registro tampoco está en la configuración firmada del nodo, que rechaza leerlo:
    no se podía simular ninguno nuevo. Entonces se lee como al importar: solo dentro de las carpetas de los límites."""
    try:
        return conector.leer(lugar, d.ruta, d.dentro or None)
    except _op.OrdenRechazada:
        if d.dentro or not hasattr(conector, "leer_adoptar"):
            raise
        return conector.leer_adoptar(lugar, d.ruta)


def _lectura(d: Destino, conector) -> dict:
    """Lo que el destino dice, por operaciones de solo lectura. El fichero se lee entero (lo mismo que lee el
    escritor antes de parchear), se parsea AQUÍ con los mismos parsers de siempre, y solo salen metadatos:
    línea, longitud, estado. El valor no se imprime ni sale de este proceso.
    La consulta de Postgres devuelve solo filas y longitud: el valor no sale del destino."""
    from ..conectores import operaciones as _op
    if d.dentro and d.formato is None:
        return {"ESTADO": "dentro"}
    if d.formato == "postfix_sasl" or not str(d.ct).isdigit():
        lugar = conector.lugar_maquina(str(d.ct))
    else:
        lugar = conector.lugar(d.ct)
    if d.formato == "authorized_keys":
        # 0.7.3: no se lee el fichero (la receptora no deja leer un `.ssh`): solo cuántas líneas de la bóveda tiene.
        try:
            return {"ESTADO": "ok", "FILAS": len(conector.autorizadas(lugar, d.ruta))}
        except _op.ErrorConexion:
            raise
        except _op.NoExiste:
            return {"ESTADO": "no_existe"}
        except _op.ErrorOrden:
            return {"ESTADO": "error_guest"}
    if d.formato == "postgres_fila":
        tabla, _, cond = d.nombre.partition(":")
        rel, _, col = tabla.rpartition(".")
        try:
            filas, longitud = conector.postgres_estado(lugar, d.ruta, rel, col, cond)
        except _op.ErrorConexion:
            raise
        except _op.ErrorOrden:
            return {"ESTADO": "error_guest"}
        salida = {"ESTADO": "ok", "FILAS": filas}
        if filas >= 1:
            salida["LONGITUD"] = longitud
        return salida
    try:
        contenido = _leer(d, conector, lugar, _op)
    except _op.NoExiste:
        # Un fichero entero se crea si no existe; los demás formatos necesitan que exista.
        return {"ESTADO": "ok" if d.formato in ("fichero", "pem", "clave_ssh") else "no_existe", "EXISTE": 0}
    except _op.ErrorConexion:
        raise
    except _op.OrdenRechazada:
        return {"ESTADO": "error_guest" if d.dentro or lugar.objetivo == "nodo" else "fuera"}
    except _op.ErrorOrden:
        return {"ESTADO": "error_guest"}
    salida = {"EXISTE": 1, "ESTADO": "ok"}
    if d.formato in ("fichero", "pem", "clave_ssh"):
        salida["LONGITUD"] = len(contenido)
        return salida
    # Un .env con variable suelta (sin formato) sigue la regla de env_linea: una línea CLAVE=, única.
    formato = d.formato or "env_linea"
    try:
        texto = contenido.decode("utf-8")
    except UnicodeDecodeError:
        return {**salida, "ESTADO": "formato"}
    return {**salida, **diagnostico(formato, texto, d.nombre, d.seccion)}


def ensayar(crudo, conector=None) -> dict:
    """Valida el destino, lee el destino (solo lectura, por operaciones) y devuelve lo que haría la bóveda.
    Lanza Rechazado si el destino no es válido, antes de tocar nada."""
    from ..conectores import operaciones as _op
    d = validar(crudo)
    try:
        if conector is None:
            from ..conectores.elegir import conector as _elegir
            conector = _elegir()
        lectura = _lectura(d, conector)
    except _op.ErrorConexion as e:
        base = interpretar(d, {"ESTADO": "error_guest"})
        base["motivo"] = f"no se pudo llegar al destino ({e})"
        base["texto"] = f"no puede: {base['motivo']}"
        return base
    return interpretar(d, lectura)


def main(argv: list[str] | None = None) -> int:
    bruto = sys.stdin.read(TOPE_ENTRADA + 1)
    if len(bruto) > TOPE_ENTRADA:
        print(json.dumps({"ok": False, "motivo": "destino demasiado grande", "texto": ""}))
        return 2
    try:
        crudo = json.loads(bruto or "null")
    except ValueError:
        print(json.dumps({"ok": False, "motivo": "el destino no es JSON", "texto": ""}))
        return 2
    try:
        res = ensayar(crudo)
    except Rechazado as e:
        print(json.dumps({"ok": False, "motivo": str(e), "texto": f"destino no válido: {e}"}, ensure_ascii=False))
        return 2
    except (_datos.ErrorDatos, _registro.ErrorRegistro, OSError) as e:
        print(json.dumps({"ok": False, "motivo": f"no se pudo leer los datos: {e}", "texto": ""},
                         ensure_ascii=False))
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
