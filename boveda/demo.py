"""Repo de juguete y orden `boveda-demo`.

Monta en un directorio temporal un checkout que se parece a uno de la v1 lo
justo para que las herramientas REALES del motor funcionen sin red y sin tocar
nada de verdad:

  - sin `--motor` (lo normal desde la 0.4), nada de fuera: el repo lo arman las herramientas del paquete;
  - con `--motor` (o BOVEDA_MOTOR_REAL, las pruebas de contrato), copia de lo VERSIONADO de `ops/` y de las
    plantillas `services/*/.env.template` de ese checkout; nada sin versionar, que puede ser un `.env` real;
  - un par age de juguete, `.sops.yaml` y los dos ficheros del vault cifrados;
  - un mapa de juguete (5 secretos de varios modos, 2 despliegues, uno con
    `mundo: desarrollo`) y sus plantillas;
  - `vault/huellas.json` generado con la herramienta real y una pimienta;
  - `git init` con un primer commit;
  - `ssh`, `pct`, `docker` y `systemctl` FALSOS: `ssh nodo orden` ejecuta la
    orden en local, `pct exec <ct> -- …` ejecuta `…` en local, y los «CT» son
    carpetas bajo `<demo>/cts/<ct>/`.

Todos los valores son de juguete y se generan al montar. La frase de la
identidad de juguete se imprime: es de demostración.
"""
import argparse
import json
import os
import pathlib
import secrets
import shutil
import string
import subprocess
import sys
import tempfile

FRASE_PRUEBAS = "frase de juguete para las pruebas"

# Un valor que se lleva por delante cualquier escapado ingenuo (comillas, =, $,
# espacios). Lo usan las pruebas de punta a punta.
VALOR_RARO = 'tk "uno" \'dos\' a=b $HOME x`y`'


def _linea_htpasswd_de_juguete() -> str:
    """`admin:<apr1>` de una contraseña de juguete, con openssl (la misma herramienta que usa la bóveda)."""
    clave = _alnum(20)
    r = subprocess.run(["openssl", "passwd", "-apr1", "-salt", "demo0001", "-stdin"], input=clave,
                       capture_output=True, text=True, timeout=30)
    return "admin:" + r.stdout.strip()


def _alnum(n: int) -> str:
    a = string.ascii_letters + string.digits
    return "".join(secrets.choice(a) for _ in range(n))


