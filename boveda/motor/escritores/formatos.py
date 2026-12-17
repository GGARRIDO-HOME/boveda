"""Los formatos del escritor: cómo se parchea cada uno EN MEMORIA y cómo se lee de vuelta su valor.

POR QUÉ ASÍ (paso 10.9 del plan de la bóveda completa): el escritor ya no manda un guion de shell al
guest para cada formato. Lee el fichero, cambia SOLO la línea, la clave o la sección que toca, y escribe
el resultado con la huella de lo leído (`escribir` con `previo`). Si alguien cambió el fichero entre medias,
no se escribe. Después relee y compara el valor.

Los guiones de las herramientas de antes (`ops/escribir-destino.py`, paso 2b) son la ESPECIFICACIÓN de cada formato. Aquí
están traducidos a Python con la misma semántica, salvo las diferencias que se declaran en el PR (tabla de
paridad): yaml entrecomillado cuando hace falta, php con comillas escapadas, y los comentarios de las
líneas YAML se conservan. Donde el guion escribía algo que luego su propia verificación rechazaba, aquí se
rechaza ANTES de escribir.

Reglas comunes:
  · una línea que se parchea tiene que ser ÚNICA entre las que nombran la clave (fuera de comentarios). Si
    casan dos, la escritura se niega: no se adivina cuál es;
  · los comentarios (líneas que empiezan por #, //, /* o *) no cuentan;
  · el texto se parte por «\\n» solamente (no por otros separadores que `str.splitlines` trata como salto).

Cada formato tiene tres funciones:
  · `aplicar(formato, texto, clave, seccion, valor)`: el texto nuevo, o `Rechazado`.
  · `valor_en(formato, texto, clave, seccion)`: el valor que hay ahora en el texto (None si no está).
  · `esperado(formato, valor)`: lo que `valor_en` tiene que devolver tras escribir `valor`.

El valor llega ya sin los saltos finales: los guiones usaban `$(…)`, que los quita.
"""
from __future__ import annotations

import re

import yaml

_NO = object()


class Rechazado(Exception):
    """No se puede parchear: el fichero no tiene lo que hace falta, o el valor no cabe en el formato."""


# Formatos que escriben el fichero entero. Pueden crear el fichero: si no existe, no hay huella previa.
# 0.7.3: clave_ssh es una clave privada de OpenSSH, guardada en el vault con los saltos escapados (`motor/claves.py`).
FICHERO_ENTERO = ("fichero", "pem", "clave_ssh")
# Formatos que FIJAN el modo del fichero (el registro, 0600 por defecto). Los demás dejan el modo como está:
# así lo hacían los guiones. postfix_sasl es un fichero de credenciales: su guion siempre lo dejaba en 0600.
FIJA_MODO = ("fichero", "pem", "postfix_sasl", "clave_ssh")
# 0.7.3: authorized_keys no se parchea como un fichero: la receptora lo escribe con su operación `autorizar` (el
# escritor la llama), porque nunca deja escribir en un `.ssh`. `authorized_keys_anadir` es el paso de la rotación que
# AÑADE la clave nueva sin quitar la vieja; no se declara en el mapa.
AUTORIZADAS = ("authorized_keys", "authorized_keys_anadir")
FORMATOS = ("fichero", "pem", "yaml", "env_linea", "env_ml", "yaml_lista", "php", "postgres_fila",
            "postfix_sasl", "clave_ssh", "wireguard", "wireguard_par", *AUTORIZADAS)
# En authorized_keys, la «ruta» es el USUARIO cuyas claves se gestionan (como en postgres_fila es la base).
SIN_CLAVE = ("fichero", "pem", "clave_ssh", "wireguard", *AUTORIZADAS)
# En wireguard_par la clave es la marca del [Peer] (`# boveda: X`).
NECESITAN_CLAVE = ("yaml", "php", "env_linea", "env_ml", "yaml_lista", "wireguard_par")


