#!/usr/bin/env python3
"""Genera y comprueba `vault/huellas.json`: lo que el hook y la vigilancia usan
cuando no tienen la clave del vault.

Trasladado tal cual de las herramientas de antes (`ops/vault-huellas.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

POR QUE EXISTE (2026-11-04, F0 de la bóveda): la clave `operador` no puede salir
de la VM 111 (D10, opción 3) mientras `colados.py` y la verificación necesiten
descifrar. Con este fichero buscan por huella HMAC, sin valores. El detalle, en
`ops/lib/huellas.py` (sección «Sin la clave»).

    python3 ops/vault-huellas.py --crear-pimienta   # una vez por máquina nueva; luego guárdala fuera
    python3 ops/vault-huellas.py --regenerar        # tras cambiar el vault (necesita la clave)
    python3 ops/vault-huellas.py --comprobar        # ¿está al día? (sin clave)
    python3 ops/vault-huellas.py --comprobar-indice # pre-commit: ¿van juntos vault y huellas?

Nunca imprime un valor ni la pimienta: solo recuentos y nombres.
"""
import argparse, json, os, pathlib, secrets, subprocess, sys

from .. import datos as _datos
from .. import huellas


def _d():
    """Los datos de la bóveda (BOVEDA_DATOS). Se leen al llamar, no al importar."""
    return _datos.datos()


def _pimienta():
    """Dónde vive la pimienta: BOVEDA_PIMIENTA (o HOMELAB_PIMIENTA), o ~/.config/boveda/pimienta-huellas."""
    return huellas.ruta_pimienta()


def crear_pimienta() -> int:
    if _pimienta().exists():
        print(f"Ya existe {_pimienta()}: no se toca (cambiarla obliga a regenerar las huellas).")
        return 1
    _pimienta().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(_pimienta(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_hex(32) + "\n")
    print(f"Creada {_pimienta()} (0600). Guarda una copia fuera de esta máquina (un gestor de contraseñas) como «pimienta de huellas de la instalación».")
    return 0


def regenerar() -> int:
    pimienta = huellas.cargar_pimienta()
    if not pimienta:
        print(f"Falta la pimienta ({_pimienta()}): --crear-pimienta o tráela de tu copia.")
        return 1
    previo = None
    if _d().huellas.exists():
        previo = json.loads(_d().huellas.read_text())
    try:
        datos = huellas.generar(pimienta, previo)
    except RuntimeError as e:
        print(f"No se regenera: {e}.")
        return 1
    _d().huellas.write_text(json.dumps(datos, indent=1, ensure_ascii=False) + "\n")
    s = datos["secretos"]
    por = {sec: sum(1 for e in s.values() if e["seccion"] == sec) for sec in ("services", "infrastructure")}
    print(f"{_d().huellas.relative_to(_d().raiz)}: {len(s)} secretos "
          f"({por['services']} de services, {por['infrastructure']} de infrastructure), "
          f"{len(datos['agujas'])} agujas.")
    if not datos["cubre"]["infrastructure"]:
        print("  OJO: infrastructure sin cubrir (falta la clave 'infra' y no había huellas previas válidas).")
    return 0


# 0.8.8: infrastructure sin cubrir es lo normal en una bóveda sin la clave «infra» (no puede abrirla, ni regenerar sus
# huellas): se dice como aviso («!»), no como fallo. Antes, Diagnóstico quedaba en rojo para siempre por esto.
SOLO_AVISO = ("no cubre infrastructure",)


def comprobar() -> int:
    ind = huellas.cargar_huellas()
    avisos = [p for p in ind.problemas if p.endswith(SOLO_AVISO)]
    graves = [p for p in ind.problemas if p not in avisos]
    if graves:
        for p in graves:
            print(f"  ✗ {p}")
    else:
        print(f"  ✓ al día: {len(ind.secretos)} secretos, {len(ind.agujas)} agujas")
    for p in avisos:
        print(f"  ! {p}: sus secretos no se reconocen por huella (hace falta la clave «infra» para regenerarlas)")
    return 1 if graves else 0


def comprobar_indice() -> int:
    """Para el pre-commit: si el commit cambia el vault, huellas.json tiene que ir
    regenerado en el MISMO commit. Si no, el hook de las máquinas sin clave
    buscaría con huellas viejas y no vería los secretos nuevos."""
    try:
        datos = json.loads(subprocess.run(["git", "cat-file", "-p", ":vault/huellas.json"], cwd=_d().raiz,
                                          capture_output=True, text=True, timeout=20).stdout)
    except ValueError:
        print("vault/huellas.json no va en el commit: python3 ops/vault-huellas.py --regenerar && git add vault/huellas.json")
        return 1
    mal = 0
    for seccion, f in (("services", _d().servicios), ("infrastructure", _d().infra)):
        if datos.get("origen", {}).get(seccion) != huellas.origen_en_indice(str(f.relative_to(_d().raiz))):
            print(f"vault/huellas.json es de otra versión de {seccion}: "
                  "python3 ops/vault-huellas.py --regenerar && git add vault/huellas.json")
            mal = 1
    return mal


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--crear-pimienta", action="store_true")
    g.add_argument("--regenerar", action="store_true")
    g.add_argument("--comprobar", action="store_true")
    g.add_argument("--comprobar-indice", action="store_true")
    a = ap.parse_args()
    if a.comprobar_indice:
        return comprobar_indice()
    if a.crear_pimienta:
        return crear_pimienta()
    if a.regenerar:
        return regenerar()
    return comprobar()


if __name__ == "__main__":
    sys.exit(main())
