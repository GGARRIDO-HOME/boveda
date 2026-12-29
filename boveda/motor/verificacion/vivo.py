#!/usr/bin/env python3
"""Comprueba que el PROCESO VIVO usa de verdad el secreto que hay en el vault.

Trasladado tal cual de las herramientas de antes (`ops/verificar-vivo.py`, paso 3a del plan de la bóveda
completa, `plans/boveda-completa-plan-de-construccion-2026-11-14.md`). Lo que cambia: las
rutas salen de `boveda.motor.datos` y los imports son del paquete. Los textos que imprime
no cambian, aunque citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

POR QUE EXISTE: hasta ahora el sistema verificaba que el fichero se habia
escrito. Eso no es lo mismo que el proceso lo esté usando, y la diferencia
costó tres incidentes en una noche:

  · `docker compose restart` NO relee el .env. PostgreSQL tenía la contraseña
    nueva y el contenedor la vieja: bucle de caída.
  · Una DATABASE_URL con el driver equivocado estuvo NUEVE HORAS desplegada e
    invisible, porque el contenedor seguía con el entorno bueno en memoria.
  · El healthcheck decía HEALTHY sobre un contenedor que se moría y renacía.

Las tres se cazan con las dos comprobaciones de aquí:

  VALOR     — lo que el proceso tiene cargado coincide con lo que dice el vault
  FRESCURA  — el proceso arrancó DESPUÉS de la última escritura de su fichero.
              Si arrancó antes, está corriendo con lo viejo por mucho que el
              fichero en disco sea correcto.

    python -m boveda.motor.verificacion.vivo            # todos
    python -m boveda.motor.verificacion.vivo --ct 110   # uno
    python -m boveda.motor.verificacion.vivo --secreto app_token     # uno; sale con 4 si no ha podido comparar nada
"""
import base64, hashlib, json, re, subprocess, sys, yaml

from .. import datos as _datos
from .. import entorno
from ..entorno import comillas
from .. import huellas as huellas_lib
from .. import registro
from ..contrato import SIN_COMPARAR

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"
RECIEN = "--recien-cambiado"        # lo pasa quien acaba de cambiar el valor


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


# ── 0.7.2: por las operaciones (orden forzada de un nodo conectado, o un destino) ─────────────────────────────────
# Antes, todo esto iba por `ssh nodo pct exec … sh -s` con un guion libre: la orden forzada lo rechaza y un destino no
# tiene `pct`, así que con nodos conectados o destinos el veredicto era «SIN RESPUESTA» y no se podía rotar nada. Por
# las operaciones, lo vivo viene de `vivo` (solo lo que dice la configuración firmada) y los ficheros de `leer`; se
# interpretan aquí con las mismas reglas que los guiones de siempre.

_TRANSPORTE: list = []        # [conector o None], calculado una vez
_VIVO: dict = {}              # guest -> la última respuesta de `vivo` (unidades y ficheros, para RANCIO)


def _transporte():
    if not _TRANSPORTE:
        try:
            from ...conectores import elegir as _elegir
            from ...conectores import operaciones as _op
            t = _elegir.conector()
            _TRANSPORTE.append(t if isinstance(t, _op.Orden) else None)
        except Exception:                                          # noqa: BLE001 - sin conector, el camino de siempre
            _TRANSPORTE.append(None)
    return _TRANSPORTE[0]


def por_orden(guest):
    """(conector, Lugar) si `guest` se alcanza por las operaciones: un CT o VM de un nodo conectado, un destino o el
    propio nodo conectado. None: por el camino de siempre (ssh y pct)."""
    t = _transporte()
    if t is None:
        return None
    g = str(guest)
    libres = getattr(getattr(t, "libres", None), "conexiones", None) or {}
    try:
        if getattr(t, "es_destino", lambda _n: False)(g):
            lugar = t.lugar(g)
        elif g.isdigit():
            lugar = t.lugar(g)
        elif g in t.conexiones:
            lugar = t.lugar_nodo(g)
        else:
            return None
    except Exception:                                              # noqa: BLE001
        return None
    return (t, lugar) if lugar.nodo in t.conexiones or lugar.nodo in libres else None


def leer_por_orden(guest, ruta: str, dentro=None):
    """El texto de un fichero por las operaciones (`leer`, o `leer_dentro` de un contenedor), o None."""
    from ...conectores import operaciones as _op
    t, lugar = por_orden(guest)
    try:
        crudo = t.leer_dentro(lugar, dentro, ruta) if dentro else t.leer(lugar, ruta)
    except _op.ErrorOrden:
        return None
    return crudo.decode("utf-8", "replace")


def remoto(guest, script: str) -> str:
    """Ejecuta el script dentro del guest, sea contenedor o VM.

    Antes cableaba `pct exec`, que solo vale para LXC. Una VM devolvia cadena
    vacia y su destino se saltaba en silencio — el verificador contaba como
    "sin novedad" algo que ni habia intentado mirar. Hoy no hay ningun destino
    en VM, asi que no ocultaba nada; era una trampa esperando al siguiente.
    """
    g = str(guest)
    if es_maquina(g):
        # El destino ES una máquina (un nodo, un host o una de `topologia.maquinas`), no un guest suyo: un
        # sasl_passwd de postfix vive en el nodo. Antes se les aplicaba `pct exec <nodo> -- sh -s`, que no
        # existe: el resultado era "sin respuesta" y el veredicto seguia saliendo verde.
        argv = _llevar(g, "sh -s")
    else:
        argv = _llevar(entorno.nodo_de(guest), entorno.orden_ejecucion(guest))
    try:
        r = subprocess.run(argv, input=script, capture_output=True, text=True, timeout=90)
        if es_maquina(g) or not entorno.es_vm(guest):
            return r.stdout
        # `qm guest exec` no devuelve la salida: devuelve un JSON que la
        # envuelve. Guardar esa envoltura por la salida real es exactamente lo
        # que dejo basura en pdm_tokens.
        try:
            return json.loads(r.stdout).get("out-data", "")
        except Exception:
            return ""
    except Exception:
        return ""


