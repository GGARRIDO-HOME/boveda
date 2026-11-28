"""`boveda acceso …`: usuarios de la web desde la consola (BOVEDA_ACCESO=clave).

    boveda acceso enlace NOMBRE [--minutos 15]   enlace de un solo uso para poner la contraseña (crea el usuario)
    boveda acceso usuario NOMBRE                 pone la contraseña aquí mismo (la pide dos veces, sin eco)
    boveda acceso lista                          usuarios, passkeys y sesiones abiertas
    boveda acceso cerrar-sesiones [NOMBRE]       cierra las sesiones (de todos, o de uno)
    boveda acceso borrar NOMBRE                  borra el usuario, sus passkeys y sus sesiones

Es el camino de primer acceso y de recuperación: quien tiene consola en la máquina, como el usuario de la bóveda
(el dueño de BOVEDA_ESTADO), puede volver a entrar. Lee la misma configuración que la web (BOVEDA_ESTADO, BOVEDA_URL…).
"""
import argparse
import getpass
import sys

from . import acceso as AC
from .config import Config, ErrorConfig, exigir_dueno_del_estado


def _base(cfg: Config) -> str:
    return cfg.url or f"http://127.0.0.1:{cfg.puerto}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="boveda acceso", description="Usuarios de la web de la bóveda.")
    sub = ap.add_subparsers(dest="orden", required=True)
    p = sub.add_parser("enlace", help="enlace de un solo uso para poner la contraseña")
    p.add_argument("nombre")
    p.add_argument("--minutos", type=int, default=AC.MIN_ENLACE)
    p = sub.add_parser("usuario", help="pone la contraseña desde la consola")
    p.add_argument("nombre")
    sub.add_parser("lista", help="usuarios, passkeys y sesiones")
    p = sub.add_parser("cerrar-sesiones", help="cierra sesiones")
    p.add_argument("nombre", nargs="?")
    p = sub.add_parser("borrar", help="borra un usuario")
    p.add_argument("nombre")
    a = ap.parse_args(argv)
    try:
        cfg = Config.desde_entorno()
        if cfg.modo != "produccion":
            # personal y taller: la consola puede ir antes que la web. En producción el estado lo crea la
            # instalación con su dueño; crearlo aquí (quizá como root) lo dejaría de otro usuario.
            cfg.estado.mkdir(parents=True, exist_ok=True, mode=0o700)
        exigir_dueno_del_estado(cfg.estado)
        if cfg.acceso != "clave":
            print(f"aviso: BOVEDA_ACCESO es «{cfg.acceso}»; estos usuarios solo cuentan con BOVEDA_ACCESO=clave.",
                  file=sys.stderr)
        return _orden(a, cfg, AC.Almacen(cfg.estado, dias_sesion=cfg.acceso_dias))
    except (ErrorConfig, AC.ErrorAcceso) as e:
        print(f"boveda acceso: {e}", file=sys.stderr)
        return 1


def _orden(a, cfg: Config, alm: AC.Almacen) -> int:
    if a.orden == "enlace":
        if not 1 <= a.minutos <= 24 * 60:
            raise AC.ErrorAcceso("--minutos va de 1 a 1440.")
        testigo = alm.crear_enlace(a.nombre, a.minutos)
        print(f"Enlace para «{AC.validar_usuario(a.nombre)}» (un solo uso, {a.minutos} min):")
        print(f"  {_base(cfg)}/acceso/enlace?t={testigo}")
        if not cfg.url:
            print("  (sin BOVEDA_URL: cambia el principio por la dirección con la que abres la web)")
        return 0
    if a.orden == "usuario":
        nombre = AC.validar_usuario(a.nombre)
        c1 = getpass.getpass(f"Contraseña para «{nombre}» (al menos {AC.MIN_CONTRASENA}): ")
        if c1 != getpass.getpass("Repítela: "):
            raise AC.ErrorAcceso("Las dos contraseñas no coinciden.")
        if nombre in alm.usuarios():
            alm.poner_contrasena(nombre, c1)
            print(f"Contraseña de «{nombre}» cambiada; sus sesiones se han cerrado.")
        else:
            alm.crear_usuario(nombre, c1)
            print(f"Usuario «{nombre}» creado.")
        return 0
    if a.orden == "lista":
        nombres = alm.usuarios()
        if not nombres:
            print("Sin usuarios. Crea el primero con `boveda acceso enlace NOMBRE`.")
        for n in nombres:
            f = alm.ficha(n)
            estado = "con contraseña" if f["tiene_contrasena"] else "PENDIENTE (sin contraseña)"
            print(f"{n}: {estado}; {len(f['passkeys'])} passkey(s); {f['sesiones']} sesión(es)")
            for pk in f["passkeys"]:
                print(f"    passkey «{pk['nombre']}» creada {pk['creada']}, último uso {pk['usada'] or 'nunca'}")
        return 0
    if a.orden == "cerrar-sesiones":
        nombre = AC.validar_usuario(a.nombre) if a.nombre else None
        print(f"Sesiones cerradas: {alm.cerrar_sesiones(nombre)}.")
        return 0
    if a.orden == "borrar":
        alm.borrar_usuario(AC.validar_usuario(a.nombre))
        print(f"Usuario «{a.nombre}» borrado.")
        return 0
    return 2
