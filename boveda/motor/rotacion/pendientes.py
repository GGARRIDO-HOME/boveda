#!/usr/bin/env python3
"""Qué falta rotar. Se DERIVA del mapa; no hay lista que mantener.

Trasladado tal cual de las herramientas de antes (`ops/pendientes-rotacion.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

POR QUE EXISTE: el marcador se escribia a mano en cuatro documentos y divergio
tres veces en una semana, dando por pendientes credenciales rotadas horas antes.

El marcador de "ya rotada" es el campo `rotado: <fecha>` de cada entrada del
mapa. Hasta el 2026-09-08 era un set HECHAS escrito a mano en este fichero:
una quinta lista paralela que ninguna prueba vigilaba, justo lo que este
script existe para evitar. Las fechas se recuperaron del historial de git.
"""
import sys, yaml

from .. import datos as _datos
VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"



def main() -> int:
    m = yaml.safe_load(_datos.datos().mapa.read_text())
    libres, bloqueadas, norot, hechas = [], [], [], []
    for sec in ("services", "infrastructure"):
        for k, e in sorted((m.get(sec) or {}).items()):
            if not isinstance(e, dict):
                continue
            r = e.get("rotacion")
            if r == "no_rotar":
                norot.append(k); continue
            if e.get("rotado"):
                hechas.append(k); continue
            if r is None:
                continue
            destino = bloqueadas if (e.get("requiere_clave_infra") or sec == "infrastructure") else libres
            destino.append((r, k, (e.get("panel") or "")[:54]))

    print(f"\n{'═'*72}\n  Qué falta rotar\n{'═'*72}")
    print(f"  {VERDE}hechas {len(hechas)}{FIN} · "
          f"{AMAR}sin bloqueo {len(libres)}{FIN} · "
          f"{GRIS}esperando clave infra {len(bloqueadas)} · no_rotar {len(norot)}{FIN}\n")

    print(f"  {AMAR}SIN BLOQUEO — se pueden hacer ya{FIN}")
    for r, k, panel in libres:
        print(f"    {r:9} {k:34} {GRIS}{panel}{FIN}")

    print(f"\n  {GRIS}ESPERANDO LA CLAVE 'infra' (no vive en ninguna máquina){FIN}")
    for r, k, _ in bloqueadas:
        print(f"    {GRIS}{r:9} {k}{FIN}")

    print(f"\n  {GRIS}no_rotar a propósito: {', '.join(norot)}{FIN}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