def valor_por_formato(guest, fmt, fichero, var, seccion):
    """El valor de un destino que NO vive ni en el entorno ni en un .env.

    Devuelve None si este formato no se sabe comprobar todavia; asi el que
    llama distingue "no cuadra" de "no se ha mirado", que era justo lo que se
    confundia antes.
    """
    if fichero and por_orden(guest) and fmt in ("yaml", "yaml_lista", "postfix_sasl"):
        texto = leer_por_orden(guest, fichero)
        return None if texto is None else valor_de_texto(fmt, texto, var, seccion)

    if fmt == "yaml" and fichero:
        # awk acotado a la seccion: pve.yml tiene un token_value por nodo y
        # coger el primero daria por bueno el del nodo equivocado.
        # Sección, variable y fichero viajan como valores de entorno o entre comillas
        # simples (comillas()). Antes iban con %r —el repr de Python, que no es un escapado
        # de shell— y con %s sin comillas: un ' en la sección o en la ruta rompía el guion.
        if seccion:
            script = (
                "S=%s C=%s awk '\n"
                "  BEGIN {s = ENVIRON[\"S\"]; c = ENVIRON[\"C\"]}\n"
                "  $0 ~ \"^\"s\":[ \\t]*$\" {d=1; next}\n"
                "  d && /^[^[:space:]#]/ {d=0}\n"
                "  d && $0 ~ \"^[[:space:]-]*\"c\":\" "
                "{sub(\"^[[:space:]-]*\"c\":[[:space:]]*\",\"\"); print; exit}\n"
                "' %s\n" % (comillas(seccion), comillas(var), comillas(fichero)))
        else:
            prog = f"s/^[[:space:]-]*{re.escape(var)}:[[:space:]]*(.*)$/\\1/p"
            script = f"sed -nE {comillas(prog)} {comillas(fichero)} | head -1\n"
        salida = remoto(guest, script)
        return salida.rstrip("\n") if salida.strip() else None

    if fmt == "yaml_lista" and fichero:
        # Un elemento de secuencia cuyo valor empieza por "<clave>:". El valor
        # del vault incluye ese prefijo, asi que se devuelve la linea entera
        # sin comillas ni guion.
        prog = f"s/^[[:space:]]*-[[:space:]]*\"?({re.escape(var)}:.*[^\"])\"?[[:space:]]*$/\\1/p"
        script = f"sed -nE {comillas(prog)} {comillas(fichero)} | head -1\n"
        salida = remoto(guest, script)
        return salida.rstrip("\n") if salida.strip() else None

    if fmt == "postfix_sasl" and fichero:
        # "[servidor]:587 usuario:contrasena" — el vault guarda SOLO la
        # contrasena, que es lo que va tras los ultimos dos puntos.
        script = f"sed -n '1s/.*://p' {comillas(fichero)}\n"
        salida = remoto(guest, script)
        return salida.rstrip("\n") if salida.strip() else None

    if fmt == "postgres_fila" and fichero:
        # `var` viene como esquema.tabla.columna:condicion, igual que lo espera
        # el escritor. Se lee con el mismo `su - postgres` para no depender de
        # credenciales aparte.
        if ":" not in var:
            return None
        tabla, cond = var.split(":", 1)
        col = tabla.rsplit(".", 1)[-1]
        rel = tabla.rsplit(".", 1)[0]
        # La consulta y la base van entre comillas, y el conjunto va como argumento de
        # `su -c`: ningún dato del registro se interpreta como shell.
        sql = f"SELECT {col} FROM {rel} WHERE {cond}"
        orden_psql = f"psql -d {comillas(fichero)} -tAc {comillas(sql)}"
        script = f"su - postgres -c {comillas(orden_psql)} 2>/dev/null\n"
        salida = remoto(guest, script)
        return salida.rstrip("\n") if salida.strip() else None

    return None


def valor_de_texto(fmt, texto: str, var: str, seccion=None):
    """Lo mismo que los guiones de `valor_por_formato` (awk y sed), sobre un texto ya leído."""
    lineas = texto.splitlines()
    if fmt == "yaml" and seccion:
        dentro = False
        for l in lineas:
            if re.fullmatch(rf"{re.escape(seccion)}:[ \t]*", l):
                dentro = True
                continue
            if dentro and re.match(r"[^\s#]", l):
                dentro = False
            m = re.match(rf"[\s-]*{re.escape(var)}:\s*(.*)$", l) if dentro else None
            if m:
                return m.group(1) or None
        return None
    if fmt == "yaml":
        for l in lineas:
            m = re.fullmatch(rf"[\s-]*{re.escape(var)}:\s*(.*)", l)
            if m:
                return m.group(1) or None
        return None
    if fmt == "yaml_lista":
        for l in lineas:
            # rstrip, y no `\s*` al final del patrón: con miles de espacios seguidos, probaba cada reparto posible.
            m = re.fullmatch(rf"\s*-\s*\"?({re.escape(var)}:.*[^\"])\"?", l.rstrip())
            if m:
                return m.group(1)
        return None
    if fmt == "postfix_sasl":
        return lineas[0].rsplit(":", 1)[1] or None if lineas and ":" in lineas[0] else None
    return None


def linea_de_variable(texto: str, var: str):
    """La primera línea que da la variable, con el orden de los `grep -m1` de `leer_var_fichero`."""
    lineas = texto.splitlines()
    for patron in (rf"^{re.escape(var)}=", rf"['\"]{re.escape(var)}['\"]", rf"[$]CFG->{re.escape(var)}\s*="):
        for l in lineas:
            if re.search(patron, l):
                return l
    return None


def leer_var_fichero(guest, ruta: str, var: str):
    """El valor de una variable dentro de un fichero del guest, o de dentro de
    un contenedor si la ruta no existe en el sistema de ficheros del LXC."""
    script = (
        "export LC_ALL=C\n"
        f"F={comillas(ruta)}; V={comillas(var)}\n"
        "if [ -r \"$F\" ]; then\n"
        "  grep -m1 \"^$V=\" \"$F\" 2>/dev/null && exit 0\n"
        "  grep -m1 \"['\\\"]$V['\\\"]\" \"$F\" 2>/dev/null && exit 0\n"
        # Moodle y compania: $CFG->dbpass = '...'  — sin comillas en el nombre
        "  grep -m1 \"[$]CFG->$V[[:space:]]*=\" \"$F\" 2>/dev/null && exit 0\n"
        "fi\n"
        "command -v docker >/dev/null 2>&1 || exit 0\n"
        "for c in $(docker ps --format '{{.Names}}'); do\n"
        # F y V llegan como argumentos ($2 y $1) del `sh -c` interior: si el contenedor
        # recibiera la ruta dentro de su propia cadena de comandos, un ' la cerraría.
        "  docker exec -i \"$c\" sh -c " + comillas("grep -m1 \"^$1=\" \"$2\" 2>/dev/null")
        + " _ \"$V\" \"$F\" 2>/dev/null && exit 0\n"
        "  docker exec -i \"$c\" sh -c " + comillas("grep -m1 \"['\\\"]$1['\\\"]\" \"$2\" 2>/dev/null")
        + " _ \"$V\" \"$F\" 2>/dev/null && exit 0\n"
        "done\n")
    if por_orden(guest):
        texto = leer_por_orden(guest, ruta)
        linea = linea_de_variable(texto, var) if texto is not None else None
        return None if linea is None else valor_de_linea(linea)
    salida = remoto(guest, script).strip()
    if not salida:
        return None
    return valor_de_linea(salida.splitlines()[0])


def valor_de_linea(linea: str):
    """El valor que da una línea de configuración (.env, PHP, Moodle)."""
    # PHP PRIMERO. La linea  'dbpassword' => 'valor',  contiene un '=' dentro
    # de la flecha '=>', asi que la rama de clave=valor se la quedaba y
    # devolvia "> 'valor',". Tercera vez esta noche que una subcadena engaña a
    # una comprobacion: si "=>" esta presente, es PHP, no un .env.
    m = re.search(r"=>\s*['\"]([^'\"]*)['\"]", linea)
    if m:
        return m.group(1)
    m = re.search(r"\$[A-Za-z_>-]*\s*=\s*['\"]([^'\"]*)['\"]", linea)   # $CFG->dbpass = '...'
    if m:
        return m.group(1)
    if "=" in linea:
        v = linea.split("=", 1)[1].strip()
        return v.strip('"').strip("'").rstrip(",").strip('"').strip("'")
    return None


