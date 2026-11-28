#!/usr/bin/env python3
"""Cambia UNA clave del vault. El valor entra por stdin, jamas por argv.

Trasladado tal cual de las herramientas de antes (`ops/vault-poner.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

POR QUE EXISTE: rotar una credencial externa obliga a pegar el valor nuevo en
el vault, y las tres formas obvias tienen pegas:

  sops <fichero>          abre el vault ENTERO descifrado en un editor. Un
                          resbalon con las teclas toca cualquiera de las 49.
  sops set <f> k 'valor'  el valor va en argv: lo ve cualquiera con `ps` y se
                          queda en el historial del shell.
  descifrar y recifrar    deja el vault en claro en disco entre los dos pasos.

Aqui el valor llega por stdin, se toca una sola clave y las demas se copian tal
cual. Se comprueba releyendo: escribir no es lo mismo que haber escrito.

NO IMPRIME EL VALOR. Solo la huella, que es lo unico que se puede enseñar.

    read -rsp 'Nuevo valor: ' V && echo && printf '%s' "$V" \
      | python3 ops/vault-poner.py OPENROUTER_API && unset V

    pbpaste | python3 ops/vault-poner.py GEMINI_API      # macOS
    wl-paste | python3 ops/vault-poner.py GEMINI_API     # Wayland

EL VAULT SON DOS FICHEROS, y esta herramienta estaba cableada al primero:

    services.sops.env        una linea por secreto, formato .env
    infrastructure.sops.yaml YAML, admite valores multilinea (PEM, ficheros)

Escribir en el equivocado no da error: crea una clave suelta en un sitio donde
nadie la busca. Paso el 2026-08-26 con PROXMOX_TOKEN_N5. Desde el 2026-08-27 el
fichero se DEDUCE de donde vive ya la clave, y si no vive en ninguno, del
mapa. Si sale ambigua, se para.

Para infrastructure hace falta la clave 'infra', que no vive en ninguna
maquina:  SOPS_AGE_KEY_FILE=/dev/shm/.infra.key python3 ops/vault-poner.py ...
"""
import hashlib, os, pathlib, subprocess, sys
import yaml

from .. import datos as _datos
VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"


def _d():
    """Los datos de la bóveda (BOVEDA_DATOS). Se leen al llamar, no al importar."""
    return _datos.datos()


def _servicios():
    return _d().servicios


