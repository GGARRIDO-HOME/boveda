#!/usr/bin/env python3
"""Rotación `derivada` con herramienta, en pasos separados, para la web (paso 6a, B3).

POR QUÉ EXISTE: `rotar.py --aplicar` para una derivada entrega la contraseña en un fichero 0600 de
/dev/shm y se queda esperando un Enter de la persona (`derivada.entregar`). La web no puede
dejar un proceso hijo esperando a una persona: así que la misma secuencia se parte en tres
órdenes, sin cambiar ninguna línea de `rotar.py` ni de `derivada.py`:

    ensayo NOMBRE            solo lectura: deriva, prueba previa y qué se cambiaría. No genera nada.
    entregar NOMBRE          genera la contraseña y la deja en un fichero 0600 de /dev/shm. El servidor
                             y el vault NO cambian. Imprime la ruta.
    aplicar NOMBRE RUTA      lee la contraseña de RUTA, calcula el hash, lo escribe en el vault y en los
                             destinos, verifica el proceso vivo y la prueba, y destruye RUTA (siempre).
    cancelar RUTA            destruye RUTA sin cambiar nada.

Cada orden imprime sus líneas para la persona y, al final, UNA línea `JSON {...}` que lee la web. Los
valores nunca salen: ni la contraseña ni el hash.

La contraseña viaja por el fichero y por stdin del vault, nunca por argv. `aplicar` solo acepta una
RUTA que esté dentro de la carpeta de entrega y con el nombre que pone `entregar`: no lee nada más.
"""
import argparse
import json
import pathlib
import re
import sys

from . import derivada as der
from . import rotar as rot

RUTA_ENTREGA = re.compile(r"^boveda-[0-9a-f]{12}$")


class Fallo(Exception):
    """Algo que impide seguir. El mensaje se enseña tal cual (sin valores)."""


def _json(**datos) -> None:
    print("JSON " + json.dumps(datos, ensure_ascii=False, sort_keys=True))


def _datos(nombre: str):
    """La entrada de la derivada que se puede rotar desde aquí, o Fallo."""
    sec, ent = rot.entrada(nombre)
    if not ent:
        raise Fallo(f"{nombre} no está en el mapa.")
    if ent.get("rotacion") != "derivada":
        raise Fallo(f"{nombre} es «{ent.get('rotacion')}»: esta orden solo rota «derivada».")
    if not ent.get("herramienta"):
        raise Fallo(f"{nombre} no tiene herramienta: la bóveda no genera su valor (usa rotar.py para ver los pasos).")
    if sec == "infrastructure":
        raise Fallo(f"{nombre} vive en infrastructure: hace falta la clave 'infra', que la bóveda no tiene.")
    destinos = [d for d in (ent.get("destinos") or []) if isinstance(d, dict)]
    cts = sorted({str(d["ct"]) for d in destinos if d.get("ct")}, key=rot._orden_destino)
    return sec, ent, destinos, cts


def _sin_deriva(nombre: str, cts: list) -> list:
    """-> los CT donde no se ha podido comparar nada. Fallo si alguno no usa lo del vault."""
    mal, sin = rot.mirar_vivo(cts, nombre)
    if mal:
        raise Fallo(f"El CT{mal} NO usa lo que dice el vault. Arréglalo antes de rotar.")
    return sin


def ensayo(nombre: str) -> int:
    _, ent, destinos, cts = _datos(nombre)
    vault = rot.leer_vault()
    clave = nombre.upper()
    if clave not in vault:
        raise Fallo(f"{clave} no está en el vault.")
    print(f"  Herramienta {ent['herramienta']} · usuario {ent.get('usuario', '?')} · destinos: {len(destinos)}")
    rot.decir_vivo(_sin_deriva(nombre, cts), "punto de partida limpio")
    if rot.prueba_funcional(ent, vault[clave], "con el valor ACTUAL") is False:
        raise Fallo("La prueba no pasa ni con el valor de ahora: está mal escrita o el servicio no responde.")
    print(f"  Ensayo: se generaría una contraseña nueva (no se muestra) y se cambiaría en: "
          f"{', '.join('CT' + c for c in cts)}.")
    _json(ok=True, herramienta=ent["herramienta"], usuario=ent.get("usuario"), cts=cts, destinos=len(destinos))
    return 0


