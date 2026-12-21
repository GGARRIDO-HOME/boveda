"""`boveda`: la CLI de la bóveda.

    boveda acceso …      usuarios de la web: enlace, usuario, lista, cerrar-sesiones, borrar (boveda/acceso_cli.py)
    boveda nodos …       configuración firmada de los nodos (boveda/nodos_config.py)
    boveda servicio …    la bóveda personal como servicio de tu usuario: instalar, quitar, estado (boveda/servicio.py)

    boveda importar --desde ~/repo-de-datos --destinatarios age1… DESTINO

La identidad vieja NUNCA va por argumentos: SOPS_AGE_KEY o SOPS_AGE_KEY_FILE. Un argumento que
contenga una clave secreta se rechaza sin repetirlo.
"""
import argparse
import os
import sys

from .config import Config
from .importar import ErrorImportar, importar
from .nuevo import ErrorNuevo


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if any("AGE-SECRET-KEY" in a for a in argv):
        print("Una identidad secreta no va por argumentos: usa SOPS_AGE_KEY o SOPS_AGE_KEY_FILE.", file=sys.stderr)
        return 2
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 2
    if argv[0] == "acceso":
        from .servicio import cargar_env_personal
        cargar_env_personal()                    # la bóveda personal de `boveda servicio`, si no se dice otra
        from .acceso_cli import main as acceso_main
        return acceso_main(argv[1:])
    if argv[0] == "servicio":
        from .servicio import main as servicio_main
        return servicio_main(argv[1:])
    if argv[0] == "nodos":
        from .nodos_config import main as nodos_main
        return nodos_main(argv[1:])
    if argv[0] != "importar":
        print(f"No conozco «{argv[0]}». Las órdenes son `importar`, `nodos`, `acceso` y `servicio`.", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="boveda importar", description="Crea un repo de datos propio desde el de la v1.")
    ap.add_argument("--desde", required=True, help="checkout del repo de datos de la v1 (o de un repo con su disposición)")
    ap.add_argument("--destinatarios", action="append", required=True,
                    help="clave pública age1… (repetible, o varias separadas por comas)")
    ap.add_argument("destino", help="carpeta nueva (o vacía) del repo de datos")
    a = ap.parse_args(argv[1:])
    destinatarios = [d for bloque in a.destinatarios for d in bloque.split(",") if d.strip()]
    try:
        cfg = Config.desde_entorno()
        r = importar(a.desde, a.destino, destinatarios, diario=cfg.diario, por="importar",
                     pimienta=_pimienta(cfg))
    except (ErrorImportar, ErrorNuevo) as e:
        print(f"boveda importar: {e}", file=sys.stderr)
        return 1
    print(f"Repo de datos en {r['destino']}: un commit {r['head'][:12]}.")
    print(f"  secretos: {r['secretos']}; plantillas: {r['plantillas']}; cifradas: {', '.join(r['secciones_cifradas']) or 'ninguna'}")
    print(f"  la identidad vieja no abre nada: {r['mensaje_vieja'] or 'sops la rechazó'}")
    for aviso in r["avisos"]:
        print(f"  aviso: {aviso}")
    print("Siguiente: revisa el repo y acéptalo en la web, en Resumen › Revisar y aceptar (la bóveda no lo ancla sola).")
    return 0


def _pimienta(cfg):
    ruta = cfg.pimienta
    if not ruta or not os.path.exists(ruta):
        return None
    with open(ruta, "rb") as f:
        return f.read().strip() or None


def entrada() -> None:
    """Punto de entrada del PROCESO. `boveda importar` cede la identidad antes de nada (ver
    importar.ceder_identidad): el proceso que lee el origen no tiene la identidad en su entorno inicial."""
    argv = sys.argv[1:]
    if argv[:1] == ["importar"]:
        from .importar import ceder_identidad
        ceder_identidad(argv)
    sys.exit(main())


if __name__ == "__main__":
    entrada()