def proceso_mas_viejo_que(guest, ruta: str, servicio: str = ""):
    """¿Hay algún servicio que arrancara ANTES del último cambio de este fichero?

    Devuelve el nombre del que esté rancio, o None. Es la comprobación que
    faltaba: un .env correcto en disco no dice nada sobre lo que el proceso
    tiene cargado en memoria."""
    script = (
        "export LC_ALL=C\n"
        f"F={comillas(ruta)}\n"
        "[ -r \"$F\" ] || exit 0\n"
        "MTIME=$(stat -c %Y \"$F\")\n"
        "if command -v systemctl >/dev/null 2>&1; then\n"
        "  systemctl list-units --type=service --state=running --no-legend --plain 2>/dev/null \\\n"
        "   | sed 's/ .*//' | while read -r u; do\n"
        "      ts=$(systemctl show -p ActiveEnterTimestampMonotonic --value \"$u\" 2>/dev/null)\n"
        "      ini=$(date -d \"$(systemctl show -p ActiveEnterTimestamp --value \"$u\" 2>/dev/null)\" +%s 2>/dev/null)\n"
        "      [ -n \"$ini\" ] || continue\n"
        "      [ \"$ini\" -lt \"$MTIME\" ] && printf '%s\\n' \"$u\"\n"
        "   done\n"
        "fi\n")
    if por_orden(guest):
        salida = _rancias_por_orden(guest, ruta)
    else:
        salida = remoto(guest, script).strip()
    if not salida:
        return None
    # Solo cuenta el servicio que DE VERDAD lee ese fichero.
    # El filtro por palabras sueltas daba falsos positivos: el runner de
    # GitHub Actions del CT 123 se llama
    # actions.runner.ANA-HOME.ct123-panel-v2.service y contiene
    # "dashboard", pero no lee el .env de dashboard-v2. Un aviso que salta con
    # lo que no toca acaba ignorandose.
    # Y el filtro por PREFIJO tambien: `servicio.split("-")[0]` de "miapp"
    # es "miapp", que esta dentro de "miapp-scraper.service". El
    # 2026-09-05 llevaba dias marcando RANCIO al scraper por un cambio en
    # /opt/miapp/backend/.env, un fichero que el scraper no lee; el backend
    # si se habia reiniciado. vault-deriva fallaba a diario por eso, y el
    # informe de la VM 111 lo atribuyo a la clave 'infra'. Cuando el deployer
    # sabe el nombre exacto de la unidad (su tabla UNIDAD, o el propio nombre
    # del servicio), se compara EXACTO; el prefijo queda solo para servicios
    # que el deployer no conoce.
    # Solo el nombre exacto. La rama por prefijo que seguía a esto nunca se alcanzaba
    # (si hay `servicio`, el conjunto de nombres exactos no está vacío y se sale antes),
    # así que la regla real ya era esta: si el registro no conoce el nombre, no hay nada
    # que comparar y se devuelve None. Un servicio sin unidad conocida no se vigila por
    # prefijo: eso es el falso positivo del 2026-09-05.
    exactas = set()
    if servicio:
        exactas.add(servicio)
        exactas.update(_unidades_del_deployer().get(servicio, ()))
    unidades = [u for u in salida.splitlines()
                if not u.startswith("actions.runner.")
                and not u.startswith(("systemd-", "user@", "getty"))]
    for u in unidades:
        if u.removesuffix(".service") in exactas:
            return f"'{u}' arrancó antes"
    return None


def _rancias_por_orden(guest, ruta: str) -> str:
    """Como el guion de `proceso_mas_viejo_que`: las unidades activas que arrancaron antes del último cambio de `ruta`,
    con lo que trajo `vivo` de ese guest."""
    d = _VIVO.get(str(guest)) or {}
    mtime = (d.get("ficheros") or {}).get(ruta)
    if mtime is None:
        return ""
    return "\n".join(u if u.endswith(".service") else f"{u}.service"
                     for u, ini in sorted((d.get("unidades") or {}).items()) if ini is not None and ini < mtime)


def _unidades_del_deployer() -> dict:
    """servicio -> {unidad} segun el registro (seccion `despliegues` del mapa).

    Es la misma fuente que usa el deployer para reiniciar: si el nombre esta
    ahi, es el que lee el .env de verdad. Hasta el 2026-11-04 se sacaba con una
    regex de desplegar-secretos.sh, que desde el 2026-10-09 ya no tiene la tabla
    escrita (la deriva de ops/lib/registro.py): salia VACIA y la comprobacion de
    «rancio» perdia los nombres exactos. Lo encontro la bóveda v1 (encargo 8)."""
    return {n: {e["unidad"].removesuffix(".service")}
            for n, e in registro.despliegues().items() if e["unidad"]}


def rutas_por_ct() -> dict:
    """CT -> ruta del .env, del registro (la misma fuente que el deployer). El
    servicio principal de cada CT gana al secundario. Antes, una regex sobre
    desplegar-secretos.sh que salia vacia (ver _unidades_del_deployer): un
    destino sin `fichero` quedaba sin ruta y daba n/d."""
    rutas = {}
    for n, e in sorted(registro.despliegues().items(), key=lambda x: x[1]["secundario"]):
        rutas.setdefault(str(e["ct"]), e["env"])
        # 0.8.11: y la de cada programa, (CT, programa). Desde la 0.8.7 un CT tiene varios .env: con solo la del
        # principal, una variable de un secundario que el proceso no tiene en su entorno salía n/d.
        rutas[(str(e["ct"]), n)] = e["env"]
    return rutas


def _ruta(rutas: dict, ct, servicio: str, fichero):
    """El fichero donde buscar una variable: el del destino, el de su programa, o el del principal del CT."""
    return fichero or rutas.get((str(ct), servicio)) or rutas.get(str(ct))