def _valor(valor: str) -> str:
    return valor.rstrip("\n")


def _sin_saltos_dentro(valor: str, formato: str) -> None:
    if "\n" in valor or "\r" in valor:
        raise Rechazado(f"{formato}: el valor no puede llevar saltos de línea")


def _lineas(texto: str) -> list:
    """Las líneas CON su salto (el último puede no llevarlo). Solo «\\n» es salto: ni \\x0b, ni \\x85, ni nada más."""
    partes = texto.split("\n")
    salida = [p + "\n" for p in partes[:-1]]
    if partes[-1]:
        salida.append(partes[-1])
    return salida


def _sin_finales(texto: str) -> list:
    return [l.rstrip("\n") for l in _lineas(texto)]


def _desescapar(v: str) -> str:
    """Inverso de `\\\\`, `\\"` y `\\n` de un valor env_ml. Una sola pasada: el orden de los reemplazos importa."""
    return re.sub(r'\\(.)', lambda m: {"n": "\n", '"': '"', "\\": "\\"}.get(m.group(1), "\\" + m.group(1)), v)


def _comentada(linea: str, prefijos=("#",)) -> bool:
    return linea.lstrip().startswith(prefijos)


def _buscar_seccion(lineas: list, seccion: str):
    """-> (desde, hasta) del bloque de la sección de primer nivel `seccion`. Rechazado si no está."""
    cab = re.compile(r"^" + re.escape(seccion) + r":[ \t]*$")
    for i, l in enumerate(lineas):
        if cab.match(l.rstrip("\n")):
            desde = i + 1
            for j in range(desde, len(lineas)):
                if lineas[j].strip() and not lineas[j][0].isspace() and not lineas[j].lstrip().startswith("#"):
                    return desde, j
            return desde, len(lineas)
    raise Rechazado(f"no hay sección '{seccion}'")


def _php_hits(texto: str, clave: str) -> list:
    """Todas las asignaciones de la clave en php, fuera de comentarios: [(línea, match)]."""
    a, b = _patrones_php(clave)
    hits = []
    for i, l in enumerate(texto.split("\n")):
        if _comentada(l, _COMENTARIO_PHP):
            continue
        for pat in (a, b):
            for m in pat.finditer(l):
                hits.append((i, m))
    return hits


def localizar_linea(formato: str, texto: str, clave: str, seccion) -> int:
    """La línea (base 0) donde el formato pone la clave. Exactamente una: si no hay ninguna, Rechazado «no hay
    clave»; si hay dos, Rechazado «aparece N veces». Es el MISMO criterio para escribir, para leer el valor y
    para el ensayo de la web: no hay dos analizadores que puedan decir cosas distintas."""
    lineas = _sin_finales(texto)
    if formato == "env_linea":
        idx = [i for i, l in enumerate(lineas) if l.startswith(clave + "=")]
    elif formato == "env_ml":
        pat = re.compile(r"^" + re.escape(clave) + r"=")
        idx = [i for i, l in enumerate(lineas) if pat.match(l)]
    elif formato == "yaml":
        desde, hasta = (0, len(lineas)) if not seccion else _buscar_seccion(lineas, seccion)
        pat = re.compile(r"^[\s-]*" + re.escape(clave) + r":")
        idx = [i for i in range(desde, hasta) if pat.match(lineas[i]) and not _comentada(lineas[i])]
    elif formato == "yaml_lista":
        pat = _patron_lista(clave)
        idx = [i for i, l in enumerate(lineas) if pat.match(l) and not _comentada(l)]
    elif formato == "php":
        idx = [i for i, _ in _php_hits(texto, clave)]
    elif formato == "postfix_sasl":
        idx = [i for i, l in enumerate(lineas) if l.strip() and not _comentada(l) and _RE_SASL.match(l)]
    elif formato in ("wireguard", "wireguard_par"):
        desde, hasta = _bloque_wg(lineas, formato, clave)
        campo = "PrivateKey" if formato == "wireguard" else "PublicKey"
        idx = [i for i in range(desde, hasta) if _RE_CAMPO_WG(campo).match(lineas[i])]
        if not idx:
            raise Rechazado(f"no hay clave '{campo}'")
        return _unica(idx, formato, campo)
    else:
        raise Rechazado(f"formato sin localizador: {formato}")
    return _unica(idx, formato, clave)


