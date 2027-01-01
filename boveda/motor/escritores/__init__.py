"""Escribe UN secreto en UN destino, en el formato que ese destino necesita (paso 10.9 del plan).

Trasladado de las herramientas de antes (`ops/escribir-destino.py`, paso 2b). Lo que cambió al trasladarlo:

  · NO manda guiones. Cada escritura es una secuencia de operaciones del motor (`conectores.operaciones`):
    leer el fichero, parchear EN MEMORIA solo lo que toca (`formatos.aplicar`), escribir con la huella de
    lo leído (`escribir` con `previo`) y releer para comprobar el valor (`formatos.valor_en`). Si alguien
    cambió el fichero entre medias, la escritura se niega. El mismo flujo sirve para la orden forzada, el
    ssh a los nodos de hoy y el taller: cambia el transporte, no la lógica.
  · El transporte se recibe (`conector`): por defecto, ssh al nodo como hoy (`boveda.conectores.proxmox`).
  · `escribir_resultado` devuelve un `Escrito` (y sigue imprimiendo lo mismo), para que quien llame no
    tenga que leer colores.

POR QUÉ EXISTE: el desplegador sabe escribir ficheros .env enteros, y eso cubría 51 de los 76 destinos del
registro. Los otros 25 viven en formatos que no son .env, y hasta agosto de 2026 no se propagaban: al rotarlos
quedaban nuevos en el vault y VIEJOS en producción, en silencio.

REGLAS QUE NO SE NEGOCIAN, y cada una viene de un fallo real:

  · El valor va por STDIN (contenido de `escribir`), jamás por argv: en argv lo ve cualquiera con `ps`.
  · Copia previa antes de tocar, con la misma retención que el desplegador (dos copias).
  · Parchear, NO reescribir.
  · Verificar releyendo: escribir no es lo mismo que haber escrito.

    python -m boveda.motor.escritores --ct 124 --formato fichero \\
        --ruta /opt/mon-stack/secrets/copias_token           # valor por stdin
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
from dataclasses import dataclass

from ...conectores import operaciones as _op
from ...motor import datos as _datos
from . import formatos
from .formatos import Rechazado

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"
FORMATOS = formatos.FORMATOS
NECESITAN_CLAVE = formatos.NECESITAN_CLAVE

# Lo que se interpola en el destino. Hasta el 2026-10-09 no se validaba: una ruta con una comilla simple
# rompía el comando (y podía inyectar otro). En cuanto un agente pueda proponer destinos serían entrada no
# confiable. Los juegos de caracteres cubren todo lo que el registro usa.
_VALIDOS = {
    "ruta":    re.compile(r"/[A-Za-z0-9_./@+-]+"),
    "clave":   re.compile(r"[A-Za-z0-9_.:=@+-]+"),       # filas SQL: tabla.col:id=2
    "dentro":  re.compile(r"[A-Za-z0-9_.-]+"),
    "seccion": re.compile(r"[A-Za-z0-9_.-]+"),
}
_BASE_DE_DATOS = re.compile(r"[A-Za-z0-9_]+")
_USUARIO = re.compile(r"[a-z_][a-z0-9_.-]{0,31}")        # authorized_keys: la «ruta» es el usuario


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def huella_esperada(formato: str, valor: str) -> str:
    """La huella (10 hex) del valor tal como debe quedar leído."""
    return h(formatos.esperado(formato, valor))


def entrada_valida(ruta, clave=None, dentro=None, seccion=None, formato=None) -> str | None:
    """-> None si todo vale; si no, qué campo falla.

    En `postgres_fila` la «ruta» es el NOMBRE DE LA BASE (dashboard_v2), no un
    fichero: la primera versión de esta validación exigía una ruta absoluta y
    habría rechazado los 5 destinos de ese formato que tiene el registro.
    """
    for campo, valor in (("ruta", ruta), ("clave", clave), ("dentro", dentro), ("seccion", seccion)):
        if valor in (None, "") and campo != "ruta":
            continue
        patron = _VALIDOS[campo]
        if campo == "ruta" and formato == "postgres_fila":
            patron = _BASE_DE_DATOS
        elif campo == "ruta" and formato in formatos.AUTORIZADAS:
            patron = _USUARIO
        if not isinstance(valor, str) or not patron.fullmatch(valor):
            return campo
    if formato in formatos.AUTORIZADAS:
        return None
    if "/../" in ruta + "/" or ruta.endswith("/.."):
        return "ruta"
    return None


@dataclass
class Escrito:
    ok: bool
    huella: str | None = None
    motivo: str = ""


def _fallo(ruta: str, motivo: str) -> Escrito:
    print(f"  {ROJO}FALLO{FIN} {ruta}: {motivo[:200]}")
    return Escrito(False, motivo=motivo[:200])


def escribir_resultado(ct, formato, ruta, valor, clave=None, dentro=None, seccion=None,
                       conector=None, modo=None, dueno=None, sello=None, secreto=None) -> Escrito:
    """`modo` y `dueno` solo se fijan en un fichero entero (fichero, pem, postfix_sasl). El resto deja el modo
    como estaba (`-`): así lo hacían los guiones, y así lo pide la orden forzada.

    0.7.3: en authorized_keys, `ruta` es el usuario y `secreto` el nombre del secreto (da el comentario de la línea)."""
    try:
        formatos.comprobar(formato, clave, dentro, seccion)
        malo = entrada_valida(ruta, clave, dentro, seccion,
                              formato if formato in ("postgres_fila", *formatos.AUTORIZADAS) else None)
        if malo:
            raise Rechazado(f"Rechazado: '{malo}' tiene caracteres no permitidos. No se ejecuta nada.")
    except Rechazado as e:
        print(f"  {ROJO}{e}{FIN}")
        return Escrito(False, motivo=str(e))
    if conector is None:
        from ...conectores.elegir import conector as _elegir
        conector = _elegir()
    sello = sello or time.strftime("%Y%m%d-%H%M%S")
    try:
        if formato == "postgres_fila":
            return _postgres(conector, ct, ruta, valor, clave)
        if formato in formatos.AUTORIZADAS:
            return _autorizar(conector, ct, ruta, secreto, valor, formato == "authorized_keys_anadir")
        if modo is None:
            modo = "0600" if formato in formatos.FIJA_MODO else "-"
        return _fichero(conector, ct, formato, ruta, valor, clave, dentro, seccion, modo, dueno, sello)
    except Rechazado as e:
        return _fallo(ruta, str(e))
    except _op.ErrorOrden as e:
        return _fallo(ruta, str(e))
    except _datos.ErrorDatos as e:
        return _fallo(ruta, f"destino no válido: {e}")


def _lugar(conector, ct, formato):
    """Un destino que no es un número (un nodo o un host: postfix_sasl, un token de bot en nodo1 o en copias) va a
    la máquina; un CT numérico va a su guest."""
    if formato == "postfix_sasl" or not str(ct).isdigit():
        return conector.lugar_maquina(str(ct))
    return conector.lugar(ct)


def _fichero(conector, ct, formato, ruta, valor, clave, dentro, seccion, modo, dueno, sello) -> Escrito:
    lugar = _lugar(conector, ct, formato)
    if _op.of.de_kubernetes(ruta) and formato not in ("env_linea", "env_ml"):
        raise Rechazado("en un Secret de Kubernetes solo se escriben claves (formato env_ml, o como en un .env)")
    try:
        actual = conector.leer(lugar, ruta, dentro)
    except _op.NoExiste:
        if formato not in formatos.FICHERO_ENTERO:
            return _fallo(ruta, "no existe el fichero")
        actual = None
    if actual is None:
        texto, previo = None, "nuevo"
    else:
        try:
            texto = actual.decode("utf-8")
        except UnicodeDecodeError:
            raise Rechazado("el fichero no es texto UTF-8: no se parchea") from None
        previo = hashlib.sha256(actual).hexdigest()
    nuevo = formatos.aplicar(formato, texto, clave, seccion, valor)
    conector.escribir(lugar, ruta, nuevo.encode("utf-8"), modo, previo, sello, dueno=dueno, dentro=dentro)
    if formato == "postfix_sasl":
        conector.postfix_recargar(conector.lugar_nodo(str(ct)), ruta)   # el mapa se recarga en la máquina
    releido = conector.leer(lugar, ruta, dentro).decode("utf-8", errors="replace")
    esperado = formatos.esperado(formato, valor)
    if _op.of.de_kubernetes(ruta):
        # 0.15.0: un Secret no guarda comillas ni el orden: se compara lo que dicen, no cómo está escrito.
        bien = _op.of.datos_de_env(releido) == _op.of.datos_de_env(nuevo)
        print(f"  {VERDE}OK{FIN} {ruta}  {h(esperado)}" if bien else f"  {AMAR}ESCRITO PERO DISTINTO{FIN} {ruta}")
        return Escrito(bien, h(esperado), "" if bien else "distinto")
    if formatos.valor_en(formato, releido, clave, seccion) != esperado:
        print(f"  {AMAR}ESCRITO PERO DISTINTO{FIN} {ruta}")
        return Escrito(False, h(esperado), "distinto")
    print(f"  {VERDE}OK{FIN} {ruta}  {h(esperado)}")
    return Escrito(True, h(esperado))


def linea_autorizada(secreto, valor: str) -> tuple:
    """(comentario, «tipo blob») de la clave del secreto: lo que se pone en authorized_keys. Rechazado si no se puede."""
    from .. import claves
    try:
        return claves.comentario(secreto or ""), claves.publica("ssh", valor.rstrip("\n"))
    except claves.ClaveNoValida as e:
        raise Rechazado(f"authorized_keys: {e}") from None


def _autorizar(conector, ct, usuario, secreto, valor, anadir) -> Escrito:
    """0.7.3: la línea de la clave pública en authorized_keys de `usuario`, por la operación `autorizar` (la receptora
    no deja escribir en un `.ssh` de otra forma). Sin `anadir`, tiene que quedar como la única de ese secreto."""
    comentario, linea = linea_autorizada(secreto, valor)
    lineas = conector.autorizar(_lugar(conector, ct, "authorized_keys"), usuario, comentario, linea, anadir=anadir)
    tiene = [" ".join(l.split()[:2]) for l in lineas]
    if (linea not in tiene) if anadir else (tiene != [linea]):
        print(f"  {AMAR}ESCRITO PERO DISTINTO{FIN} authorized_keys de {usuario}")
        return Escrito(False, h(linea), "distinto")
    print(f"  {VERDE}OK{FIN} authorized_keys de {usuario}  {h(linea)}")
    return Escrito(True, h(linea))


def _postgres(conector, ct, base, valor, clave) -> Escrito:
    """Una columna de una fila: `esquema.tabla.columna:condicion`. El valor no pasa por la sentencia."""
    if not clave or ":" not in clave:
        raise Rechazado("postgres_fila necesita clave esquema.tabla.columna:condicion")
    tabla, condicion = clave.split(":", 1)
    if "." not in tabla:
        raise Rechazado("postgres_fila: la clave no tiene la forma esquema.tabla.columna")
    relacion, columna = tabla.rsplit(".", 1)
    v = valor.rstrip("\n")
    if not v:
        raise Rechazado("valor vacío")
    conector.postgres_fila(conector.lugar(ct), base, relacion, columna, condicion, v.encode("utf-8"))
    print(f"  {VERDE}OK{FIN} {base} {clave}  {h(v)}")
    return Escrito(True, h(v))


def permisos(d: dict) -> dict:
    """0.16.2: el modo y el dueño que declara el destino `d`, para pasárselos a `escribir`. Son los que lleva la configuración
    firmada (`operaciones`): sin ellos, el receptor rechaza la escritura y una rotación se queda a medias, con el vault cambiado."""
    f = d.get("formato")
    return {k: d[k] for k, en in (("modo", formatos.FIJA_MODO), ("dueno", formatos.FICHERO_ENTERO)) if f in en and d.get(k)}


def escribir(ct, formato, ruta, valor, clave=None, dentro=None, seccion=None, conector=None, secreto=None,
             modo=None, dueno=None) -> bool:
    """La firma de siempre (`ops/boveda.py` la llama así): True si quedó escrito
    y releído con la huella esperada."""
    return escribir_resultado(ct, formato, ruta, valor, clave, dentro, seccion, conector, modo, dueno, secreto=secreto).ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m boveda.motor.escritores")
    ap.add_argument("--ct", required=True)
    ap.add_argument("--formato", required=True, choices=sorted(FORMATOS))
    ap.add_argument("--ruta", required=True)
    ap.add_argument("--clave")
    ap.add_argument("--dentro", help="nombre del contenedor Docker, si la ruta vive dentro")
    ap.add_argument("--seccion", help="para yaml: parchear solo dentro de esta clave de primer nivel")
    ap.add_argument("--secreto", help="authorized_keys: el secreto (da el comentario boveda:<secreto>)")
    ap.add_argument("--modo", help="en un fichero entero, su modo (0600 si no se dice)")
    ap.add_argument("--dueno", help="en un fichero entero, su dueño")
    a = ap.parse_args(argv)
    if a.formato in NECESITAN_CLAVE and not a.clave:
        return print(f"  {ROJO}--clave es obligatoria para {a.formato}{FIN}") or 2
    valor = sys.stdin.read()
    if not valor:
        return print(f"  {ROJO}No llego ningun valor por stdin.{FIN}") or 2
    return 0 if escribir(a.ct, a.formato, a.ruta, valor, a.clave, a.dentro, a.seccion, secreto=a.secreto,
                         modo=a.modo, dueno=a.dueno) else 1
