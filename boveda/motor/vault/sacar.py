#!/usr/bin/env python3
"""Saca UNA clave del vault por stdout, para encadenarla con una tuberia.

Trasladado tal cual de las herramientas de antes (`ops/vault-sacar.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

POR QUE EXISTE: desplegar un secreto rotado exige llevarlo del vault a su
destino sin que pase por argv, por el historial ni por la pantalla. Hasta ahora
eso se hacia con un `sops -d ... | awk ...` distinto cada vez, y el 2026-08-27
uno de esos awk imprimio media docena de credenciales en una conversacion
porque el filtro solo recortaba las multilinea.

LA PROTECCION: hay que pedir el valor crudo A PROPOSITO, con --tuberia. Sin esa
bandera solo se imprime la huella.

El primer intento usaba sys.stdout.isatty() y era INUTIL, con consecuencias: un
agente ejecuta sus ordenes con la salida capturada por una tuberia SIEMPRE, asi
que la comprobacion no salta nunca. Se estreno quemando el token que acababa de
rotar. Una proteccion que depende de como te invoquen no es una proteccion;
tiene que depender de lo que pidas.

    python3 ops/vault-sacar.py proxmox_token_nodo5 --tuberia | python3 ops/escribir-destino.py ...
    python3 ops/vault-sacar.py proxmox_token_nodo5              # solo la huella

El fichero se DEDUCE de donde vive la clave, igual que en vault-poner.py: los
dos ficheros del vault no son intercambiables y elegir mal no da error.

Para infrastructure hace falta la clave 'infra'. No vive en ninguna máquina
(gestor de contraseñas + papel): se copia a un fichero en memoria solo para la operación
y se borra al acabar.
    SOPS_AGE_KEY_FILE=/dev/shm/.infra.key python3 ops/vault-sacar.py ...
    shred -u /dev/shm/.infra.key
"""
import argparse, hashlib, pathlib, subprocess, sys

import yaml

from .. import datos as _datos
from ..lineas import lineas
ROJO, GRIS, FIN = "\033[31m", "\033[90m", "\033[0m"


def _servicios():
    """El vault de servicios (BOVEDA_DATOS). Se lee al llamar."""
    return _datos.datos().servicios


def _infra():
    return _datos.datos().infra


def descifrar(fichero: pathlib.Path):
    """(claves, None) si se descifró; ({}, motivo) si NO se pudo.

    POR QUE DEVUELVE EL MOTIVO: un fichero que no se puede abrir (falta la clave
    'infra', por ejemplo) NO es un fichero vacío. Antes se devolvía {} y el
    resultado era «no está en el vault»: un mensaje falso que hace buscar el
    secreto en el sitio equivocado. Lo encontró el traslado del paso 3c.
    """
    r = subprocess.run(["sops", "-d", str(fichero)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        # stderr de sops: dice qué fichero y por qué, nunca el contenido.
        return {}, r.stderr.strip()[:200] or f"sops salió con código {r.returncode}"
    if fichero == _infra():
        d = yaml.safe_load(r.stdout) or {}
        return (d if isinstance(d, dict) else {}), None
    d = {}
    for l in lineas(r.stdout):
        if "=" in l and not l.strip().startswith("#"):
            k, _, v = l.partition("=")
            d[k.strip()] = v
    return d, None


def buscar(clave: str):
    """(valor, fichero, nombre_real) o se para explicando por que."""
    hallados = []
    sin_abrir = []
    for f, nombre in ((_servicios(), clave.upper()), (_infra(), clave.lower())):
        if not f.exists():
            continue
        d, motivo = descifrar(f)
        if motivo:
            sin_abrir.append((f, motivo))
            continue
        if nombre in d:
            hallados.append((d[nombre], f, nombre))
    if len(hallados) > 1:
        sys.exit(f"{ROJO}'{clave}' existe en LOS DOS ficheros del vault.{FIN}")
    if not hallados and sin_abrir:
        # Con un fichero sin abrir, «no está» no se puede afirmar: puede estar ahí.
        f, motivo = sin_abrir[0]
        pista = (f"Si vive en infrastructure, exporta SOPS_AGE_KEY_FILE con la clave 'infra'."
                 if f == _infra() else "Revisa la clave de sops de este fichero.")
        sys.exit(f"{ROJO}'{clave}': no se puede descifrar {f.name}, así que no se sabe si está ahí.{FIN}\n"
                 f"  {GRIS}{motivo}{FIN}\n  {GRIS}{pista}{FIN}")
    if not hallados:
        sys.exit(f"{ROJO}'{clave}' no esta en el vault.{FIN}\n"
                 f"  {GRIS}Si vive en infrastructure, exporta SOPS_AGE_KEY_FILE "
                 f"con la clave 'infra'.{FIN}")
    return hallados[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("clave")
    ap.add_argument("--tuberia", action="store_true",
                    help="emite el VALOR crudo. Solo para encadenar con otro proceso")
    ap.add_argument("--huella", action="store_true",
                    help="(por defecto) imprime solo el sha256 truncado")
    a = ap.parse_args()

    valor, fichero, nombre = buscar(a.clave)
    if not isinstance(valor, str):
        valor = str(valor)

    if not a.tuberia:
        print(f"{hashlib.sha256(valor.encode()).hexdigest()[:10]}  "
              f"({len(valor)} car., {fichero.name}:{nombre})")
        return 0

    sys.stdout.write(valor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
