#!/usr/bin/env python3
"""Ensayo en seco: rendera cada .env desde las plantillas y lo compara
con el .env vivo en producción.

La comparación es en DOS niveles, y el orden importa:

  1. IDÉNTICO   — los dos ficheros son iguales byte a byte. Es la única
                  comprobación que autoriza tocar producción sin pensar
  2. EQUIVALENTE — mismas claves y mismos valores, pero los bytes difieren:
                  orden de las líneas, comentarios, líneas en blanco, comillas
  3. DIFF       — algún valor no coincide

La versión anterior solo hacía el nivel 2 y anunciaba "byte a byte idénticos".
No lo eran: parse_env descarta comentarios y líneas en blanco, quita comillas,
ignora el orden, y un diccionario se queda con la ÚLTIMA clave duplicada. Peor:
para un valor multilínea se quedaba con la primera línea, así que dos PEM
distintos con la misma cabecera comparaban iguales sin mirar el cuerpo.

Para cada servicio:
1. Rendera el .env desde la plantilla + SOPS
2. Saca el .env real del CT por SSH
3. Compara: solo nombres y huellas, nunca valores

NO IMPRIME VALORES. Solo nombres, huellas y diffs de claves.

Trasladado tal cual de las herramientas de antes (`ops/vault-ensayo.py`, paso 3a del plan de la bóveda
completa). Lo que cambia: las rutas (servicios, plantillas) salen de `boveda.motor.datos`,
la lista de VMs sale de la topología de los datos y el registro es el del paquete. El
`parse_env` de este fichero se queda como estaba: no es el de `boveda.motor.entorno`.

Códigos de salida (decididos en el 3d-i, 2026-11-14):
  0  todo IDÉNTICO byte a byte, y se ha comparado al menos un servicio
  1  cualquier otra cosa: DIFF, fallo (plantilla que falta, .env no accesible, ssh que
     devuelve error), EQUIVALENTE o PARCIAL, o no se ha comparado nada.
EQUIVALENTE y PARCIAL salen con 1 a propósito: el propio mensaje pide revisarlos antes de
desplegar, y el código no distingue «revisado» de «no revisado». Antes salía con 0 con
cualquier DIFF, y un 0 que no significa nada es el verde falso de la regla 23.

Uso:
    python -m boveda.motor.verificacion.ensayo             # todos
    python -m boveda.motor.verificacion.ensayo --ct 118    # un solo CT
"""
import sys, yaml, re, subprocess, hashlib, json

from .. import datos as _datos
from ..lineas import lineas
from .. import entorno
from .. import registro
from ..entorno import comillas

VERDE, ROJO, AMAR, GRIS, FIN_ = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"
P_SECRET = re.compile(r'\$\{SECRET:([a-z0-9_]+)\}')