def _unica(indices: list, donde: str, clave: str) -> int:
    if not indices:
        raise Rechazado(f"no hay clave '{clave}'")
    if len(indices) != 1:
        raise Rechazado(f"{donde}: '{clave}' aparece {len(indices)} veces (se esperaba 1)")
    return indices[0]


# ── fichero y pem: el fichero entero ──────────────────────────────────────────

def _aplicar_entero(formato, texto, clave, seccion, valor):
    v = _valor(valor)
    # fichero: `printf '%s\n'` (un salto al final). pem: `printf '%s'` (sin salto: el valor no lo lleva).
    return v + "\n" if formato == "fichero" else v


def _valor_entero(formato, texto, clave, seccion):
    return texto.rstrip("\n") if texto is not None else None


# ── env_linea: UNA línea CLAVE=valor de un .env ───────────────────────────────

def _aplicar_env_linea(formato, texto, clave, seccion, valor):
    v = _valor(valor)
    _sin_saltos_dentro(v, formato)
    if not v.startswith(clave + "="):
        raise Rechazado(f"la línea nueva no empieza por {clave}=")
    recs = texto.split("\n")
    if recs and recs[-1] == "":
        recs.pop()
    i = localizar_linea("env_linea", texto, clave, seccion)
    recs[i] = v
    return "".join(r + "\n" for r in recs)


