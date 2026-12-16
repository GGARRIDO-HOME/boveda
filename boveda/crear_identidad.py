"""`boveda-crear-identidad`: cifra una identidad age con una frase (scrypt).

    age-keygen | boveda-crear-identidad /var/lib/boveda/humano.age

Uso normal: una identidad nueva, generada aquí, para «humano». No es la clave `operador`.
La identidad entra por stdin; la frase se pide dos veces con getpass (nunca por
argv ni por el entorno). El resultado es un fichero age normal con receptor
scrypt: se abre también a mano con `age -d humano.age > /dev/null` (sin imprimirla).
"""
import getpass
import os
import pathlib
import sys

from . import seguridad as S


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    destino = pathlib.Path(argv[0])
    if destino.exists():
        print(f"{destino} ya existe: no se pisa.", file=sys.stderr)
        return 1
    if sys.stdin.isatty():
        print("La identidad va por stdin (p. ej. `age-keygen | boveda-crear-identidad …`).", file=sys.stderr)
        return 2
    identidad = bytearray(sys.stdin.buffer.read())
    try:
        try:
            S.extraer_claves(identidad)
        except ValueError as e:
            print(f"No es una identidad age: {e}.", file=sys.stderr)
            return 1
        frase = getpass.getpass("Frase nueva: ")
        if len(frase) < 16:
            print("La frase tiene que tener al menos 16 caracteres.", file=sys.stderr)
            return 1
        if getpass.getpass("Repítela: ") != frase:
            print("No coinciden.", file=sys.stderr)
            return 1
        cifrada = S.cifrar_identidad(bytes(identidad), frase)
    finally:
        S.borrar(identidad)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(cifrada)
    print(f"Escrita {destino} (0600). Guarda una copia fuera de esta máquina (un gestor de contraseñas, un USB). Se abre con: age -d {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