def _infra():
    return _d().infra


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def _texto_plano(fichero: pathlib.Path) -> str:
    r = subprocess.run(["sops", "-d", str(fichero)], capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit(f"{ROJO}No se pudo descifrar {fichero.name}:{FIN} {r.stderr[:200]}\n"
                 f"  {GRIS}Si es infrastructure, exporta SOPS_AGE_KEY_FILE con la clave 'infra'.{FIN}")
    return r.stdout


def descifrar(fichero: pathlib.Path) -> dict:
    """Las claves de los dos ficheros, con el mismo aspecto: {nombre: valor}."""
    txt = _texto_plano(fichero)
    if fichero == _infra():
        d = yaml.safe_load(txt) or {}
        if not isinstance(d, dict):
            sys.exit(f"{ROJO}{fichero.name} no es un mapa YAML.{FIN}")
        return d
    d = {}
    for l in txt.splitlines():
        if "=" in l and not l.strip().startswith("#"):
            k, _, v = l.partition("=")
            d[k.strip()] = v
    return d


def elegir_fichero(clave: str) -> tuple:
    """Donde vive esta clave. Deducirlo, nunca suponerlo.

    Devuelve (fichero, nombre_real). El nombre real importa porque en
    services las claves van en MAYUSCULAS y en infrastructure en minusculas.
    """
    candidatos = []
    for f, nombre in ((_servicios(), clave.upper()), (_infra(), clave.lower())):
        if not f.exists():
            continue
        try:
            if nombre in descifrar(f):
                candidatos.append((f, nombre))
        except SystemExit:
            # No poder abrir infrastructure por falta de clave no es motivo
            # para escribir en services por descarte: se avisa y se sigue.
            print(f"  {AMAR}No se pudo mirar dentro de {f.name}.{FIN}")
    if len(candidatos) > 1:
        sys.exit(f"{ROJO}'{clave}' existe en LOS DOS ficheros del vault.{FIN} "
                 "Arreglalo a mano antes de escribir.")
    if candidatos:
        return candidatos[0]

    # No existe todavia: lo dice el mapa. Un secreto puede repartirse en varias
    # subclaves con sufijo __algo (ci_runner_credenciales__runner,
    # pdm_tokens__nodo5); para ubicarlas se consulta la entrada BASE, que es la que
    # el mapa declara. Sin esto, la primera subclave de un secreto nuevo se
    # rechaza aunque su secreto este perfectamente declarado.
    base = clave.lower().split("__", 1)[0]
    mapa = yaml.safe_load((_d().mapa).read_text(encoding="utf-8"))
    en_serv = base in (mapa.get("services") or {})
    en_infra = base in (mapa.get("infrastructure") or {})
    if en_infra and not en_serv:
        return _infra(), clave.lower()
    if en_serv and not en_infra:
        return _servicios(), clave.upper()
    sys.exit(f"{ROJO}'{clave}' no esta en el vault ni se puede deducir del mapa.{FIN}\n"
             f"  {GRIS}Declarala primero en ops/vault-mapa.yaml, en services o en "
             f"infrastructure segun quepa en una linea.{FIN}")


def devolver(original: bytes, fichero: pathlib.Path) -> int:
    """Deja el fichero exactamente como estaba y lo comprueba.

    Se llama cuando la escritura ha salido mal de cualquiera de las tres formas
    posibles. La peor deja el vault EN CLARO en disco, y en ese estado no vale
    con imprimir un `git checkout`: el fichero descifrado sigue ahi hasta que
    alguien lea el aviso. `original` son los bytes cifrados de antes de tocar
    nada, asi que devolverlos no depende ni de git ni de la clave de sops.
    """
    fichero.write_bytes(original)
    if fichero.read_bytes() != original:
        print(f"  {ROJO}NO SE PUDO RESTAURAR.{FIN} "
              f"{AMAR}Hazlo a mano YA:  git checkout -- {fichero.relative_to(_d().raiz)}{FIN}")
        return 1
    print(f"  {VERDE}Restaurado{FIN} {fichero.name} tal y como estaba. "
          f"{GRIS}El vault no se ha quedado en claro.{FIN}")
    return 1


def serializar(fichero: pathlib.Path, claves: dict) -> str:
    if fichero == _infra():
        return yaml.safe_dump(claves, allow_unicode=True, sort_keys=True,
                              default_flow_style=False, width=10**9)
    return ("# Cifrado con SOPS. Ver .sops.yaml para los destinatarios.\n"
            + "".join(f"{k}={v}\n" for k, v in sorted(claves.items())))


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    clave = sys.argv[1].strip()

    if sys.stdin.isatty():
        sys.exit(f"{ROJO}El valor va por stdin.{FIN} Ver el encabezado de este fichero.")
    valor = sys.stdin.read()
    # Solo se quita el salto final que añade cualquier pipe. Los espacios de los
    # bordes se CONSERVAN: un secreto puede acabar en espacio legitimamente, y
    # recortarlo por nuestra cuenta lo corrompe en silencio.
    valor = valor[:-1] if valor.endswith("\n") else valor
    if not valor:
        sys.exit(f"{ROJO}Valor vacio. No se toca el vault.{FIN}")

    SOPS, clave = elegir_fichero(clave)
    print(f"  {GRIS}vault: {SOPS.name}  ·  clave: {clave}{FIN}")

    claves = descifrar(SOPS)
    antes = claves.get(clave)
    if antes is None:
        print(f"  {AMAR}'{clave}' no existe en el vault: se creara.{FIN}")
    elif antes == valor:
        print(f"  {AMAR}'{clave}' ya vale exactamente eso ({h(valor)}). No se toca nada.{FIN}")
        return 0
    if "\n" in valor and SOPS == _servicios():
        sys.exit(f"{ROJO}El valor tiene saltos de linea: no cabe en un .env.{FIN}\n"
                 f"  {GRIS}Un secreto multilinea va en infrastructure.sops.yaml.{FIN}")
    claves[clave] = valor

    # El cifrado de ANTES, en memoria. Si algo sale mal a partir de aqui, el
    # fichero de disco ya esta pisado y hay que poder devolverlo. Avisar de que
    # el vault quedo en claro no es lo mismo que dejarlo cifrado: paso el
    # 2026-09-08 llamando a esta herramienta desde otro repositorio.
    original = SOPS.read_bytes()

    # El temporal nace en 0600, no se crea y luego se chmod: entre esas dos
    # llamadas el vault en claro estaria legible para todo el mundo.
    tmp = SOPS.with_suffix(".poniendo")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(serializar(SOPS, claves))
    tmp.replace(SOPS)

    r = subprocess.run(["sops", "-e", "-i", str(SOPS)], cwd=_d().raiz,
                       capture_output=True, text=True, timeout=60)
    if r.returncode or "ENC[" not in SOPS.read_text(errors="replace"):
        print(f"  {ROJO}No se pudo cifrar.{FIN} {r.stderr[:200]}")
        return devolver(original, SOPS)

    # Releer. Que sops no diera error no prueba que el valor este dentro.
    # Y no basta con mirar la clave tocada: reserializar el fichero entero
    # puede estropear OTRA. Se comparan todas.
    final = descifrar(SOPS)
    if final.get(clave) != valor:
        print(f"  {ROJO}Escrito pero distinto:{FIN} quedo {h(str(final.get(clave) or ''))}, "
              f"se esperaba {h(valor)}")
        return devolver(original, SOPS)
    intactas = {k: v for k, v in claves.items() if k != clave}
    danadas = [k for k, v in intactas.items() if final.get(k) != v]
    if danadas or set(final) != set(claves):
        print(f"  {ROJO}El vault ha quedado dañado.{FIN} "
              f"claves afectadas: {', '.join(danadas) or 'faltan o sobran claves'}")
        return devolver(original, SOPS)
    print(f"  {GRIS}{len(intactas)} claves restantes intactas.{FIN}")

    print(f"  {VERDE}OK{FIN} {clave}  "
          f"{(h(antes) + ' → ') if antes else ''}{h(valor)}  ({len(valor)} car.)")
    print(f"  {GRIS}Ahora: python3 ops/rotar.py --secreto {clave.lower()} --verificar{FIN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