def _valor_env_linea(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        i = localizar_linea("env_linea", texto, clave, seccion)
    except Rechazado:
        return None
    return texto.split("\n")[i]


# ── env_ml: una variable multilínea, escapada en UNA línea ───────────────────

def _aplicar_env_ml(formato, texto, clave, seccion, valor):
    v = _valor(valor) + "\n"                                   # un PEM termina en salto: se repone
    escapado = v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    lineas = _lineas(texto)
    i = localizar_linea("env_ml", texto, clave, seccion)     # una sola: si la variable está dos veces, no se adivina
    fin = "\n" if lineas[i].endswith("\n") else ""
    lineas[i] = '%s="%s"%s' % (clave, escapado, fin)
    return "".join(lineas)


def _valor_env_ml(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        i = localizar_linea("env_ml", texto, clave, seccion)
    except Rechazado:
        return None
    v = texto.split("\n")[i].split("=", 1)[1].strip()
    if v.startswith('"') and v.endswith('"'):
        v = v[1:-1]
    return _desescapar(v)


# ── yaml: UNA clave, dentro de una sección si la hay, con su entrecomillado y su comentario ──

# Una línea de clave YAML: la sangría o el guion de lista, la clave, el valor (entrecomillado o plano) y lo
# que sigue (espacios y un comentario, si lo hay).
_RE_YAML_VALOR = (r'(?P<tok>"(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\'|[^ \t#]*(?:[ \t]+[^ \t#]+)*)')


def _patron_yaml(clave):
    return re.compile(r"^(?P<pre>[\s-]*" + re.escape(clave) + r":[ \t]*)" + _RE_YAML_VALOR
                      + r"(?P<post>[ \t]+#.*)?[ \t]*$")


def _cargar_escalar(token: str):
    """El valor que YAML lee de un token (sin comentario). _NO si no lo lee."""
    try:
        d = yaml.safe_load("k: " + token)
    except yaml.YAMLError:
        return _NO
    return d.get("k", _NO) if isinstance(d, dict) else _NO


def _render_yaml(valor: str, estilo) -> str:
    """Cómo escribir `valor` como valor YAML: con el estilo que tenía (comillas dobles o simples), o plano si
    YAML lo lee igual; si no, entrecomillado simple. Se comprueba que YAML lo lee como la misma cadena."""
    candidatos = []
    if estilo == '"':
        candidatos.append('"' + valor.replace("\\", "\\\\").replace('"', '\\"') + '"')
    elif estilo == "'":
        candidatos.append("'" + valor.replace("'", "''") + "'")
    else:
        candidatos.append(valor)
    candidatos.append("'" + valor.replace("'", "''") + "'")
    for c in candidatos:
        if _cargar_escalar(c) == valor:
            return c
    raise Rechazado("yaml: el valor no se puede escribir sin que YAML lo lea distinto")


def _linea_yaml_unica(texto: str, clave: str, seccion) -> int:
    return localizar_linea("yaml", texto, clave, seccion)


def _aplicar_yaml(formato, texto, clave, seccion, valor):
    v = _valor(valor)
    _sin_saltos_dentro(v, formato)
    lineas = _lineas(texto)
    i = _linea_yaml_unica(texto, clave, seccion)
    sin_fin = lineas[i].rstrip("\n")
    m = _patron_yaml(clave).match(sin_fin)
    if not m:
        raise Rechazado("yaml: no se entiende la línea de la clave")
    tok = m.group("tok")
    estilo = tok[0] if tok[:1] in ('"', "'") else None
    nueva = m.group("pre") + _render_yaml(v, estilo) + (m.group("post") or "")
    lineas[i] = nueva + ("\n" if lineas[i].endswith("\n") else "")
    return "".join(lineas)


def _valor_yaml(formato, texto, clave, seccion):
    if texto is None:
        return None
    lineas = _lineas(texto)
    try:
        i = _linea_yaml_unica(texto, clave, seccion)
    except Rechazado:
        return None
    m = _patron_yaml(clave).match(lineas[i].rstrip("\n"))
    if not m:
        return None
    valor = _cargar_escalar(m.group("tok"))
    return None if valor is _NO else valor


# ── yaml_lista: un ELEMENTO de una lista, por su prefijo («admin:») ──────────

def _patron_lista(clave):
    return re.compile(r'^(\s*-\s*)(["\']?)' + re.escape(clave) + r":")


_RE_ELEMENTO_LISTA = r'^(?P<pre>\s*-\s*)(?P<tok>"(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\'|[^#\n]*?)(?P<post>\s*(?:#.*)?)$'


def _aplicar_yaml_lista(formato, texto, clave, seccion, valor):
    """Un elemento de lista YAML: «clave:valor». La forma lo pide el propio valor (`clave:` al principio)."""
    v = _valor(valor)
    _sin_saltos_dentro(v, formato)
    if not v.startswith(clave + ":"):
        raise Rechazado(f"yaml_lista: el valor tiene que empezar por {clave}:")
    i = localizar_linea("yaml_lista", texto, clave, seccion)
    lineas = _lineas(texto)
    sin_fin = lineas[i].rstrip("\n")
    m = re.match(_RE_ELEMENTO_LISTA, sin_fin)
    if not m:
        raise Rechazado("yaml_lista: no se entiende el elemento")
    tok = m.group("tok")
    estilo = tok[0] if tok[:1] in ('"', "'") else None
    fin = "\n" if lineas[i].endswith("\n") else ""
    lineas[i] = m.group("pre") + _render_yaml(v, estilo) + fin
    return "".join(lineas)


def _valor_yaml_lista(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        i = localizar_linea("yaml_lista", texto, clave, seccion)
    except Rechazado:
        return None
    m = re.match(_RE_ELEMENTO_LISTA, _sin_finales(texto)[i])
    if not m:
        return None
    valor = _cargar_escalar(m.group("tok"))
    return None if valor is _NO else valor


# ── php: 'clave' => '…' o $CFG->clave = '…' ──────────────────────────────────

_COMENTARIO_PHP = ("//", "#", "/*", "*")


def _patrones_php(clave):
    a = re.compile(r"(['\"]" + re.escape(clave) + r"['\"]\s*=>\s*')((?:[^'\\]|\\.)*)(')")
    b = re.compile(r"(\$CFG->" + re.escape(clave) + r"\s*=\s*')((?:[^'\\]|\\.)*)(')")
    return a, b


def _hallar_php(texto: str, clave: str):
    """-> (número de línea, match) de la ÚNICA asignación de la clave fuera de comentarios. Rechazado si no."""
    i = localizar_linea("php", texto, clave, None)
    return next(h for h in _php_hits(texto, clave) if h[0] == i)


def _aplicar_php(formato, texto, clave, seccion, valor):
    v = _valor(valor)
    _sin_saltos_dentro(v, formato)
    if "'" in v or "\\" in v:
        raise Rechazado("php: el valor no puede llevar comilla simple ni barra invertida")
    partes = texto.split("\n")
    i, m = _hallar_php(texto, clave)
    l = partes[i]
    partes[i] = l[:m.start(2)] + v + l[m.end(2):]
    return "\n".join(partes)


def _valor_php(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        _, m = _hallar_php(texto, clave)
    except Rechazado:
        return None
    return m.group(2)


# ── postfix_sasl: «host usuario:contraseña» en UNA línea (fuera de comentarios) ─

_RE_SASL = re.compile(r"(\S+\s+[^:\s]*:)")


def _linea_sasl(texto: str) -> int:
    return localizar_linea("postfix_sasl", texto, "clave", None)


def _aplicar_postfix_sasl(formato, texto, clave, seccion, valor):
    v = _valor(valor)
    if ":" in v:
        raise Rechazado("postfix_sasl: el valor no puede llevar ':' (no se puede verificar)")
    lineas = _sin_finales(texto)
    i = _linea_sasl(texto)
    m = _RE_SASL.match(lineas[i])
    lineas[i] = m.group(1) + v
    return "\n".join(lineas) + "\n"


def _valor_postfix_sasl(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        i = _linea_sasl(texto)
    except Rechazado:
        return None
    m = re.match(r"^\S*\s*[^:]*:(.*)$", _sin_finales(texto)[i])
    return m.group(1) if m else None


# ── wireguard y wireguard_par (0.7.3): la configuración de wg-quick ──────────────
# `wireguard`: la línea `PrivateKey = …` de la ÚNICA sección [Interface]. `wireguard_par`: la línea `PublicKey = …`
# del ÚNICO [Peer] que lleva la marca `# boveda: CLAVE`, con la pública que sale de la privada del vault. Los
# nombres de campo de wg no distinguen mayúsculas. Si el campo no está, se añade justo detrás de la cabecera (o de la
# marca): un [Peer] nuevo no se inventa, porque necesita AllowedIPs y Endpoint que la bóveda no sabe.

def _RE_CAMPO_WG(campo):
    return re.compile(r"^\s*" + campo + r"\s*=", re.IGNORECASE)


_RE_SECCION_WG = re.compile(r"^\s*\[([A-Za-z]+)\]\s*$")


def _marca_wg(clave: str):
    return re.compile(r"^\s*#\s*boveda:\s*" + re.escape(clave) + r"\s*$")


def _bloques_wg(lineas: list) -> list:
    """[(nombre, desde, hasta)]: desde es la línea siguiente a la cabecera."""
    cab = [(i, m.group(1).lower()) for i, l in enumerate(lineas) for m in [_RE_SECCION_WG.match(l)] if m]
    return [(n, i + 1, cab[k + 1][0] if k + 1 < len(cab) else len(lineas)) for k, (i, n) in enumerate(cab)]


def _bloque_wg(lineas: list, formato: str, clave) -> tuple:
    bloques = _bloques_wg(lineas)
    if formato == "wireguard":
        elegidos = [(d, h) for n, d, h in bloques if n == "interface"]
        donde = "[Interface]"
    else:
        marca = _marca_wg(clave)
        elegidos = [(d, h) for n, d, h in bloques if n == "peer" and any(marca.match(lineas[i]) for i in range(d, h))]
        donde = f"[Peer] con «# boveda: {clave}»"
    if not elegidos:
        raise Rechazado(f"no hay sección {donde}")
    if len(elegidos) != 1:
        raise Rechazado(f"wireguard: {donde} aparece {len(elegidos)} veces (se esperaba 1)")
    return elegidos[0]


def _clave_wg(valor: str) -> str:
    from .. import claves
    try:
        claves.normalizar("wireguard", valor)
    except claves.ClaveNoValida as e:
        raise Rechazado(f"wireguard: {e}") from None
    return valor.strip()


def _esperado_wg(formato: str, valor: str) -> str:
    v = _clave_wg(valor)
    if formato == "wireguard":
        return v
    from .. import claves
    return claves.publica("wireguard", v)


def _aplicar_wireguard(formato, texto, clave, seccion, valor):
    v = _esperado_wg(formato, valor)
    campo = "PrivateKey" if formato == "wireguard" else "PublicKey"
    lineas = _sin_finales(texto)
    desde, hasta = _bloque_wg(lineas, formato, clave)
    idx = [i for i in range(desde, hasta) if _RE_CAMPO_WG(campo).match(lineas[i])]
    if len(idx) > 1:
        raise Rechazado(f"wireguard: '{campo}' aparece {len(idx)} veces (se esperaba 1)")
    if idx:
        lineas[idx[0]] = f"{campo} = {v}"
    else:
        tras = desde - 1 if formato == "wireguard" else next(
            i for i in range(desde, hasta) if _marca_wg(clave).match(lineas[i]))
        lineas.insert(tras + 1, f"{campo} = {v}")
    return "\n".join(lineas) + "\n"


def _valor_wireguard(formato, texto, clave, seccion):
    if texto is None:
        return None
    try:
        i = localizar_linea(formato, texto, clave, seccion)
    except Rechazado:
        return None
    return _sin_finales(texto)[i].split("=", 1)[1].strip()


# ── clave_ssh (0.7.3): el fichero de una clave privada de OpenSSH ──────────────────
# En el vault va escapada (una línea); en el fichero, con sus saltos. Lo que se relee se vuelve a escapar, así que
# `valor_en` y `esperado` comparan la forma del vault.

def _aplicar_clave_ssh(valor: str) -> str:
    from .. import claves
    try:
        return claves.fichero_ssh(_valor(valor))
    except claves.ClaveNoValida as e:
        raise Rechazado(f"clave_ssh: {e}") from None


def _valor_clave_ssh(texto):
    if texto is None:
        return None
    from .. import claves
    try:
        return claves.escapar(texto)
    except claves.ClaveNoValida:
        return None


# ── despacho ─────────────────────────────────────────────────────────────────

_APLICAR = {
    "yaml": _aplicar_yaml, "env_linea": _aplicar_env_linea, "env_ml": _aplicar_env_ml,
    "yaml_lista": _aplicar_yaml_lista, "php": _aplicar_php, "postfix_sasl": _aplicar_postfix_sasl,
    "wireguard": _aplicar_wireguard, "wireguard_par": _aplicar_wireguard,
}
_VALOR_EN = {
    "yaml": _valor_yaml, "env_linea": _valor_env_linea, "env_ml": _valor_env_ml,
    "yaml_lista": _valor_yaml_lista, "php": _valor_php, "postfix_sasl": _valor_postfix_sasl,
    "wireguard": _valor_wireguard, "wireguard_par": _valor_wireguard,
}


def comprobar(formato: str, clave, dentro, seccion) -> None:
    """Lo que el formato no admite (antes de tocar nada). Rechazado si algo sobra o falta."""
    if formato not in FORMATOS:
        raise Rechazado(f"formato desconocido: {formato}")
    if formato in NECESITAN_CLAVE and not clave:
        raise Rechazado(f"el formato {formato} necesita clave")
    if formato in SIN_CLAVE and clave:
        raise Rechazado(f"el formato {formato} escribe el fichero entero: no lleva clave")
    if seccion and formato != "yaml":
        raise Rechazado("seccion solo vale con el formato yaml")
    if dentro and formato not in ("fichero", "pem", "php", "clave_ssh"):
        raise Rechazado(f"el formato {formato} no escribe dentro de un contenedor")
    if formato == "wireguard_par" and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", clave or ""):
        raise Rechazado("wireguard_par: la marca del [Peer] es una palabra (letras, números, _ . -)")


def aplicar(formato: str, texto, clave, seccion, valor: str) -> str:
    """El texto nuevo del fichero, con solo el valor cambiado. `texto` None si el fichero no existe."""
    if formato in AUTORIZADAS:
        raise Rechazado("authorized_keys no se parchea como fichero: va por la operación autorizar")
    if formato == "clave_ssh":
        return _aplicar_clave_ssh(valor)
    if formato in FICHERO_ENTERO:
        return _aplicar_entero(formato, texto, clave, seccion, valor)
    if texto is None:
        raise Rechazado("no existe el fichero")
    return _APLICAR[formato](formato, texto, clave, seccion, valor)


def valor_en(formato: str, texto, clave, seccion):
    """El valor que tiene ahora el texto (para releer lo escrito). None si no está."""
    if formato in ("postgres_fila", *AUTORIZADAS):
        return None
    if formato == "clave_ssh":
        return _valor_clave_ssh(texto)
    if formato in FICHERO_ENTERO:
        return _valor_entero(formato, texto, clave, seccion)
    return _VALOR_EN[formato](formato, texto, clave, seccion)


def esperado(formato: str, valor: str) -> str:
    """Lo que `valor_en` tiene que devolver tras escribir `valor`. Para env_ml, el salto final que repone."""
    if formato == "env_ml":
        return _valor(valor) + "\n"
    if formato in ("wireguard", "wireguard_par"):
        return _esperado_wg(formato, valor)
    return _valor(valor)


def diagnostico(formato: str, texto: str, clave, seccion) -> dict:
    """Lo que el ensayo dice de un destino con formato: estado, línea (base 1) y longitud del valor. Usa el MISMO
    localizador y el mismo lector que el escritor, así que el ensayo no puede decir otra cosa que lo que haría."""
    try:
        i = localizar_linea(formato, texto, clave, seccion)
    except Rechazado as e:
        msg = str(e)
        if "aparece" in msg:
            return {"ESTADO": "ambiguo"}
        if "no hay clave" in msg:
            if formato == "postfix_sasl":            # el fichero no tiene la forma de un sasl_passwd
                return {"ESTADO": "formato"}
            return {"ESTADO": "anadir" if formato in ("env_linea", "wireguard", "wireguard_par") else "sin_clave"}
        if "sección" in msg:
            return {"ESTADO": "sin_seccion"}
        return {"ESTADO": "formato"}
    valor = valor_en(formato, texto, clave, seccion)
    if not isinstance(valor, str):
        return {"ESTADO": "formato"}
    # La longitud del VALOR, sin la clave: en env_linea y en yaml_lista el lector devuelve la línea entera.
    if formato == "env_linea":
        valor = valor.split("=", 1)[1]
    elif formato == "yaml_lista":
        valor = valor[len(clave) + 1:].lstrip()
    return {"ESTADO": "ok", "LINEA": i + 1, "LONGITUD": len(valor)}