def h(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()[:10]

# El mapa invitado -> nodo vive en ops/lib/entorno.py, no aquí. Esta copia
# local decía {"111": "nodo2"} con nodo1 por defecto: el CT 136 (primer CT de
# nodo2, 2026-09-24) salía como "0 OK, +6 solo en plantilla" porque se buscaba
# en nodo1, donde no existe — un falso "nada desplegado" con el .env en su sitio.

# (servicio, ct, ruta_del_env_en_el_guest)
# Qué se verifica: lo mismo que se despliega. Desde el 2026-10-09 se DERIVA del
# registro (sección `despliegues` de ops/vault-mapa.yaml); antes era una lista
# escrita aquí que tenía que coincidir a mano con la del deployer.

def cargar_secrets() -> dict:
    env_path = _datos.datos().servicios
    secrets = {}
    if not env_path.exists():
        return secrets
    r = subprocess.run(["sops", "-d", str(env_path)], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return secrets
    for linea in lineas(r.stdout):
        if "=" in linea and not linea.startswith("#"):
            k, v = linea.split("=", 1)
            secrets[k.strip()] = v
    return secrets

def render_env(servicio: str, secrets: dict) -> str:
    tpl = _datos.datos().plantilla(servicio)
    if not tpl.exists():
        return None
    text = tpl.read_text()
    lineas_out = []
    for linea in lineas(text):
        if linea.lstrip().startswith("#") or not linea.strip():
            continue
        def sust(m):
            return secrets.get(m.group(1).upper(), m.group(0))
        lineas_out.append(P_SECRET.sub(sust, linea))
    return "\n".join(lineas_out) + "\n"

def leer_env_remoto(ct: int, ruta: str) -> str:
    """El .env vivo, o None si no se puede leer (eso cuenta como fallo, no como vacío).

    Solo la salida ESTÁNDAR es el fichero. Antes se concatenaba stderr: un «ssh: connection
    refused» se comparaba como si fuera el .env, y salía como PARCIAL o DIFF en vez de fallo.
    Un código de salida distinto de 0 tampoco es un fichero.
    """
    nodo = entorno.nodo_de(ct)
    if entorno.es_vm(ct):
        cmd = f"qm guest exec {ct} --pass-stdin 1 -- sh -s"
    else:
        cmd = f"pct exec {ct} -- sh -s"
    script = (f"[ -r {comillas(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}\n"
              f"cat {comillas(ruta)}\n")
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", nodo, cmd],
            input=script, capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    salida = r.stdout
    if "NOACCESIBLE" in salida:
        return None
    # qm guest exec devuelve un sobre JSON con out-data y exitcode
    if entorno.es_vm(ct) and salida.strip().startswith("{"):
        try:
            resp = json.loads(salida)
        except ValueError:
            return salida
        if resp.get("exitcode", 0) != 0:
            return None
        return resp.get("out-data", "")
    return salida

def parse_env_orden(texto: str) -> list:
    """Las claves en el orden en que aparecen. parse_env pierde el orden."""
    return entorno.claves_en_orden(texto)

def parse_env(texto: str) -> dict:
    """Devuelve {clave: valor} de un .env.

    Es el parser único de `entorno` (paso 3d-i), con recorte de valores. Cambia solo en
    una cosa: una línea de comentario con sangría («  # CLAVE=x») antes daba la clave
    «# CLAVE» y ahora se ignora, como en el resto de herramientas.
    """
    return entorno.parsear_env(texto, recortar_valores=True)

def main() -> int:
    solo_ct = None
    for a in sys.argv:
        if a == "--ct" and sys.argv.index(a) + 1 < len(sys.argv):
            solo_ct = sys.argv[sys.argv.index(a) + 1]

    secrets = cargar_secrets()
    if not secrets:
        sys.exit("No se pueden descifrar los secrets. ¿Está la clave age del operador?")

    ok = diff = fail = equiv = parcial = 0
    print(f"\n{'═'*72}\n  Ensayo en seco — .env renderado vs producción\n{'═'*72}")

    for servicio, ct, ruta in registro.servicios_ensayo():
        if solo_ct and str(ct) != solo_ct:
            continue

        render = render_env(servicio, secrets)
        if render is None:
            print(f"  {AMAR}SIN TPL {FIN_} {servicio:<20} CT{ct}")
            fail += 1
            continue

        real = leer_env_remoto(ct, ruta)
        if real is None:
            print(f"  {AMAR}NO ACCES{FIN_} {servicio:<20} CT{ct}  {ruta}")
            fail += 1
            continue

        # NIVEL 1: la comparación de verdad
        if render == real:
            print(f"  {VERDE}IDÉNTICO{FIN_} {servicio:<20} CT{ct}  byte a byte")
            ok += 1
            continue

        render_dict = parse_env(render)
        real_dict = parse_env(real)

        claves_render = set(render_dict.keys())
        claves_real = set(real_dict.keys())
        solo_render = claves_render - claves_real
        solo_real = claves_real - claves_render

        coinciden = desfasan = 0
        for k in sorted(claves_render & claves_real):
            if h(render_dict[k]) == h(real_dict[k]):
                coinciden += 1
            else:
                desfasan += 1
                print(f"  {ROJO}DIFF   {FIN_} {servicio:<20} CT{ct}  {k}: "
                      f"render={h(render_dict[k])} real={h(real_dict[k])}")

        # aviso: un valor multilínea no se puede comparar con parse_env
        multi = [k for k in claves_render & claves_real
                 if "\n" in render_dict[k] or "\n" in real_dict[k]]
        if multi:
            print(f"  {AMAR}OJO    {FIN_} {servicio:<20} CT{ct}  "
                  f"multilínea, comparación por clave NO fiable: {', '.join(multi)}")

        if solo_render:
            print(f"  {AMAR}SOLO TPL{FIN_} {servicio:<20} CT{ct}  claves: {', '.join(sorted(solo_render))}")
        if solo_real:
            print(f"  {AMAR}SOLO CT {FIN_} {servicio:<20} CT{ct}  claves: {', '.join(sorted(solo_real))}")

        if desfasan == 0 and not solo_render and not solo_real:
            # mismos pares clave-valor, distintos bytes: explicar en qué
            motivos = []
            if [l for l in render.splitlines() if l.strip().startswith("#")] != \
               [l for l in real.splitlines() if l.strip().startswith("#")]:
                motivos.append("comentarios")
            if [k for k in parse_env_orden(render)] != [k for k in parse_env_orden(real)]:
                motivos.append("orden de las claves")
            if render.count("\n") != real.count("\n"):
                motivos.append("líneas en blanco o salto final")
            if render.count(chr(34)) != real.count(chr(34)):
                motivos.append("comillas")
            equiv += 1
            print(f"  {AMAR}EQUIVAL{FIN_} {servicio:<20} CT{ct}  {coinciden} claves OK, "
                  f"bytes distintos ({', '.join(motivos) or 'motivo no identificado'})")
        elif desfasan == 0:
            parcial += 1
            print(f"  {AMAR}PARCIAL{FIN_} {servicio:<20} CT{ct}  {coinciden} OK, "
                  f"+{len(solo_render)} tpl, +{len(solo_real)} CT")
        else:
            diff += 1

    print(f"\n{'─'*72}")
    print(f"  idénticos: {ok} · equivalentes: {equiv} · parciales: {parcial} · "
          f"diff: {diff} · fallos: {fail}")
    if ok + equiv + parcial + diff + fail == 0:
        print(f"  {ROJO}No se ha comparado ningún servicio: revisa --ct y el registro.{FIN_}")
        return 1
    if diff == 0 and fail == 0 and equiv == 0 and parcial == 0:
        print(f"  {VERDE}Todos los .env renderados son byte a byte idénticos a producción.{FIN_}")
    elif diff == 0 and fail == 0:
        print(f"  {AMAR}Ningún valor difiere, pero {equiv + parcial} fichero(s) no son")
        print(f"  byte a byte idénticos. Revisa arriba el motivo antes de desplegar.{FIN_}")
    else:
        print(f"  {AMAR}Hay diferencias. Las claves SOLO CT son variables de configuración")
        print(f"  (no secretos) que aún no están en las plantillas. Las DIFF son")
        print(f"  secretos cuyo valor renderado no coincide con producción.{FIN_}")
    return 0 if (diff == 0 and fail == 0 and equiv == 0 and parcial == 0) else 1

if __name__ == "__main__":
    sys.exit(main())