def entregar(nombre: str) -> int:
    _, ent, destinos, cts = _datos(nombre)
    if not rot.leer_vault().get(nombre.upper()):
        raise Fallo(f"{nombre.upper()} no está en el vault.")
    _sin_deriva(nombre, cts)
    claro = der.generar_claro()
    try:
        der.linea_htpasswd(ent["herramienta"], ent["usuario"], claro)   # que el hash salga bien ANTES de entregar
    except der.ErrorDerivada as e:
        raise Fallo(str(e)) from None
    carpeta = der.carpeta_entrega()
    if not carpeta.is_dir():
        raise Fallo(f"no existe {carpeta}: no hay dónde entregar la contraseña sin tocar disco.")
    ruta = der.crear_entrega(carpeta, claro)
    print(f"  Contraseña nueva en: {ruta}")
    print("  Todavía no se ha cambiado nada en el servidor: cópiala y confirma para aplicar.")
    _json(ok=True, ruta=ruta, cts=cts)
    return 0


def _ruta_valida(ruta: str) -> pathlib.Path:
    p = pathlib.Path(ruta)
    carpeta = der.carpeta_entrega().resolve()
    if p.parent.resolve() != carpeta or not RUTA_ENTREGA.match(p.name):
        raise Fallo("La ruta no es una entrega de la bóveda.")
    return p


def aplicar(nombre: str, ruta: str) -> int:
    p = _ruta_valida(ruta)
    try:
        try:
            claro = der.leer_entrega(str(p))
        except FileNotFoundError:
            raise Fallo("No hay una contraseña entregada en esa ruta (caducó o ya se usó).") from None
        except der.ErrorDerivada as e:
            raise Fallo(str(e)) from None
        _, ent, destinos, cts = _datos(nombre)
        vault = rot.leer_vault()
        clave = nombre.upper()
        if clave not in vault:
            raise Fallo(f"{clave} no está en el vault.")
        _sin_deriva(nombre, cts)
        try:
            linea = der.linea_htpasswd(ent["herramienta"], ent["usuario"], claro)
        except der.ErrorDerivada as e:
            raise Fallo(str(e)) from None
        rc = rot._aplicar_derivada(nombre, ent, vault, vault[clave], linea, claro, destinos, cts)
        _json(ok=rc == 0, rc=rc, cts=cts)
        return rc
    finally:
        if der.destruir(str(p)):
            print("  Fichero de entrega destruido.")
        else:
            print("  AVISO: la entrega no es un fichero nuestro y no se ha tocado.")


def cancelar(ruta: str) -> int:
    p = _ruta_valida(ruta)
    limpia = der.destruir(str(p))
    print("  Entrega cancelada: no se ha cambiado nada." if limpia else
          "  AVISO: la entrega no es un fichero nuestro y no se ha tocado.")
    _json(ok=limpia)
    return 0 if limpia else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="derivada_web")
    orden = ap.add_subparsers(dest="orden", required=True)
    for nombre in ("ensayo", "entregar"):
        orden.add_parser(nombre).add_argument("nombre")
    a = orden.add_parser("aplicar")
    a.add_argument("nombre")
    a.add_argument("ruta")
    orden.add_parser("cancelar").add_argument("ruta")
    args = ap.parse_args(argv)
    try:
        if args.orden == "ensayo":
            return ensayo(args.nombre)
        if args.orden == "entregar":
            return entregar(args.nombre)
        if args.orden == "aplicar":
            return aplicar(args.nombre, args.ruta)
        return cancelar(args.ruta)
    except Fallo as e:
        print(f"  {e}")
        _json(ok=False, motivo=str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
