"""Búsqueda de copias NO DECLARADAS de los secretos del vault en producción.

Trasladado «tal cual» de las herramientas de antes (`ops/buscar-copias.py`, paso 3b del plan de
la bóveda completa). Mismo comportamiento, mismas salidas y mismos códigos. Lo
que cambia: las rutas del vault y del registro salen de `boveda.motor.datos`, y
los nodos salen de la topología (`boveda.yaml`), no de una lista escrita aquí.

POR QUÉ EXISTE: `verificar-vivo.py` responde "¿el destino declarado usa lo que el
vault dice?". Esta herramienta responde la pregunta contraria, que es la que hace
daño: "¿hay algún sitio con este secreto que el registro no conozca?".

Nació el 2026-08-25. `smtp_password` figuraba con un destino y tenía cuatro: la
misma contraseña estaba en /etc/postfix/sasl_passwd de nodo1, nodo2 y copias. Rotarla
habría dejado postfix muerto en los tres a la vez, en silencio. Se encontró por
casualidad al leer una nota vieja de auditoría; no había nada que lo detectara.

Un destino no declarado no es un problema hasta que rotas. Entonces es el
problema: el vault y producción se separan justo donde nadie mira.

NO IMPRIME VALORES. Solo nombres, rutas y huellas.

    python -m boveda.motor.copias                       # todo
    python -m boveda.motor.copias --secreto smtp_password
    python -m boveda.motor.copias --secreto <secreto> --ct 923 --tiempo 900

Salida: 0 nada fuera del registro · 1 copias no declaradas · 2 INCOMPLETO (algún
CT no respondió a tiempo: lo mirado está limpio, pero eso no autoriza a rotar).

Heredado, para el paso 3d (no se arregla en el traslado):
  · `cosechar` cuenta como «mirado» un CT cuyo `pct exec` falla con un código
    distinto de 124 y 137 (p. ej. ssh devuelve 255) y no tiene salida: ese CT
    aparece como limpio. Es el caso que la regla 23 prohíbe.
  · La búsqueda es por subcadena: un valor que aparezca dentro de otro texto
    cuenta como copia, y un valor con comillas al principio o al final se busca
    sin ellas.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys

import yaml

from . import datos as _datos
from .lineas import lineas

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"

# Donde se mira. No es el disco entero: es donde un secreto acaba de verdad.
FICHEROS_NODO = ["/etc/postfix/sasl_passwd", "/etc/postfix/main.cf",
                 "/root/.pgpass", "/etc/aliases"]


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def nodos(d: _datos.Datos | None = None) -> list[str]:
    """Las máquinas que se miran, en el orden de siempre: el nodo por defecto, los
    nodos de los guests y los hosts declarados. Con el registro de las herramientas de antes,
    eso es nodo1, nodo2 y copias. El orden se nota en la salida."""
    t = (d or _datos.datos()).topologia
    salida: list[str] = []
    for n in ([t.nodo_por_defecto] if t.nodo_por_defecto else []) + sorted(set(t.nodos.values())) \
            + sorted(t.hosts):
        if n not in salida:
            salida.append(n)
    return salida


def vault() -> dict:
    r = subprocess.run(["sops", "-d", str(_datos.datos().servicios)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit(f"No se pudo descifrar el vault: {r.stderr[:200]}")
    d = {}
    for l in lineas(r.stdout):
        if "=" in l and not l.strip().startswith("#"):
            k, _, v = l.partition("=")
            v = v.strip().strip('"').strip("'")
            # Por debajo de 8 caracteres hay demasiados falsos positivos:
            # un puerto o una version coinciden con cualquier cosa.
            if len(v) >= 8:
                d[k.strip()] = v
    return d


def ssh(destino: str, orden: str, tiempo=90):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                           destino, orden], capture_output=True, text=True, timeout=tiempo)


SCRIPT_NODO = r"""
for f in /etc/postfix/sasl_passwd /etc/postfix/main.cf /root/.pgpass /etc/aliases; do
  [ -r "$f" ] && { echo "#F:$f"; cat "$f" 2>/dev/null; }