def _correr(args, cwd=None, env=None, entrada=None):
    r = subprocess.run(args, cwd=cwd, env=env, input=entrada, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        # Nunca se imprime la salida de sops entera: podría llevar un valor de juguete.
        raise RuntimeError(f"falló {pathlib.Path(args[0]).name} {args[1] if len(args) > 1 else ''}: "
                           f"{r.stderr.strip()[:300]}")
    return r.stdout


SSH_FALSO = r'''#!/bin/bash
# ssh FALSO del repo de juguete: ejecuta en local la orden recibida.
while [ $# -gt 0 ]; do
  case "$1" in
    -o|-i|-p|-l|-F) shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
nodo="$1"; shift
orden="$*"
# El cerrojo del deployer vive en /run/lock del nodo: aquí, en la demo.
orden="${orden//\/run\/lock\//__DEMO__/nodo-lock/}"
export DEMO_NODO="$nodo"
exec bash -c "$orden"
'''

PCT_FALSO = r'''#!/bin/bash
# pct FALSO: `pct exec <ct> -- orden…` ejecuta la orden en local.
D=__DEMO__
case "$1" in
  list)
    [ "${DEMO_NODO:-nodo1}" = "nodo1" ] || { echo "VMID Status Lock Name"; exit 0; }
    echo "VMID Status Lock Name"
    for c in "$D"/cts/*/; do c=$(basename "$c"); echo "$c running  juguete-$c"; done
    exit 0 ;;
  exec)
    ct="$2"; shift 2
    [ "$1" = "--" ] && shift
    [ -d "$D/cts/$ct" ] || { echo "CT $ct no existe" >&2; exit 2; }
    export DEMO_CT="$ct" PATH="$D/bin-ct:$PATH"
    # Un script por stdin que busca por todo el disco del CT (buscar-copias)
    # mira solo la carpeta de este CT de juguete.
    if [ "${!#}" = "-s" ]; then
      script=$(cat)
      script="${script//find \/opt \/root \/etc \/var\/www/find $D/cts/$ct}"
      printf '%s\n' "$script" | "$@"
      exit $?
    fi
    exec "$@" ;;
  *) echo "pct falso: orden no soportada: $1" >&2; exit 2 ;;
esac
'''

DOCKER_FALSO = r'''#!/bin/bash
# docker FALSO: cada CT de juguete tiene un «contenedor» juguete-<ct> cuyo
# entorno es la copia del .env tomada en el último `compose up` (.proceso: sin «env» en el nombre, porque la búsqueda de
# copias no declaradas la tomaría, con razón, por una copia más).
D=__DEMO__
CT="${DEMO_CT:-0}"
vivos() { ls "$D"/cts/"$CT"/opt/*/.proceso 2>/dev/null; }
case "$1" in
  ps)
    shift
    [ -n "$(vivos)" ] || exit 0
    case "$*" in
      *-q*) exit 0 ;;
      *Status*) printf 'juguete-%s\tUp 5 minutes (healthy)\n' "$CT" ;;
      *) echo "juguete-$CT" ;;
    esac ;;
  inspect)
    case "$*" in
      *"json .Config.Env"*) cat $(vivos) | python3 -c 'import json, re, sys
print(json.dumps([e for e in re.split(r"\n(?=[A-Za-z_][A-Za-z0-9_]*=)", sys.stdin.read().rstrip("\n")) if e]))' ;;
      *Config.Env*) for f in $(vivos); do cat "$f"; done ;;
      *StartedAt*) date -u +%Y-%m-%dT%H:%M:%S.000000000Z ;;
      *) echo "" ;;
    esac ;;
  compose)
    shift
    case "$*" in
      *"ps"*) exit 0 ;;
      *"up"*) [ -f .env ] && cp .env .proceso && chmod 600 .proceso; echo "recreado (falso)"; exit 0 ;;
      *) exit 0 ;;
    esac ;;
  exec) exit 1 ;;
  *) exit 0 ;;
esac
'''

SYSTEMCTL_FALSO = r'''#!/bin/bash
# systemctl FALSO dentro de los CT de juguete.
case "$1" in
  is-active) echo active ;;
  restart|start|stop) exit 0 ;;
  *) exit 0 ;;
esac
'''


def _mapa(d: pathlib.Path) -> str:
    cts = d / "cts"
    return f"""# Mapa DE JUGUETE de la demo de la bóveda. Nada de esto es real.
# Los comentarios se conservan al editar desde la web (prueba de contrato).
services:
  # Token de un proveedor ficticio: se rota en su panel.
  demo_api_token:
    rotacion: externa
    panel: https://ejemplo.invalid/tokens
    revocar: ejemplo.invalid/tokens — borrar el viejo a mano
    prueba_funcional: none
    nota: Token de juguete con comillas, igual, dólar y espacios.
    destinos:
    - ct: 201
      servicio: tienda
      var: API_TOKEN
  tienda_db:
    rotacion: interna
    prueba_funcional: none
    destinos:
    - ct: 201
      servicio: tienda
      var: DB_PASSWORD
  tienda_jwt:
    rotacion: interna
    prueba_funcional: none
    nota: Sin destinos todavía; se puede retirar sin pasos previos.
    destinos: []
  notas_clave:
    rotacion: interna
    prueba_funcional: none
    destinos:
    - ct: 202
      servicio: notas
      var: NOTAS_KEY
  demo_admin:
    rotacion: derivada
    herramienta: apr1
    usuario: admin
    prueba_funcional: none
    nota: Usuario de juguete de htpasswd. Su línea usuario:hash va en un fichero de un CT de juguete.
    destinos:
    - ct: 201
      formato: fichero
      fichero: __DEMO_HTPASSWD__
infrastructure:
  # Multilínea: solo cabe en infrastructure.
  demo_cert_key:
    rotacion: no_rotar
    destinos: []
en_base_de_datos:
  copia_notas_bd:
    base: notas_db
    secreto: notas_clave
    pasos: cambiar la clave de la base de notas por el valor nuevo (copia de juguete)
despliegues:
  tienda:
    ct: 201
    env: {cts}/201/opt/tienda/.env
  notas:
    ct: 202
    env: {cts}/202/opt/notas/.env
    mundo: desarrollo
"""


PLANTILLAS = {
    "tienda": "# Plantilla de juguete de la tienda\nAPI_TOKEN=${SECRET:demo_api_token}\n"
              "DB_PASSWORD=${SECRET:tienda_db}\nLOG_LEVEL=info\n",
    "notas": "# Plantilla de juguete de notas (mundo desarrollo)\nNOTAS_KEY=${SECRET:notas_clave}\n"
             "NOTAS_PUERTO=8080\n",
}


# Lo que la demo copia del motor: el código de ops/ y las plantillas. NUNCA lo que
# no esté versionado: en un checkout de trabajo (la máquina del orquestador de agentes) puede haber
# un services/<svc>/.env o un ops/*.key reales, y la demo los llevaría a su carpeta.
_NO_COPIAR = shutil.ignore_patterns("__pycache__", "tests", ".env", ".env.*", "*.key", "*.pem", "*.age",
                                    "*.sops.*", "keys.txt", "claves.txt", "secrets")


def _copiar_motor(motor: pathlib.Path, repo: pathlib.Path) -> None:
    r = subprocess.run(["git", "-C", str(motor), "ls-files", "-z", "--", "ops", "services/*/.env.template"],
                       capture_output=True)
    if r.returncode == 0 and r.stdout:
        for rel in r.stdout.decode().split("\0"):
            if not rel or rel.startswith("ops/tests/") or "/__pycache__/" in rel:
                continue
            origen, dest = motor / rel, repo / rel
            if origen.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origen, dest)
        return
    # Sin git (una copia suelta del motor): copia con lista de exclusión y solo plantillas de services/.
    shutil.copytree(motor / "ops", repo / "ops", ignore=_NO_COPIAR)
    for tpl in (motor / "services").glob("*/.env.template"):
        dest = repo / tpl.relative_to(motor)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tpl, dest)