def vault_actual() -> tuple[dict, bool]:
    """Los DOS ficheros del vault, no solo services.

    Antes solo se descifraba services.sops.env, asi que los 22 secretos de
    infrastructure —todas las claves TLS y SSH privadas, el par JWT, las
    credenciales del runner, los hashes de AdGuard y Traefik— eran INVISIBLES
    para este verificador. No salian como fallo: no salian.

    Si falta la clave 'infra', los destinos de infraestructura quedan sin
    comprobar y la ejecución debe bloquearse: nunca se debe presentar como
    una verificación completa.
    """
    r = subprocess.run(["sops", "-d", str(_datos.datos().servicios)],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        sys.exit("No se pudo descifrar el vault.")
    d = {}
    for l in r.stdout.splitlines():
        if "=" in l and not l.startswith("#"):
            k, v = l.split("=", 1)
            d[k.strip()] = v.rstrip("\n")

    r2 = subprocess.run(["sops", "-d", str(_datos.datos().infra)],
                        capture_output=True, text=True, timeout=30)
    infra_disponible = r2.returncode == 0
    if infra_disponible:
        try:
            contenido = yaml.safe_load(r2.stdout) or {}
            if not isinstance(contenido, dict):
                infra_disponible = False
            else:
                for k, v in contenido.items():
                    if k != "sops" and isinstance(v, str):
                        d[k] = v
        except yaml.YAMLError:
            infra_disponible = False
    return d, infra_disponible


def valor_para(vault: dict, nombre: str, ruta: str):
    """El valor del vault que corresponde a ESTE fichero.

    Un secreto puede tener varios ficheros y guardarse en subclaves nombradas
    por el fichero: `.runner` -> ci_runner_credenciales__runner.
    """
    for cand in (nombre.upper(), nombre):
        if cand in vault:
            return vault[cand]
    base = ruta.rsplit("/", 1)[-1].lstrip(".")
    for cand in (f"{nombre}__{base}", f"{nombre}__{base}".upper()):
        if cand in vault:
            return vault[cand]
    return None


def clave_para(tiene, nombre: str, ruta: str):
    """Como valor_para, pero devuelve el NOMBRE de la clave: vale para las dos fuentes."""
    base = ruta.rsplit("/", 1)[-1].lstrip(".")
    for cand in (nombre.upper(), nombre, f"{nombre}__{base}", f"{nombre}__{base}".upper()):
        if tiene(cand):
            return cand
    return None


def _con_plantilla(plantilla, valor):
    return plantilla.replace("{}", valor) if plantilla else valor


class PorValor:
    """Compara con el valor del vault: necesita la clave age."""
    modo = "por valor"

    def __init__(self, vault: dict):
        self.vault = vault

    def tiene(self, clave):
        return clave in self.vault

    def muestra(self, clave, plantilla=None):
        return h(_con_plantilla(plantilla, self.vault[clave]))

    def coincide(self, clave, vivo: str, plantilla=None, tolerante=True) -> bool:
        esp = _con_plantilla(plantilla, self.vault[clave])
        if not tolerante:
            return h(vivo) == h(esp)
        # Tolerancia de FORMATO, no de valor: el vault guarda los PEM con «\n»
        # de dos caracteres y unos ficheros llevan salto final y otros no.
        formas = {esp, esp.replace("\\r\\n", "\n").replace("\\n", "\n"), esp.replace("\n", "\\n")}
        formas |= {f[:-1] if f.endswith("\n") else f + "\n" for f in set(formas)}
        # 0.8.11: el salto final también puede venir escapado (dos caracteres): los PEM del .env del CT 121.
        formas |= {f + "\\n" for f in set(formas) if not f.endswith("\\n")}
        return h(vivo) in {h(f) for f in formas}


class PorHuella:
    """Compara con vault/huellas.json, sin la clave (2026-11-04, F0 de la bóveda,
    D10 opción 3). La huella guardada es HMAC del valor sin salto final; aquí se
    normaliza el valor VIVO hacia esa forma, con las mismas tolerancias de
    formato que PorValor."""
    modo = "por huella HMAC, sin clave"

    def __init__(self, ind):
        self.ind = ind

    def tiene(self, clave):
        return clave in self.ind.secretos

    def muestra(self, clave, plantilla=None):
        return "hmac:" + self.ind.secretos[clave]["huella"][:10]

    def coincide(self, clave, vivo: str, plantilla=None, tolerante=True) -> bool:
        if plantilla:
            pre, _, post = plantilla.partition("{}")
            if not (vivo.startswith(pre) and vivo.endswith(post) and len(vivo) >= len(pre) + len(post)):
                return False
            vivo = vivo[len(pre):len(vivo) - len(post)]
        base = vivo.rstrip("\n")
        cands = {base}
        if tolerante:
            base = base[:-2] if base.endswith("\\n") else base      # 0.8.11: el salto final escapado
            cands.add(base)
            cands |= {base.replace("\r\n", "\\r\\n").replace("\n", "\\n"), base.replace("\n", "\\n"),
                      base.replace("\\r\\n", "\n").replace("\\n", "\n")}
        guardada = self.ind.secretos[clave]["huella"]
        return any(huellas_lib.hp(c, self.ind.pimienta) == guardada for c in cands)


def fuente(forzar_huellas=False):
    """-> (fuente, infra_disponible). Con la clave, por valor; sin ella, por huella.

    Sin clave y sin huellas utilizables no hay veredicto posible: se para, no
    se da nada por bueno. Unas huellas de otra versión del vault darían
    DISTINTO en todo lo rotado desde entonces: también se para."""
    if not forzar_huellas:
        r = subprocess.run(["sops", "-d", str(_datos.datos().servicios)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            vault, infra = vault_actual()
            return PorValor(vault), infra
    ind = huellas_lib.cargar_huellas()
    if not ind.util or any("otra versión de services" in p for p in ind.problemas):
        sys.exit("Sin la clave del vault y sin huellas al día: " + "; ".join(ind.problemas))
    for p in ind.problemas:
        print(f"  {AMAR}{p}{FIN}")
    infra = not any("infrastructure" in p for p in ind.problemas)
    return PorHuella(ind), infra


CON_LECTOR = ("yaml", "yaml_lista", "postfix_sasl", "postgres_fila")

SCRIPT = r'''
export LC_ALL=C
echo "###ENV"
# El valor va en base64 A PROPOSITO. Antes se emitia en claro, una variable por
# linea, y un valor CON SALTOS REALES —los PEM del dashboard— llegaba cortado
# por la primera linea: el verificador comparaba 27 caracteres contra una clave
# entera y cantaba DISTINTO sobre una produccion correcta. Un protocolo de
# lineas no puede transportar valores multilinea.
if command -v docker >/dev/null 2>&1; then
  for c in $(docker ps --format '{{.Names}}'); do
    docker inspect "$c" --format '{{json .Config.Env}}' 2>/dev/null \
      | python3 -c '
import base64, json, sys
cont = sys.argv[1]
# En JSON cada variable llega entera. Compose apunta solo el nombre, sin «=», de las que declara y nadie define;
# leyendo por lineas, ese nombre se pegaba al valor anterior y salia DISTINTO.
for e in json.load(sys.stdin) or []:
    k, igual, v = e.partition("=")
    if k and igual:
        print("%s\t%s\t%s" % (cont, k, base64.b64encode(v.encode()).decode()))
' "$c" 2>/dev/null
  done
fi
echo "###FRESCURA"
# Para cada contenedor: cuando arranco, y cuando se toco por ultima vez el
# fichero de entorno que declara. Si el fichero es MAS NUEVO que el arranque,
# el proceso esta corriendo con lo viejo.
if command -v docker >/dev/null 2>&1; then
  for c in $(docker ps --format '{{.Names}}'); do
    arranque=$(docker inspect "$c" --format '{{.State.StartedAt}}' 2>/dev/null)
    printf '%s\t%s\n' "$c" "$arranque"
  done
fi
echo "###UNIDADES"
if command -v systemctl >/dev/null 2>&1; then
  systemctl list-units --type=service --state=running --no-legend --plain 2>/dev/null \
    | sed 's/ .*//' | while read -r u; do
      case "$u" in *.service) ;; *) continue;; esac
      ts=$(systemctl show -p ActiveEnterTimestamp --value "$u" 2>/dev/null)
      printf '%s\t%s\n' "$u" "$ts"
    done
fi
echo "###FICHEROS"
for f in "$@"; do
  [ -r "$f" ] && printf '%s\t%s\n' "$f" "$(stat -c %Y "$f")"
done
'''


def _orden_destino(x):
    """Los guests van por numero; los nodos (nodo1, nodo2, copias) despues, alfabeticos.

    POR QUE: hasta el 2026-08-25 todos los destinos eran CTs o VMs y bastaba
    `key=int`. Al declarar los tres /etc/postfix/sasl_passwd de smtp_password,
    `int('nodo1')` reventaba la rotacion entera antes de tocar nada.
    """
    s = str(x)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)



def es_maquina(destino) -> bool:
    """Un destino que no es un número de guest es una máquina: un nodo, un host o una de `topologia.maquinas`.
    Antes era una lista fija con los nodos de una instalación concreta; ahora lo dice la topología de los datos."""
    return not str(destino).isdigit()


def _llevar(maquina: str, orden: str) -> list:
    """El argv de ssh (o local) que lleva `orden` a `maquina`, con las mismas reglas que el conector: usuario y
    puerto de `topologia.maquinas`, o sin ssh si es `local`. Sin datos legibles, ssh al nombre, como siempre."""
    from ...conectores.proxmox import ProxmoxSsh
    from .. import datos as _datos
    try:
        topo = _datos.datos().topologia
    except _datos.ErrorDatos:
        topo = _datos.Topologia()
    return ProxmoxSsh(topo)._llevar(maquina, orden)


def remoto_guest_o_nodo(guest, script: str) -> str:
    """Como remoto(), pero alcanza tambien a los nodos.

    smtp_password tiene tres destinos en /etc/postfix/sasl_passwd de nodo1, nodo2 y
    copias. Sin esto quedaban fuera de toda comprobacion.
    """
    g = str(guest)
    if es_maquina(g):
        argv = _llevar(g, "sh -s")
    else:
        argv = _llevar(entorno.nodo_de(g), f"pct exec {g} -- sh -s")
    try:
        r = subprocess.run(argv, input=script, capture_output=True, text=True, timeout=120)
        return r.stdout
    except Exception:
        return ""


def _ficheros_por_orden(guest, entradas) -> str:
    """Los ficheros sueltos de un guest por `leer`/`leer_dentro`, con los marcadores del guion de siempre."""
    partes = []
    for _n, ruta, dentro, _sec in entradas:
        texto = leer_por_orden(guest, ruta, dentro)
        partes.append(f"##F:{ruta}\n" + ("##NOEXISTE\n" if texto is None else texto + "\n"))
    return "".join(partes)


FORMATOS_DE_CLAVE = ("wireguard", "wireguard_par", "authorized_keys")


def autorizadas_de(guest, usuario: str):
    """Las líneas «tipo blob boveda:x» de authorized_keys de `usuario` en `guest`, o None si no contesta."""
    from ...conectores import operaciones as _op
    from ...conectores import orden_forzada as of
    po = por_orden(guest)
    if po:
        t, lugar = po
        if not str(guest).isdigit():
            lugar = t.lugar_maquina(str(guest))
        try:
            return t.autorizadas(lugar, usuario)
        except _op.NoExiste:
            return []
        except _op.ErrorOrden:
            return None
    salida = remoto_guest_o_nodo(guest, f"sh -c {comillas(of.GUION_AUTORIZAR)} _ {comillas(usuario)} - leer\n")
    return None if salida is None else [l for l in salida.splitlines() if l.strip()]


def leer_fichero_de(guest, ruta: str):
    """El texto de un fichero del guest (por las operaciones o por el camino de siempre), o None si no está."""
    if por_orden(guest):
        return leer_por_orden(guest, ruta)
    salida = remoto_guest_o_nodo(guest, f"cat {comillas(ruta)} 2>/dev/null || echo '##NOEXISTE'\n")
    if not salida or salida.strip() == "##NOEXISTE":
        return None
    return salida


def comprobar_claves(entradas, vault, solo=None) -> tuple:
    """0.7.3: los destinos de una clave que no son su fichero entero. La privada de WireGuard (`wireguard`) se compara
    con el vault como cualquier valor. Lo PÚBLICO (`wireguard_par`, `authorized_keys`) se compara con la `publica`
    del mapa: no hace falta descifrar nada, y una pública distinta de la del mapa es una clave que no es la del vault
    (el mapa la apunta al dar de alta y al rotar). En authorized_keys tiene que haber UNA línea de ese secreto: dos
    son una rotación a medias. -> (ok, distintos, no existen)."""
    from ..escritores import formatos as F
    ok = mal = falta = 0
    print(f"\n{'─'*72}\n  Claves (WireGuard y authorized_keys)\n{'─'*72}")
    for n, e, d, _sec in sorted(entradas, key=lambda x: (str(x[2].get("ct")), x[0])):
        guest, fmt, ruta = str(d["ct"]), d["formato"], d["fichero"]
        if solo and guest != solo:
            continue
        donde = f"authorized_keys de {ruta}" if fmt == "authorized_keys" else ruta
        publica = " ".join(str(e.get("publica") or "").split()[:2])
        if fmt == "authorized_keys":
            lineas = autorizadas_de(guest, ruta)
            if lineas is None:
                print(f"    {AMAR}SIN RESPUESTA{FIN} {n:22} {GRIS}{guest} · {donde}{FIN}")
                falta += 1
                continue
            tiene = [" ".join(l.split()[:2]) for l in lineas if l.split()[-1:] == [f"boveda:{n}"]]
            if not tiene:
                print(f"    {ROJO}NO EXISTE{FIN} {n:26} {GRIS}{guest} · {donde}{FIN}")
                falta += 1
            elif tiene == [publica]:
                print(f"    {VERDE}OK       {FIN} {n:26} {h(publica)}  {GRIS}{guest} · {donde}{FIN}")
                ok += 1
            else:
                cuantas = f"{len(tiene)} líneas (¿rotación a medias?)" if len(tiene) > 1 else f"fichero={h(tiene[0])}"
                print(f"    {ROJO}DISTINTO {FIN} {n:26} {cuantas} mapa={h(publica)}  {GRIS}{guest} · {donde}{FIN}")
                mal += 1
            continue
        texto = leer_fichero_de(guest, ruta)
        valor = F.valor_en(fmt, texto, d.get("clave"), None) if texto is not None else None
        if valor is None:
            print(f"    {ROJO}NO EXISTE{FIN} {n:26} {GRIS}{guest} · {donde}{FIN}")
            falta += 1
            continue
        if fmt == "wireguard":
            clave = clave_para(vault.tiene, n, ruta)
            bien = clave is not None and vault.coincide(clave, valor)
            muestra = vault.muestra(clave) if clave is not None else "falta en el vault"
        else:
            bien, muestra = valor == publica, h(publica)
        if bien:
            print(f"    {VERDE}OK       {FIN} {n:26} {h(valor)}  {GRIS}{guest} · {donde}{FIN}")
            ok += 1
        else:
            print(f"    {ROJO}DISTINTO {FIN} {n:26} fichero={h(valor)} esperado={muestra}  {GRIS}{guest} · {donde}{FIN}")
            mal += 1
    return ok, mal, falta


def comprobar_ficheros(mapa, vault, infra_disponible=True, solo=None, secreto=None) -> tuple:
    """Destinos que son un FICHERO SUELTO, no una variable de .env. -> (¿todo bien?, cuántos se han comparado).

    POR QUE EXISTE: main() exigia `d.get("var")` y se saltaba en SILENCIO todo
    destino sin variable. Eran 18: claves TLS privadas, las dos SSH del CT 117,
    las credenciales del runner de CI, el hash de Traefik, el bcrypt de AdGuard,
    las cookies de Instagram y los tres sasl_passwd de postfix.

    Lo destapo pbs_api_token el 2026-08-26: el vault decia b0c7b4d1aa y el
    fichero de produccion tenia 111f6ab555 desde el 2 de agosto. Cuatro semanas
    divergentes, y esta herramienta imprimiendo "57/57 · todo coincide" cada dia.

    Un verificador que no mira 18 de 75 destinos no da un 57/57: da un 57 de lo
    que mira.

    LO QUE NO SE PUEDE MIRAR SE DICE, NO SE DA POR ROTO (2026-09-12). El
    destino `smtp_password` del CT 128 se dio de alta el 2026-09-08 con
    `fichero: "config.php (clave mail_smtppassword)"` — que no es una ruta,
    es una frase— y `escritura: manual_occ`, porque el valor vive dentro del
    volumen `nextcloud_html` y se escribe con `occ`, no copiando un fichero.
    Esta funcion no conocia la clave `escritura`: intentaba `cat` de un
    fichero llamado literalmente asi, recibia ##NOEXISTE, lo contaba en
    `falta` y devolvia 1. Tres dias de `vault-deriva` critico sin una sola
    deriva de secreto detras.

    Un destino que este sistema no sabe escribir tampoco sabe comprobarlo.
    Se enumera aparte, con su nota, y NO cuenta ni como OK ni como roto —
    la misma razon por la que BLOQUEADO existe: afirmar «coincide» sobre lo
    que no se ha leido es la regla 23 al reves.
    """
    porguest = {}
    manuales = []
    sin_comprobador = []
    de_clave = []             # 0.7.3: wireguard, wireguard_par y authorized_keys (ver comprobar_claves)
    for sec in ("services", "infrastructure"):
        for n, e in (mapa.get(sec) or {}).items():
            if not isinstance(e, dict):
                continue
            if secreto and n != secreto:
                continue
            for d in (e.get("destinos") or []):
                if not (isinstance(d, dict) and d.get("ct") and d.get("fichero")):
                    continue
                if d.get("var"):
                    continue          # eso ya lo mira main()
                # SOLO los ficheros cuyo contenido ENTERO es la credencial.
                # Los que llevan `formato` se PARCHEAN: en un sasl_passwd de
                # postfix la linea es "[servidor]:587 usuario:contrasena" y el
                # vault guarda solo la contrasena. Compararlos enteros da
                # DISTINTO siempre — falso positivo que dio en los tres nodos
                # a la vez la primera vez que se ejecuto esto.
                # Los formatos del lector (yaml, postfix_sasl…) ya los recoge main()
                # convertidos en destino con variable: aquí se saltan a propósito.
                if d.get("formato") in CON_LECTOR:
                    continue
                if d.get("formato") in FORMATOS_DE_CLAVE:
                    de_clave.append((n, e, d, sec))
                    continue
                # Cualquier otro formato sin variable (php, env_ml, env_linea…) NO se puede
                # leer con este código. Antes se saltaba en silencio: un destino que nadie
                # mira no es un destino que coincide (regla 23).
                if d.get("formato") not in (None, "fichero", "pem", "clave_ssh"):
                    sin_comprobador.append((n, str(d["ct"]), d["fichero"], d["formato"], sec))
                    continue
                # Escritura fuera de banda: el `fichero` es una descripcion,
                # no una ruta que `cat` pueda abrir. Ver el docstring.
                if d.get("escritura"):
                    manuales.append((n, str(d["ct"]), d["fichero"],
                                     d["escritura"], d.get("nota", "")))
                    continue
                porguest.setdefault(str(d["ct"]), []).append(
                    (n, d["fichero"], d.get("dentro"), sec))

    print(f"\n{'─'*72}\n  Destinos que son un fichero suelto\n{'─'*72}")
    ok = mal = falta = sinclave = 0
    no_comprobados = 0
    for n, ct, desc, fmt, _ in sorted(sin_comprobador):
        if solo and ct != solo:
            continue
        no_comprobados += 1
        print(f"    {GRIS}n/d    {FIN} {n:<26} formato '{fmt}' sin comprobador  {GRIS}ct {ct} · {desc}{FIN}")
    infra_en_alcance = any(
        sec == "infrastructure" and (not solo or guest == solo)
        for guest, entradas in porguest.items()
        for _, _, _, sec in entradas
    )
    if not infra_disponible and infra_en_alcance:
        print(f"  {AMAR}BLOQUEADO: no se pudo descifrar infrastructure.sops.yaml; falta la clave 'infra'.{FIN}")
    for guest in sorted(porguest, key=_orden_destino):
        if solo and guest != solo:
            continue
        entradas = porguest[guest]
        # Se leen todos los ficheros de ese guest en una sola conexion.
        lineas = []
        for _, ruta, dentro, _ in entradas:
            leer = (f"docker exec {comillas(dentro)} cat {comillas(ruta)} 2>/dev/null" if dentro
                    else f"cat {comillas(ruta)} 2>/dev/null")
            # El `echo ""` del final NO es adorno: estos ficheros no terminan
            # en salto de linea, asi que sin el, el marcador del siguiente se
            # pegaba a la ultima linea del anterior —"}##F:/home/..."— y
            # startswith no lo reconocia. Los ficheros posteriores quedaban sin
            # contenido y se informaban como INEXISTENTES existiendo.
            # El salto añadido se descarta luego, igual que el de un editor.
            # printf con la ruta entre comillas: un echo con "…{ruta}…" la expandía el shell.
            lineas.append(f"printf '%s\\n' {comillas('##F:' + ruta)}; {leer} || echo \"##NOEXISTE\"; echo \"\"")
        if por_orden(guest):
            salida = _ficheros_por_orden(guest, entradas)
        else:
            salida = remoto_guest_o_nodo(guest, "\n".join(lineas) + "\n")
        if not salida:
            print(f"    {AMAR}SIN RESPUESTA{FIN} no se pudo leer el guest {guest}")
            falta += len(entradas)
            continue

        contenidos, actual, buf = {}, None, []
        for l in salida.splitlines():
            if l.startswith("##F:"):
                if actual is not None:
                    contenidos[actual] = "\n".join(buf)
                actual, buf = l[4:], []
            else:
                buf.append(l)
        if actual is not None:
            contenidos[actual] = "\n".join(buf)

        print(f"\n  {GRIS}── {guest}{FIN}")
        for nombre, ruta, dentro, sec in entradas:
            clave = clave_para(vault.tiene, nombre, ruta)
            crudo = contenidos.get(ruta, "")
            if crudo.strip() == "##NOEXISTE" or not crudo.strip():
                print(f"    {ROJO}NO EXISTE{FIN} {nombre:26} {GRIS}{ruta}{FIN}")
                falta += 1
                continue
            if clave is None:
                if sec == "infrastructure" and not infra_disponible:
                    # Sin la clave 'infra' no se puede afirmar que el destino
                    # coincide. Se informa como bloqueo, no como éxito.
                    print(f"    {AMAR}BLOQUEADO {FIN} {nombre:24} falta clave 'infra'  {ruta}")
                    sinclave += 1
                else:
                    # Con ambos vaults disponibles, un valor ausente es una
                    # captura incompleta o un nombre mal mapeado, no un bloqueo.
                    print(f"    {ROJO}NO CAPTURADO{FIN} {nombre:22} falta en el vault  {ruta}")
                    falta += 1
                continue
            # COMPARACION TOLERANTE, y cada tolerancia viene de un caso real:
            #
            #  · el salto final. Unos ficheros lo llevan y otros no, y el vault
            #    guarda el valor sin el. Exigir uno de los dos daba falsos
            #    DISTINTO en las cookies de Instagram (que SI lo llevan) y en el
            #    token de PBS (que tambien).
            #  · el \n escapado. El vault guarda los PEM con "\\n" literal de dos
            #    caracteres; el mapa ya lo documenta para el par JWT del CT 121.
            #    Sin desescapar, toda clave privada sale DISTINTA.
            #
            # Se aceptan si CUALQUIER par coincide. Es tolerancia de formato, no
            # de valor: dos contenidos distintos siguen sin coincidir.
            # (las tolerancias viven en PorValor/PorHuella.coincide)
            if vault.coincide(clave, crudo):
                print(f"    {VERDE}OK       {FIN} {nombre:26} {h(crudo)}  {GRIS}{ruta}{FIN}")
                ok += 1
            else:
                print(f"    {ROJO}DISTINTO {FIN} {nombre:26} fichero={h(crudo)} vault={vault.muestra(clave)}")
                print(f"              {GRIS}{ruta}{FIN}")
                mal += 1

    if de_clave:
        c_ok, c_mal, c_falta = comprobar_claves(de_clave, vault, solo)
        ok, mal, falta = ok + c_ok, mal + c_mal, falta + c_falta

    if manuales and not solo:
        print(f"\n{'─'*72}\n  Destinos de escritura manual — este sistema no los comprueba\n{'─'*72}")
        for nombre, ct, desc, modo, nota in sorted(manuales):
            print(f"    {AMAR}MANUAL   {FIN} {nombre:26} {GRIS}ct {ct} · {modo}{FIN}")
            print(f"              {GRIS}{desc}{FIN}")
            if nota:
                print(f"              {GRIS}{' '.join(nota.split())}{FIN}")

    print(f"\n  ficheros: {ok} coinciden · {mal} DISTINTOS · {falta} no existen · "
          f"{sinclave} sin clave para comprobar · "
          f"{len(manuales) if not solo else 0} de escritura manual, sin comprobar")
    if no_comprobados:
        print(f"  ficheros sin comprobador (formato que este código no sabe leer): {no_comprobados}")
    # NO COMPROBADO no es lo mismo que DIVERGENTE, y meterlos en el mismo saco
    # tiene una consecuencia concreta: la clave 'infra' NO VIVE EN NINGUNA
    # MAQUINA por diseño, asi que el temporizador diario nunca la tiene. Hacer
    # que eso devuelva no-cero deja el check de Healthchecks en rojo TODOS LOS
    # DIAS, para siempre, por una condicion que es la normal.
    #
    # Ya paso con financial-council-refresh y esta escrito en su propia nota:
    # dos criticos permanentes hacen que "critico" deje de significar "actua
    # ahora". Una alarma que no se puede apagar no es una alarma.
    #
    # Se falla solo por lo que SI se ha comprobado y esta mal. Lo que no se ha
    # podido mirar se dice, con todas las letras, en el resumen.
    return mal == 0 and falta == 0, ok + mal


def _vivo_por_orden(po, ct, entradas, rutas_ct) -> str:
    """`vivo` del guest, en el formato del bloque ###ENV del guion de siempre (contenedor, variable, base64). Las
    unidades y ficheros que trae se guardan para RANCIO. "" si no contesta."""
    from ...conectores import operaciones as _op
    t, lugar = po
    variables = {var for _n, var, *_ in entradas if isinstance(var, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var)}
    unidades, ficheros = set(), set()
    for _n, _var, _pl, fich, serv, _fmt, _sec in entradas:
        if serv:
            unidades |= {serv, *_unidades_del_deployer().get(serv, ())}
        if _ruta(rutas_ct, ct, serv, fich):
            ficheros.add(_ruta(rutas_ct, ct, serv, fich))
    if not variables:
        variables = {"PATH"}                 # nada que mirar en el entorno: aun así, unidades y ficheros
    if lugar.objetivo == _op.CERROJO_NODO:
        # 0.8.12: el nodo mismo no tiene procesos que mirar por aquí (la orden forzada rechaza `vivo` en el nodo:
        # «esa operación solo va a un CT»), y sus destinos son ficheros (el sasl_passwd de postfix): se leen con
        # `leer`. Antes la respuesta vacía se contaba como SIN RESPUESTA (n5 y ser6 en Diagnóstico).
        d = {"contenedores": [], "unidades": {}, "ficheros": {}}
    else:
        try:
            d = t.vivo(lugar, variables, sorted(unidades), sorted(ficheros))
        except _op.ErrorOrden:
            return ""
    _VIVO[str(ct)] = d
    lineas = ["###ENV"]
    for c in d["contenedores"]:
        for k, v in sorted(c["entorno"].items()):
            lineas.append(f"{c['nombre']}\t{k}\t{base64.b64encode(v.encode()).decode()}")
    return "\n".join(lineas) + "\n"


def main() -> int:
    solo = None
    if "--ct" in sys.argv:
        solo = sys.argv[sys.argv.index("--ct") + 1]
    secreto = None
    if "--secreto" in sys.argv:
        secreto = sys.argv[sys.argv.index("--secreto") + 1]

    mapa = yaml.safe_load(_datos.datos().mapa.read_text())
    vault, infra_disponible = fuente("--por-huellas" in sys.argv)
    print(f"  {GRIS}comparando {vault.modo}{FIN}")

    # secreto -> [(ct, var)]
    destinos = {}
    for sec in ("services", "infrastructure"):
        for n, e in (mapa.get(sec) or {}).items():
            if secreto and n != secreto:
                continue
            for d in (e.get("destinos") or []):
                # Antes se exigia `var`. Los destinos con `formato` y sin
                # variable —el bcrypt de AdGuard, el apr1 de Traefik, los tres
                # sasl_passwd— no entraban ni aqui ni en comprobar_ficheros:
                # eran INVISIBLES. Se rotaban y nada los vigilaba.
                if isinstance(d, dict) and d.get("ct") and not d.get("var") \
                        and d.get("fichero") \
                        and d.get("formato") in CON_LECTOR:
                    d = dict(d, var=d.get("clave") or d.get("formato"))
                if isinstance(d, dict) and d.get("ct") and d.get("var"):
                    # La plantilla importa: el vault guarda la CONTRASEÑA y el
                    # proceso tiene la URL entera. Comparar una contra otra da
                    # siempre DISTINTO — falso positivo que me comi al probar.
                    destinos.setdefault(str(d["ct"]), []).append(
                        (n, d["var"], d.get("plantilla"), d.get("fichero"),
                         d.get("servicio", ""), d.get("formato"),
                         d.get("seccion")))

    # 0.16.1: recién cambiado un valor, el proceso de un servicio que reinicia su dueño tiene que seguir con el anterior. De
    # él solo se mira que el fichero tenga el nuevo. Sin la opción (la pasada de cada día), sí sale DISTINTO o RANCIO.
    suyos = registro.reinicia_el_dueno() if RECIEN in sys.argv else set()
    esperan = set()

    # rutas de .env por CT, del registro, para no mantener otra lista
    rutas_ct = rutas_por_ct()

    print(f"\n{'═'*72}\n  El proceso vivo, ¿usa lo que dice el vault?\n{'═'*72}")
    total = ok = mal = viejo = sin = no_responde = 0

    for ct in sorted(destinos, key=_orden_destino):
        if solo and ct != solo:
            continue
        po = por_orden(ct)
        if po:
            salida = _vivo_por_orden(po, ct, destinos[ct], rutas_ct)
        else:
            salida = remoto(ct, SCRIPT)
        if not salida:
            # Contarlo. Antes se imprimia el aviso y se seguia, asi que el
            # veredicto final podia decir "todo coincide" con tres maquinas sin
            # contestar. No haber podido mirar no es haber mirado y estar bien.
            cuantos = len(destinos[ct])
            sin += cuantos
            no_responde += cuantos
            total += cuantos
            print(f"  {ROJO}{ct}: SIN RESPUESTA{FIN} — {cuantos} destino(s) sin comprobar")
            continue

        bloques, actual = {}, None
        for linea in salida.splitlines():
            if linea.startswith("###"):
                actual = linea[3:]; bloques[actual] = []
            elif actual:
                bloques[actual].append(linea)

        # entorno cargado por cada contenedor
        vivo = {}
        for l in bloques.get("ENV", []):
            trozos = l.split("\t")
            if len(trozos) != 3:
                continue
            cont, k, b64 = trozos
            try:
                v = base64.b64decode(b64).decode("utf-8", "replace")
            except Exception:
                continue
            vivo.setdefault(k.strip(), []).append((cont, v))

        print(f"\n  {GRIS}── CT{ct}{FIN}")
        for nombre, var, plantilla, fich, serv, fmt, seccion in sorted(
                destinos[ct], key=lambda x: (x[0], x[1])):
            # Antes: vault.get(nombre.upper()) y un `continue` mudo si no
            # estaba. Los secretos de infrastructure se guardan en MINUSCULAS,
            # asi que los PEM del dashboard usados como variable de .env no se
            # contaban NI SIQUIERA como "no aplicable": desaparecian del
            # recuento sin dejar rastro. Un total que no incluye lo que no supo
            # mirar es un total que miente.
            clave = next((c for c in (nombre.upper(), nombre, nombre.lower())
                          if vault.tiene(c)), None)
            if clave is None:
                total += 1
                sin += 1
                print(f"    {GRIS}n/d    {FIN} {var:<26} "
                      f"'{nombre}' no está en el vault (¿falta la clave 'infra'?)")
                continue
            total += 1
            if (ct, serv) in suyos and fmt in (None, "env_ml"):
                ruta = _ruta(rutas_ct, ct, serv, fich)
                real = leer_var_fichero(ct, ruta, var)
                if real is not None and not vault.coincide(clave, real, plantilla, tolerante=fmt == "env_ml"):
                    mal += 1
                    print(f"    {ROJO}DISTINTO{FIN} {var:<26} el fichero {ruta} tiene otro valor")
                    continue
                sin += 1
                esperan.add(f"{serv}@CT{ct}")
                que = "escrito" if real is not None else "no se ha podido leer el fichero"
                print(f"    {AMAR}PENDIENTE{FIN} {var:<26} {que}; {serv} lo usará cuando lo reinicies")
                continue
            apar = vivo.get(var)
            if not apar:
                # No esta en el entorno del contenedor. Muchos servicios leen su
                # .env en tiempo de ejecucion en vez de recibirlo como variable;
                # para esos, la verdad esta en el fichero, no en docker inspect.
                ruta = _ruta(rutas_ct, ct, serv, fich)
                if ruta:
                    real = leer_var_fichero(ct, ruta, var)
                    if real is not None:
                        total_f = h(real)
                        # 0.8.11: un PEM en un .env (formato env_ml) va con los saltos escapados y el vault lo guarda
                        # con saltos de verdad: es el mismo valor. Antes salía DISTINTO (los JWT del CT 121).
                        if vault.coincide(clave, real, plantilla, tolerante=fmt == "env_ml"):
                            # EL FICHERO ESTA BIEN. ¿Y EL PROCESO?
                            # Comprobar el fichero NO demuestra que el proceso
                            # lo haya releido. El 2026-08-23, tras rotar
                            # SCRAPER_TOKEN, el .env de miapp-scraper tenia
                            # el valor nuevo y el proceso llevaba doce horas
                            # corriendo con el viejo: esta comprobacion daba OK
                            # sobre una comunicacion rota.
                            rancio = proceso_mas_viejo_que(ct, ruta, serv)
                            if rancio:
                                mal += 1
                                print(f"    {ROJO}RANCIO {FIN} {var:<26} el fichero está bien, pero {rancio}")
                                print(f"             {GRIS}arrancó ANTES del último cambio: sigue con el valor viejo{FIN}")
                                continue
                            ok += 1
                            print(f"    {VERDE}OK     {FIN} {var:<26} {total_f}  {GRIS}(en {ruta}){FIN}")
                        else:
                            mal += 1
                            print(f"    {ROJO}DISTINTO{FIN} {var:<26} el fichero {ruta} tiene otro valor")
                        continue
                # Antes de rendirse: el destino declara COMO se guarda. Un
                # `formato: yaml` con seccion no esta ni en el entorno ni en un
                # .env, y salia n/d — "no aplicable" — cuando en realidad si es
                # comprobable y nadie lo comprobaba. Los dos token_value de
                # pve.yml llevaban asi desde que se declararon.
                leido = valor_por_formato(ct, fmt, fich, var, seccion)
                if leido is not None:
                    if vault.coincide(clave, leido, plantilla, tolerante=False):
                        ok += 1
                        print(f"    {VERDE}OK     {FIN} {var:<26} {vault.muestra(clave, plantilla)}  "
                              f"{GRIS}({fmt} en {fich}"
                              f"{', seccion ' + seccion if seccion else ''}){FIN}")
                    else:
                        mal += 1
                        print(f"    {ROJO}DISTINTO{FIN} {var:<26} "
                              f"{fmt} en {fich} tiene otro valor")
                    continue
                sin += 1
                razon = (f"formato '{fmt}' sin comprobador" if fmt
                         else "ni en el entorno ni en un fichero conocido")
                print(f"    {GRIS}n/d    {FIN} {var:<26} {razon}")
                continue
            # El mapa declara `normalizar: desescapar \n` para los PEM: el .env
            # guarda los saltos como dos caracteres y el vault los guarda de
            # verdad. Ese campo estaba declarado y NADIE lo leia, asi que el
            # unico veredicto posible era DISTINTO. Se aceptan las dos formas,
            # con y sin salto final.
            malos = [c for c, v in apar if not vault.coincide(clave, v, plantilla)]
            if malos:
                mal += 1
                print(f"    {ROJO}DISTINTO{FIN} {var:<26} el proceso tiene otro valor  ({', '.join(malos)})")
            else:
                ok += 1
                print(f"    {VERDE}OK     {FIN} {var:<26} {vault.muestra(clave, plantilla)}")

    print(f"\n{'─'*72}")
    print(f"  variables de .env: coinciden {ok} · DISTINTOS {mal} · no aplicables {sin}  (de {total})")

    # Los destinos que son un fichero suelto se comprueban aparte. Antes ni se
    # miraban, y el resumen decia "todo coincide" sin haber tocado 18 de 75.
    ficheros_ok, ficheros_comparados = comprobar_ficheros(mapa, vault, infra_disponible, solo, secreto)

    print(f"\n{'─'*72}")
    # SIN RESPUESTA no es «no aplicable». Hasta el 2026-11-14 se sumaba ahí y el
    # veredicto no lo miraba: con un CT caído y solo variables de .env, decía
    # «Todo coincide» y salía con 0, y vault-deriva lo daba por bueno cada día.
    # Lo encontró el traslado del motor al paquete (paso 3a).
    if mal or not ficheros_ok or no_responde:
        if no_responde:
            print(f"  {ROJO}{no_responde} variable(s) de .env SIN COMPROBAR: su guest no respondió.")
            print(f"  No haber podido mirar no es haber mirado y estar bien.{FIN}")
        if mal:
            print(f"  {ROJO}Un valor DISTINTO en un .env significa que el proceso corre con lo viejo.")
            print(f"  Recrea el contenedor: docker compose up -d (no `restart`).{FIN}")
        if not ficheros_ok:
            print(f"  {ROJO}Un fichero DISTINTO significa que la rotacion no llego a su destino.")
            print(f"  Escribelo:  python3 ops/escribir-destino.py --formato fichero{FIN}")
        print()
        return 1

    if esperan:
        print(f"  {AMAR}SIN VERIFICAR: {', '.join(sorted(esperan))} sigue con el valor anterior hasta que lo reinicies.{FIN}\n")
        return SIN_COMPARAR

    if secreto and not ok + ficheros_comparados:
        # Auditoría 2026-12 (S4b-04): aquí se decía «Todo coincide» con 0, y con eso una rotación se anotaba como
        # verificada. Solo con --secreto: en la pasada diaria, que un destino no tenga lector es lo normal.
        print(f"  {AMAR}SIN VERIFICAR: no se ha comparado ningún valor de «{secreto}»{f' en {solo}' if solo else ''}.")
        print(f"  Sus destinos no tienen lector, falta su clave o no está en el mapa. Comprueba a mano que el servicio")
        print(f"  funciona.{FIN}\n")
        return SIN_COMPARAR

    if not infra_disponible:
        # Verde con reservas, y la reserva se dice. No es un fallo: es el estado
        # normal del temporizador diario.
        print(f"  {VERDE}Coincide todo lo comprobable.{FIN} "
              f"{AMAR}NO se han mirado los destinos de 'infrastructure':{FIN}")
        print(f"  {GRIS}su clave age no vive en ninguna maquina, a proposito. Para incluirlos:")
        print(f"    SOPS_AGE_KEY_FILE=<clave infra> python3 ops/verificar-vivo.py{FIN}\n")
        return 0

    print(f"  {VERDE}Todo coincide: variables de .env y ficheros sueltos, "
          f"incluidos los de infrastructure.{FIN}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