done
# Sin `pct` (un host que no es Proxmox) no hay CT. Con él, que falle no es lo mismo que no tener ninguno.
if command -v pct >/dev/null 2>&1; then L=$(pct list 2>/dev/null) || echo "##SINLISTA"; fi
echo "##CTS $(printf '%s\n' "$L" | awk 'NR>1 && $2=="running" {print $1}' | tr '\n' ' ')"
"""

SCRIPT_CT = r"""
docker ps -q 2>/dev/null | xargs -r docker inspect   --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null
find /opt /root /etc /var/www -maxdepth 5 -type f   \( -name '*.env*' -o -name '.env*' -o -name '*.conf' -o -name '*.ini'      -o -name '*.yaml' -o -name '*.yml' -o -name '*.json' -o -name 'config.php'      -o -name '*.toml' -o -name 'sasl_passwd' -o -name '.pgpass' \)   -size -512k 2>/dev/null | head -500 | while read -r f; do
    echo "#F:$f"; cat "$f" 2>/dev/null
done
# El último `cat` puede fallar (un fichero ilegible) y el código del guion saldría distinto
# de 0 con TODA la salida buena. Se termina con 0 para que un código distinto de 0 signifique
# que el guion no llegó al final, que es lo que cosechar() necesita saber.
exit 0
"""

# Segundos por CT. El 2026-10-09, con nodo1 al 85 % de presión de E/S, la versión
# que leía TODOS los CT de un nodo en una sola orden agotó sus 20 minutos y se
# cayó sin decir nada de ninguno. Ahora un CT lento se queda sin mirar, se dice
# cuál, y el veredicto es INCOMPLETO, nunca verde.
TIEMPO_CT = 240


def _ssh(nodo: str, orden: str, entrada: str, tiempo: int):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", nodo, orden],
                          input=entrada, capture_output=True, text=True, timeout=tiempo)


def cosechar(correr=_ssh, tiempo_ct: int = TIEMPO_CT, solo: set = None, lista_nodos=None) -> tuple:
    """-> ([(ubicacion, texto)], [ubicaciones que NO se pudieron mirar]).

    DOS FUENTES POR CT, y la segunda es la que faltaba en la primera versión.
    Solo se leía el entorno de Docker; de los 23 CTs en marcha, OCHO no usan
    Docker —el 117 entre ellos, donde vive un secreto de sesión de una API externa— así que
    quedaban invisibles y el barrido salía en verde sin haberlos mirado.
    Un verificador que no puede fallar no verifica nada.

    El script viaja por stdin, no por la línea de órdenes: encadenar
    ssh -> pct exec -> sh con comillas anidadas es como se cuelan los fallos
    silenciosos de escapado. `timeout` va DENTRO del CT y sin --foreground, así
    mata el grupo entero (find y cat incluidos) y no deja procesos huérfanos.
    """
    cosecha, sin_mirar = [], []
    for n in (lista_nodos if lista_nodos is not None else nodos()):
        try:
            r = correr(n, "sh -s", SCRIPT_NODO, 120)
        except subprocess.TimeoutExpired:
            sin_mirar.append(f"{n} (nodo entero)")
            continue
        cts, buf = [], []
        for linea in r.stdout.splitlines():
            if linea.startswith("##CTS"):
                cts = linea.split()[1:]
            elif linea == "##SINLISTA":
                sin_mirar.append(f"{n} (pct list falló: no se sabe qué CT tiene en marcha)")
            else:
                buf.append(linea)
        if r.returncode != 0:
            # Antes solo contaba si además no había ni ficheros ni CT: un nodo que fallaba
            # a mitad dejaba su mitad de la búsqueda como si fuera la completa (regla 23).
            # Los CT que sí aparecen en la lista se miran igual.
            sin_mirar.append(f"{n} (nodo entero: ssh falló)")
        cosecha.append((f"{n} (ficheros del nodo)", "\n".join(buf)))
        for c in cts:
            if solo and c not in solo:
                continue
            # El número viene de la salida de `pct list` del nodo y va a una orden remota: lo que
            # no sea un número no se ejecuta, y cuenta como CT no mirado.
            if not c.isdigit():
                sin_mirar.append(f"CT{c}")
                continue
            try:
                r = correr(n, f"pct exec {c} -- timeout -k 5 {tiempo_ct} sh -s",
                           SCRIPT_CT, tiempo_ct + 30)
            except subprocess.TimeoutExpired:
                sin_mirar.append(f"CT{c}")
                continue
            # Cualquier código distinto de 0 es un CT NO mirado. Antes solo 124 y 137
            # (el timeout) contaban así: un pct exec que fallaba sin salida se daba por
            # «mirado y limpio» (regla 23). SCRIPT_CT termina con `exit 0`, así que aquí
            # el código solo puede venir de ssh, de pct o del timeout.
            if r.returncode != 0:
                sin_mirar.append(f"CT{c}")
                continue
            cosecha.append((f"CT{c}", r.stdout))
    return cosecha, sin_mirar


def _transporte_orden():
    """La orden forzada si hay nodos conectados (0.5); None si se entra por ssh como siempre."""
    from ..conectores import elegir as _elegir
    from ..conectores import operaciones as _op
    t = _elegir.conector()
    return t if isinstance(t, _op.Orden) else None


def buscar_por_orden(t, secretos: dict, solo: set | None = None) -> tuple:
    """Con nodos conectados: cada nodo mira sus ficheros y los de sus CT y VM (`huellas_copias`), y solo devuelve
    las huellas que casan; ningún contenido sale del nodo. -> ([(nombre, ubicación)], [sin mirar]).

    La búsqueda es por valores enteros (la línea, lo que va tras `=` o `:`, cada palabra), no por subcadena: un valor
    metido dentro de otro texto ya no cuenta como copia (docs/ORDEN-FORZADA.md § 0.5)."""
    from ..conectores import operaciones as _op
    por_huella = {hashlib.sha256(v.encode()).hexdigest(): n for n, v in secretos.items()}
    huellas = sorted(por_huella)
    hallazgos, sin_mirar = [], []

    def mirar(lugar, etiqueta):
        for i in range(0, len(huellas), _op.of.TOPE_HUELLAS):
            try:
                res, completo = t.huellas_copias(lugar, huellas[i:i + _op.of.TOPE_HUELLAS])
            except _op.ErrorOrden as e:
                sin_mirar.append(f"{etiqueta} ({e})")
                return
            if not completo:
                sin_mirar.append(f"{etiqueta} (demasiado que leer)")
            hallazgos.extend((por_huella[h], f"{etiqueta}:{donde}") for h, donde in res)

    if not huellas:
        return hallazgos, sin_mirar
    # 0.7.2: un destino (con receptor o libre) no tiene guests ni «ficheros del nodo»: se mira la propia máquina, y la
    # etiqueta es su nombre, el mismo que lleva `ct:` en el mapa (así `declarados` la reconoce).
    destinos = set(getattr(t, "maquinas", ())) | set(getattr(getattr(t, "libres", None), "conexiones", None) or ())
    for n in sorted(destinos):
        if not solo or n in solo:
            mirar(t.lugar(n), n)
    for n in sorted(set(t.conexiones) - destinos):
        mirar(t.lugar_nodo(n), f"{n} (ficheros del nodo)")
        try:
            inv = t.inventario_nodo(n)
        except _op.ErrorOrden as e:
            sin_mirar.append(f"{n} (inventario: {e})")
            continue
        fallos = inv.get("fallos")
        if fallos:
            sin_mirar.append(f"{n} (no se sabe qué máquinas tiene en marcha: {'; '.join(fallos)})")
        elif fallos is None and not inv["guests"]:
            # Un receptor anterior a la 0.9.10 manda la misma lista vacía si el nodo no tiene máquinas que si no pudo
            # leerlas.
            sin_mirar.append(f"{n} (no dice ninguna máquina y su receptor es antiguo: vuelve a pegar su orden de alta)")
        for g in inv["guests"]:
            if solo and g["id"] not in solo:
                continue
            if not g["permitido"] or g["estado"] == "stopped":
                continue                     # excluido o parado: no hay nada vivo que mirar
            if g["estado"] != "running":
                # Ni en marcha ni parada: el nodo no lo sabe (R1-01), o está en pausa. No se ha mirado: no es un verde.
                sin_mirar.append(f"{'VM' if g['tipo'] == 'vm' else 'CT'}{g['id']} (estado: {g['estado']})")
                continue
            if g["tipo"] == "vm" and g.get("agente") != "responde":
                sin_mirar.append(f"VM{g['id']} (sin agente de QEMU)")
                continue
            mirar(_op.Lugar(n, g["id"]), f"{'VM' if g['tipo'] == 'vm' else 'CT'}{g['id']}")
    return hallazgos, sin_mirar


# La copia que deja la propia bóveda junto a lo que escribe (orden_forzada.SUFIJO_COPIA).
COPIA_PROPIA = re.compile(r"\.bak-[0-9]{8}-[0-9]{6}\Z")


def por_fichero(texto: str) -> list:
    """[(dónde, texto)] de lo cosechado por ssh en una máquina: el entorno de sus contenedores («docker:») y cada
    fichero («#F:ruta»)."""
    partes = re.split(r"^#F:(.*)$", texto, flags=re.M)
    return [("docker:", partes[0]), *zip(partes[1::2], partes[2::2])]


def declarados(mapa: dict, nombre: str) -> dict:
    """{máquina: [{"ruta", "var", "dentro"}]}: dónde va a escribir la rotación ESTE secreto, según el registro. Un
    destino sin `fichero` está en el .env de su programa, o en el del principal de su CT.

    Solo los destinos. El `origen` dice de dónde salió el valor: si sigue ahí y no es un destino, la rotación dejaría
    esa copia con el valor viejo, que es justo lo que se busca aquí."""
    programas = mapa.get("despliegues") or {}
    principal = {}
    for p in sorted(programas.values(), key=lambda p: bool(p.get("secundario"))):
        principal.setdefault(str(p.get("ct")), p.get("env"))
    for sec in ("services", "infrastructure"):
        e = (mapa.get(sec) or {}).get(nombre.lower())
        if e:
            out: dict = {}
            for d in (e.get("destinos") or []):
                if not (isinstance(d, dict) and d.get("ct")):
                    continue
                ct = str(d["ct"])
                suyos = out.setdefault(ct, [])
                if d.get("formato") != "postgres_fila":           # una fila de una base no es un fichero
                    env = (programas.get(d.get("servicio")) or {}).get("env") or principal.get(ct)
                    suyos.append({"ruta": str(d.get("fichero") or env or ""), "var": bool(d.get("var")),
                                  "dentro": bool(d.get("dentro"))})
            return out
    return {}


def destino_de(donde: str, destinos: list, halladas: set) -> str:
    """Por qué `donde` es uno de los sitios declarados en esa máquina, o «» si no lo es. (Auditoría 2026-12, S4a-03:
    antes bastaba con que la máquina tuviera alguno, y una copia en otro fichero pasaba por declarada.)

    Comparar rutas a secas dejaría la búsqueda siempre en rojo. También son el sitio declarado:
      · la copia `.bak-<sello>` que la bóveda deja al escribirlo;
      · el entorno de un contenedor, si el secreto está declarado ahí como variable: Docker no dice de qué fichero la
        cargó, pero ese fichero, si es otro, sale por su cuenta;
      · la ruta de DENTRO de un contenedor, que desde fuera se ve por su volumen: con `dentro` basta el nombre del
        fichero; sin él, tiene que coincidir también su carpeta, y no haberse encontrado la declarada tal cual;
      · la descripción libre de un destino manual, si nombra ese fichero."""
    if donde.startswith("docker:"):
        return "contenedor" if any(d["var"] for d in destinos) else ""
    ruta = COPIA_PROPIA.sub("", donde)
    if any(ruta == d["ruta"] for d in destinos):
        return "ruta"
    partes = ruta.split("/")
    for d in destinos:
        suyas = d["ruta"].split("/")
        if not d["ruta"].startswith("/"):
            if partes[-1] in re.findall(r"[\w.-]+", d["ruta"]):
                return "manual"
        elif d["dentro"] and partes[-1] == suyas[-1]:
            return "volumen"
        elif partes[-2:] == suyas[-2:] and d["ruta"] not in halladas:
            return "volumen"
    return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secreto")
    ap.add_argument("--ct", action="append", help="solo estos CT (se puede repetir)")
    ap.add_argument("--tiempo", type=int, default=TIEMPO_CT, help="segundos por CT")
    a = ap.parse_args(argv)

    d = _datos.datos()
    secretos = vault()
    if a.secreto:
        k = a.secreto.upper()
        secretos = {k: secretos[k]} if k in secretos else {}
        if not secretos:
            print(f"  {ROJO}'{a.secreto}' no esta en services.sops.env{FIN}")
            return 1
    mapa = yaml.safe_load(d.mapa.read_text())

    print(f"\n{'═'*72}\n  Copias no declaradas de secretos del vault\n{'═'*72}")
    print(f"  {len(secretos)} secretos · buscando en las máquinas y sus contenedores\n")

    t = _transporte_orden()
    if t is not None:
        hallazgos, sin_mirar = buscar_por_orden(t, secretos, set(a.ct or []))
        # Lo mismo que abajo, con lo que ya casó en el nodo: (nombre, ubicación) en vez de (ubicación, texto).
        cosecha = [(ubic, None, nombre) for nombre, ubic in hallazgos]
    else:
        cosecha, sin_mirar = cosechar(correr=_ssh, tiempo_ct=a.tiempo, solo=set(a.ct or []), lista_nodos=nodos(d))
    if a.ct:
        print(f"  {AMAR}Solo los CT {', '.join(a.ct)}: el veredicto vale para ellos, no para todo.{FIN}")
    print(f"  {GRIS}{len(cosecha)} ubicaciones cosechadas{FIN}\n")

    sospechas = 0
    for nombre, valor in sorted(secretos.items()):
        ok = declarados(mapa, nombre)
        encontrado = []                                  # (máquina, dónde dentro de ella, cómo se enseña)
        for ubic, texto, *ya in cosecha:
            maquina = ubic.split(":")[0].replace("CT", "").replace("VM", "").split(" ")[0]
            if ya:
                if ya[0] == nombre:
                    encontrado.append((maquina, ubic.partition(":")[2], ubic))
            else:
                encontrado += [(maquina, donde, f"{ubic}:{donde}") for donde, t in por_fichero(texto) if valor in t]
        en_docker = 0
        for maquina, donde, ubic in encontrado:
            por = destino_de(donde, ok.get(maquina, []), {d for m, d, _ in encontrado if m == maquina})
            if por:
                en_docker += por == "contenedor"
                if por == "volumen":
                    print(f"  {GRIS}{nombre}: {ubic} se toma por el destino declarado, visto desde fuera de su "
                          f"contenedor.{FIN}")
                continue
            sospechas += 1
            print(f"  {AMAR}NO DECLARADO{FIN} {nombre:32} en {ubic}")
            suyos = sorted(f"{m}:{d['ruta'] or '(sin fichero)'}" for m, ds in ok.items() for d in ds)
            print(f"               {GRIS}huella {h(valor)} · el mapa declara: {', '.join(suyos) or 'nada'}{FIN}")
        if en_docker:
            print(f"  {GRIS}{nombre}: además, en el entorno de {en_docker} contenedor(es) de máquinas donde está "
                  f"declarado como variable.{FIN}")

    print(f"\n{'─'*72}")
    if sospechas:
        print(f"  {AMAR}{sospechas} copias fuera del mapa.{FIN} "
              f"Declararlas ANTES de rotar, o la rotacion las dejara atras.")
        return 1
    if sin_mirar:
        print(f"  {ROJO}INCOMPLETO: {len(sin_mirar)} sin mirar ({', '.join(sin_mirar)}).{FIN} "
              f"Ninguna copia en lo mirado, pero eso no es un verde: no se rota hasta mirarlos.")
        return 2
    print(f"  {VERDE}Ninguna copia fuera de lo declarado.{FIN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