def _raiz_paquete() -> str:
    """La carpeta que contiene el paquete `boveda` (con -I, el hijo no mira el directorio actual)."""
    return str(pathlib.Path(__file__).resolve().parent.parent)


def montar(destino: pathlib.Path, motor: pathlib.Path | None = None, frase: str = FRASE_PRUEBAS) -> dict:
    """Monta el repo de juguete en `destino` (vacío o inexistente). Devuelve
    un diccionario con rutas y, SOLO para las pruebas, los valores de juguete.
    Sin `motor`, no hace falta nada de fuera del paquete."""
    destino = pathlib.Path(destino).resolve()
    if motor is not None:
        motor = pathlib.Path(motor).resolve()
        if not (motor / "ops" / "vault-poner.py").exists():
            raise SystemExit(f"{motor} no parece el motor (falta ops/vault-poner.py)")
    destino.mkdir(parents=True, exist_ok=True)
    repo, claves, estado = destino / "repo", destino / "claves", destino / "estado"
    for p in (claves, estado):
        p.mkdir(mode=0o700, exist_ok=True)
    if motor is not None:
        _copiar_motor(motor, repo)
    (repo / "ops").mkdir(parents=True, exist_ok=True)
    (repo / "vault" / "sops").mkdir(parents=True, exist_ok=True)

    # Binarios falsos
    for nombre, texto, carpeta in (("ssh", SSH_FALSO, "bin"), ("pct", PCT_FALSO, "bin"),
                                   ("docker", DOCKER_FALSO, "bin-ct"), ("systemctl", SYSTEMCTL_FALSO, "bin-ct")):
        (destino / carpeta).mkdir(exist_ok=True)
        f = destino / carpeta / nombre
        f.write_text(texto.replace("__DEMO__", str(destino)))
        f.chmod(0o755)
    (destino / "nodo-lock").mkdir(exist_ok=True)

    # Identidad age de juguete
    clave_txt = claves / "age.txt"
    _correr(["age-keygen", "-o", str(clave_txt)])
    clave_txt.chmod(0o600)
    publica = next(l.split(":", 1)[1].strip() for l in clave_txt.read_text().splitlines()
                   if l.startswith("# public key:"))
    (repo / ".sops.yaml").write_text(f"creation_rules:\n  - path_regex: vault/sops/.*\n    age: {publica}\n")
    from .seguridad import cifrar_identidad
    ident = destino / "identidad.age"
    ident.write_bytes(cifrar_identidad(clave_txt.read_bytes(), frase))
    ident.chmod(0o600)
    pimienta = claves / "pimienta"
    pimienta.write_text(secrets.token_hex(32) + "\n")
    pimienta.chmod(0o600)

    valores = {
        "DEMO_API_TOKEN": VALOR_RARO + " " + _alnum(12),
        "TIENDA_DB": _alnum(32),
        "TIENDA_JWT": _alnum(40),
        "NOTAS_CLAVE": _alnum(24),
        "DEMO_ADMIN": _linea_htpasswd_de_juguete(),
    }
    cert = "-----BEGIN PRIVATE KEY-----\n" + _alnum(64) + "\n" + _alnum(64) + "\n-----END PRIVATE KEY-----\n"
    servicios = repo / "vault" / "sops" / "services.sops.env"
    servicios.write_text("# Cifrado con SOPS. Ver .sops.yaml para los destinatarios.\n"
                         + "".join(f"{k}={v}\n" for k, v in sorted(valores.items())))
    import yaml
    infra = repo / "vault" / "sops" / "infrastructure.sops.yaml"
    infra.write_text(yaml.safe_dump({"demo_cert_key": cert}, default_flow_style=False))
    entorno = {"PATH": f"{destino / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
               "HOME": os.environ.get("HOME", str(destino)), "LANG": "C.UTF-8",
               "SOPS_AGE_KEY_FILE": str(clave_txt), "BOVEDA_PIMIENTA": str(pimienta),
               "BOVEDA_CERROJO": str(estado / "cerrojo"), "BOVEDA_DIARIO": str(estado)}
    for f in (servicios, infra):
        _correr(["sops", "-e", "-i", str(f)], cwd=repo, env=entorno)

    (repo / "ops" / "vault-mapa.yaml").write_text(_mapa(destino).replace(
        "__DEMO_HTPASSWD__", str(destino / "cts" / "201" / "opt" / "tienda" / "admin.htpasswd")))
    # La topología del juguete: todo vive en «nodo1». El motor del paquete no
    # supone un nodo (boveda.motor.datos); el de las herramientas de antes lo tenía escrito.
    (repo / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n")
    for svc, texto in PLANTILLAS.items():
        (repo / "services" / svc).mkdir(parents=True, exist_ok=True)
        (repo / "services" / svc / ".env.template").write_text(texto)
    if motor is not None:
        _correr([sys.executable, "ops/vault-huellas.py", "--regenerar"], cwd=repo, env=entorno)
    else:
        _correr([sys.executable, "-I", "-m", "boveda.motor.vault.huellas_cli", "--regenerar"], cwd=repo,
                env={**entorno, "BOVEDA_DATOS": str(repo), "PYTHONPATH": _raiz_paquete()})

    # Los «CT»: .env ya desplegado y el contenedor arrancado con él.
    (destino / "cts" / "201" / "opt" / "tienda").mkdir(parents=True, exist_ok=True)
    (destino / "cts" / "201" / "opt" / "tienda" / "admin.htpasswd").write_text(valores["DEMO_ADMIN"] + "\n")
    renders = {
        "201": ("tienda", f"API_TOKEN={valores['DEMO_API_TOKEN']}\nDB_PASSWORD={valores['TIENDA_DB']}\n"
                          "LOG_LEVEL=info\nVIEJA_SOLO_CT=algo-que-solo-esta-en-el-ct-1234\n"),
        "202": ("notas", f"NOTAS_KEY={valores['NOTAS_CLAVE']}\nNOTAS_PUERTO=8080\n"),
    }
    for ct, (svc, texto) in renders.items():
        base = destino / "cts" / ct / "opt" / svc
        base.mkdir(parents=True, exist_ok=True)
        (base / "docker-compose.yml").write_text(f"services:\n  {svc}:\n    image: juguete\n")
        for nombre in (".env", ".proceso"):
            (base / nombre).write_text(texto)
            (base / nombre).chmod(0o600)

    # Un config.php de juguete (el destino de formato del recorrido de la demo): la clave `db_pass`
    # existe y su valor es uno que la bóveda aún no conoce. Alta → asignar → ensayo → entregar.
    php = destino / "cts" / "202" / "var" / "www" / "notas" / "config.php"
    php.parent.mkdir(parents=True, exist_ok=True)
    php.write_text("<?php\n// config.php de juguete de notas: lo escribe la bóveda al entregar.\n"
                   "$cfg = [\n    'db_pass' => 'antigua-sin-entregar',\n    'nombre' => 'notas',\n];\n")
    php.chmod(0o640)

    (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n")
    git = ["git", "-c", "user.name=demo", "-c", "user.email=demo@ejemplo.invalid", "-c", "commit.gpgsign=false"]
    _correr(["git", "init", "-q", "-b", "main"], cwd=repo)
    _correr(["git", "config", "user.name", "boveda-demo"], cwd=repo)
    _correr(["git", "config", "user.email", "demo@ejemplo.invalid"], cwd=repo)
    _correr(["git", "config", "commit.gpgsign", "false"], cwd=repo)
    _correr(["git", "add", "-A"], cwd=repo)
    _correr(git + ["commit", "-q", "-m", "repo de juguete de la bóveda"], cwd=repo)
    head = _correr(["git", "rev-parse", "HEAD"], cwd=repo).strip()
    (estado / "motor-anclado").write_text(f"datos={head}\n")

    return {
        "raiz": destino, "repo": repo, "estado": estado, "identidad": ident, "frase": frase,
        "clave_age": clave_txt, "pimienta": pimienta, "bin": destino / "bin", "head": head,
        "valores": valores, "cert": cert,
        "entorno_web": {
            "BOVEDA_MODO": "taller", "BOVEDA_DATOS": str(repo), "BOVEDA_ESTADO": str(estado),
            "BOVEDA_IDENTIDAD": str(ident), "BOVEDA_PIMIENTA": str(pimienta),
            "BOVEDA_CERROJO": str(estado / "cerrojo"), "BOVEDA_DIARIO": str(estado),
            "PATH": entorno["PATH"],
        },
    }


def _frase_aleatoria() -> str:
    palabras = ["tejado", "sardina", "molino", "acero", "lince", "brasa", "nube", "carbón", "orilla",
                "pimiento", "faro", "cántaro", "hielo", "marmota", "grulla", "trigo"]
    return "-".join(secrets.choice(palabras) for _ in range(5))


def _asistente(a) -> int:
    """La demo del asistente: ni identidad ni datos, y el taller. El repo se crea en la web."""
    d = pathlib.Path(a.dir) if a.dir else pathlib.Path(tempfile.mkdtemp(prefix="boveda-arranque-"))
    if d.exists() and any(d.iterdir()):
        print(f"{d} no está vacía: el asistente necesita una carpeta vacía.", file=sys.stderr)
        return 2
    d.mkdir(parents=True, exist_ok=True)
    estado = d / "estado"
    estado.mkdir()
    os.environ.update({
        "BOVEDA_MODO": "taller", "BOVEDA_DATOS": str(d / "repo"), "BOVEDA_ESTADO": str(estado),
        "BOVEDA_IDENTIDAD": str(d / "identidad.age"), "BOVEDA_CERROJO": str(estado / "cerrojo"),
        "BOVEDA_DIARIO": str(estado), "BOVEDA_ESCUCHA": "127.0.0.1", "BOVEDA_PUERTO": str(a.puerto),
        "BOVEDA_COOKIE_SEGURA": "0", "BOVEDA_SIN_TAILSCALE": "1",
    })
    os.environ.pop("BOVEDA_LOGINS", None)
    os.environ.pop("BOVEDA_PIMIENTA", None)
    os.environ.pop("HOMELAB_PIMIENTA", None)
    print(json.dumps({"demo": str(d), "url": f"http://127.0.0.1:{a.puerto}/arranque"}, ensure_ascii=False), flush=True)
    from .servidor import main as servir
    return servir([])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Arranca la bóveda sobre un repo de juguete.")
    ap.add_argument("--motor", default=os.environ.get("BOVEDA_MOTOR_REAL"),
                    help="opcional: checkout de las herramientas de antes del que copiar ops/ (pruebas de contrato)")
    ap.add_argument("--dir", help="carpeta de la demo (por defecto, una temporal nueva)")
    ap.add_argument("--puerto", type=int, default=8471)
    ap.add_argument("--solo-montar", action="store_true", help="monta el repo y sale")
    ap.add_argument("--asistente", action="store_true",
                    help="sin bóveda (ni identidad ni datos): arranca el asistente de arranque para crearla")
    a = ap.parse_args(argv)
    if a.asistente:
        return _asistente(a)
    d = pathlib.Path(a.dir) if a.dir else pathlib.Path(tempfile.mkdtemp(prefix="boveda-demo-"))
    if d.exists() and any(d.iterdir()):
        if (d / "repo" / "ops").exists() and (d / "identidad.age").exists() and (d / "frase-demo").exists():
            info = {"raiz": d, "frase": (d / "frase-demo").read_text().strip()}
            print(f"Reutilizo la demo de {d}")
        else:
            print(f"{d} no está vacía y no es una demo.", file=sys.stderr)
            return 2
    else:
        frase = _frase_aleatoria()
        info = montar(d, pathlib.Path(a.motor) if a.motor else None, frase)
        (d / "frase-demo").write_text(frase + "\n")
        (d / "frase-demo").chmod(0o600)
    d = pathlib.Path(info["raiz"])
    estado = d / "estado"
    env = {
        "BOVEDA_MODO": "taller", "BOVEDA_DATOS": str(d / "repo"), "BOVEDA_ESTADO": str(estado),
        "BOVEDA_IDENTIDAD": str(d / "identidad.age"), "BOVEDA_PIMIENTA": str(d / "claves" / "pimienta"),
        "BOVEDA_CERROJO": str(estado / "cerrojo"), "BOVEDA_DIARIO": str(estado),
        "BOVEDA_ESCUCHA": "127.0.0.1", "BOVEDA_PUERTO": str(a.puerto), "BOVEDA_COOKIE_SEGURA": "0",
        "BOVEDA_AGENTES_PROHIBIDOS": "900,901",
        "PATH": f"{d / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }
    os.environ.update(env)
    os.environ.pop("BOVEDA_LOGINS", None)
    os.environ["BOVEDA_SIN_TAILSCALE"] = "1"      # datos de juguete y solo loopback
    print(json.dumps({"demo": str(d), "url": f"http://127.0.0.1:{a.puerto}/"}, ensure_ascii=False), flush=True)
    print(f"Frase de la identidad DE JUGUETE (solo demostración): {info['frase']}", flush=True)
    if a.solo_montar:
        return 0
    from .servidor import main as servir
    return servir([])


if __name__ == "__main__":
    sys.exit(main())
