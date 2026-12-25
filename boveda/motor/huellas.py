"""Buscar y tapar secretos del vault en un texto, sin enseñar nunca un valor.

Trasladado tal cual de las herramientas de antes (`ops/lib/huellas.py`, paso 2a). Lo único que
cambia: las rutas (vault, mapa, huellas.json) salen de `boveda.motor.datos`, no
de la raíz de un repo, y la de la pimienta se lee al llamar, no al importar.

POR QUE EXISTE: habia tres herramientas que buscaban secretos colados y cada
una tenia su propia forma de hacerlo. colados.py y buscar-expuestos.py solo
veian pares `clave=valor`, asi que un token suelto en un parrafo ("el token es
abc...") o metido dentro de una URL no se detectaba. Y colados.py solo abria
`services`, nunca `infrastructure` (regla 11: una herramienta que mira medio
vault da una respuesta entera y falsa).

Aqui se busca el VALOR como subcadena, en cualquier sitio del texto, y tambien
sus formas codificadas mas habituales (URL y base64). Lo que se devuelve es el
NOMBRE del secreto y la posicion, nunca el valor.

Uso:
    from boveda.motor import huellas
    ind = huellas.cargar()            # descifra en memoria; nada a disco
    for nombre, ini, fin in huellas.buscar(texto, ind): ...
    limpio = huellas.tapar(texto, ind)
"""
from __future__ import annotations

import json, base64, hashlib, pathlib, re, subprocess, urllib.parse
from dataclasses import dataclass, field

from . import datos as _datos
from .lineas import lineas

# Un valor mas corto que esto aparece por casualidad en cualquier texto: no se
# busca. En el vault de hoy solo hay uno por debajo de 12 caracteres.
MINIMO = 8


def h(v: str) -> str:
    """Huella corta, la misma que usa el mapa: sha256 recortado a 10."""
    return hashlib.sha256(v.encode()).hexdigest()[:10]


@dataclass
class Indice:
    # agujas: variante del valor -> nombre del secreto. Vive solo en memoria.
    agujas: dict = field(default_factory=dict)
    cubre_servicios: bool = False
    cubre_infra: bool = False
    _patron: re.Pattern | None = None

    def nombres(self) -> set:
        return set(self.agujas.values())

    def patron(self) -> re.Pattern | None:
        if self._patron is None and self.agujas:
            # Las mas largas primero: si una aguja contiene a otra, gana la larga.
            orden = sorted(self.agujas, key=len, reverse=True)
            self._patron = re.compile("|".join(re.escape(a) for a in orden))
        return self._patron


def variantes(valor: str) -> set:
    """Formas en que un valor suele aparecer escrito en un texto."""
    out = set()
    base = valor.rstrip("\n")
    for v in (base, base.strip().strip('"').strip("'"), base.replace("\\n", "\n")):
        if len(v) < MINIMO:
            continue
        out.add(v)
        q = urllib.parse.quote(v, safe="")
        if q != v:
            out.add(q)
        out.add(base64.b64encode(v.encode()).decode())
        # Dentro de un JSON (las transcripciones son JSONL) un salto de línea o
        # unas comillas van escapados: un valor multilínea que no fuera PEM, como
        # las cookies de Instagram, no se veía nunca (2026-10-09).
        j = json.dumps(v, ensure_ascii=False)[1:-1]
        if j != v:
            out.add(j)
    # Un PEM se cita a trozos: cada linea larga del cuerpo es una aguja por si sola.
    if "-----BEGIN" in valor:
        for linea in valor.replace("\\n", "\n").splitlines():
            linea = linea.strip()
            if len(linea) >= 40 and not linea.startswith("-----"):
                out.add(linea)
    return out


def anadir(ind: Indice, nombre: str, valor: str) -> None:
    for v in variantes(valor):
        ind.agujas.setdefault(v, nombre)
    ind._patron = None


def _sops(fichero: pathlib.Path) -> str | None:
    try:
        r = subprocess.run(["sops", "-d", str(fichero)], capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def no_secretos(mapa: pathlib.Path | None = None) -> set:
    """Claves del vault que el mapa marca `es_secreto: false`: identificadores
    que se guardan junto a las credenciales pero no lo son (un ID de cuenta).

    Sin esto, la alarma sonaba siempre por ellos, y una alarma que siempre suena
    se deja de mirar (regla 15). El campo lo consume esta funcion y nada mas: si
    se declara en el mapa y nadie lo lee, miente (regla 18).
    """
    try:
        import yaml
        datos = yaml.safe_load((mapa or _datos.datos().mapa).read_text()) or {}
    except Exception:
        return set()
    fuera = set()
    for seccion in ("services", "infrastructure"):
        for nombre, e in (datos.get(seccion) or {}).items():
            if isinstance(e, dict) and e.get("es_secreto") is False:
                fuera |= {nombre, nombre.upper()}
    return fuera


def cargar(con_infra: bool = True, d: _datos.Datos | None = None) -> Indice:
    """Descifra el vault en memoria y construye el indice.

    Dice que ha cubierto (cubre_servicios, cubre_infra) en vez de callarlo: si
    falta la clave `infra`, quien llame tiene que poder avisar de que solo ha
    mirado medio vault.
    """
    d = d or _datos.datos()
    ind = Indice()
    fuera = no_secretos(d.mapa)
    texto = _sops(d.servicios)
    if texto is not None:
        ind.cubre_servicios = True
        for linea in lineas(texto):
            if "=" in linea and not linea.lstrip().startswith("#"):
                k, v = linea.split("=", 1)
                if k.strip() not in fuera:
                    anadir(ind, k.strip(), v)
    if con_infra:
        texto = _sops(d.infra)
        if texto is not None:
            try:
                import yaml
                datos = yaml.safe_load(texto) or {}
            except Exception:
                datos = None
            if isinstance(datos, dict):
                ind.cubre_infra = True
                for k, v in datos.items():
                    if k != "sops" and isinstance(v, str) and k not in fuera:
                        anadir(ind, k, v)
    return ind


# Credenciales con FORMATO reconocible que pueden no estar en el vault.
# Por qué (2026-10-09): el informe de auditoría del 22-08 llevaba una
# CONTEXT7_API_KEY real que no estaba en el vault, y ningún detector la vio,
# porque todos comparaban contra el vault. Un ejemplo truncado de la
# documentación («github_pat_...») no casa: se exige el cuerpo entero.
FORMATOS = {
    "context7":        r"ctx7sk-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    "github_pat":      r"github_pat_[A-Za-z0-9_]{60,}",
    "github_token":    r"gh[pousr]_[A-Za-z0-9]{36,}",
    "openai_o_compat": r"sk-(?:proj-|or-v1-|ant-[a-z0-9]+-)?[A-Za-z0-9_-]{32,}",
    "google_api":      r"AIza[0-9A-Za-z_-]{35}",
    "slack":           r"xox[abposr]-[0-9A-Za-z-]{20,}",
    "telegram_bot":    r"\b[0-9]{8,10}:AA[0-9A-Za-z_-]{33}\b",
    "nvidia":          r"nvapi-[A-Za-z0-9_-]{40,}",
    "hashicorp_vault": r"\bhvs\.[A-Za-z0-9_-]{20,}",
    # La cabecera sola aparece como ejemplo en docs y pruebas: se exige el cuerpo.
    "clave_privada":   r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----(?:\s|\\n)*[A-Za-z0-9+/=]{64}",
}
_FORMATOS = re.compile("|".join(f"(?P<{n}>{p})" for n, p in FORMATOS.items()))


def buscar_formatos(texto: str) -> list:
    """-> [(formato, inicio, fin)] de credenciales reconocibles por su forma."""
    if not texto:
        return []
    return [(m.lastgroup, m.start(), m.end()) for m in _FORMATOS.finditer(texto)]


def tapar_formatos(texto: str) -> str:
    return _FORMATOS.sub(lambda m: f"‹credencial:{m.lastgroup}›", texto) if texto else texto


def buscar(texto: str, ind: Indice) -> list:
    """-> [(nombre, inicio, fin)] de cada valor del vault que aparece en el texto."""
    p = ind.patron()
    if p is None or not texto:
        return []
    return [(ind.agujas[m.group(0)], m.start(), m.end()) for m in p.finditer(texto)]


def tapar(texto: str, ind: Indice) -> str:
    """El texto con cada valor del vault sustituido por ‹secreto:NOMBRE›."""
    p = ind.patron()
    if p is None or not texto:
        return texto
    return p.sub(lambda m: f"‹secreto:{ind.agujas[m.group(0)]}›", texto)


# ── Sin la clave: huellas HMAC ───────────────────────────────────────────────
#
# POR QUE (2026-11-04, F0 de la bóveda, D10 opción 3): todo lo de arriba
# necesita descifrar el vault. Sin la clave age, colados.py salía en silencio y
# dejaba pasar secretos (H-10 de la auditoría del 04-11), y la clave `operador`
# no puede salir de la VM 111 mientras el hook y la verificación dependan de
# ella.
#
# Aquí se busca sin valores: `vault/huellas.json` guarda la huella HMAC de cada
# trozo de cada secreto y se compara con la de cada trozo del texto. HMAC y no
# sha256 a secas porque el fichero va a GitHub: con sha256, quien lea el repo
# adivinaría una contraseña débil probando candidatas (lo avisó el Critic en
# D2). La «pimienta» es la clave del HMAC; vive fuera del repo
# (en la ruta de antes, bajo ~/.config/, 0600, y en Bitwarden).
#
# Lo que se pierde frente a la búsqueda por valor: un secreto pegado a otro
# texto sin separador (p. ej. «claveXYZ» dentro de «abcclaveXYZdef») no se ve.
# Las pruebas lo dejan escrito.
import hmac, os  # noqa: E402


def ruta_pimienta() -> pathlib.Path:
    """BOVEDA_PIMIENTA (HOMELAB_PIMIENTA, su nombre de antes de la 0.4, sigue valiendo), o
    ~/.config/boveda/pimienta-huellas. Se lee al llamar."""
    ruta = os.environ.get("BOVEDA_PIMIENTA") or os.environ.get("HOMELAB_PIMIENTA")
    return pathlib.Path(ruta) if ruta else pathlib.Path.home() / ".config/boveda/pimienta-huellas"

# Separadores de trozos. No van `%`, `+`, `.`, `-`, `_` ni `$`: aparecen DENTRO
# de tokens, URL codificadas y base64, y partirlos dejaría trozos sin valor.
_SEPARADORES = r"\s\"'`=:,;()\[\]{}<>|\\/@?&#"
_TROZO = re.compile(f"[^{_SEPARADORES}]+")


def trozos(texto: str) -> list:
    """-> [(trozo, inicio, fin)] de lo que hay entre separadores."""
    return [(m.group(0), m.start(), m.end()) for m in _TROZO.finditer(texto or "")]


def _trozo_con_entropia(t: str) -> bool:
    """Un trozo de un valor partido que merece ser aguja: que no parezca una
    palabra ni un dominio («hooks.slack.com» en una URL secreta saltaría en
    cualquier documento que nombre el servicio). Lo decide la mezcla de clases
    de caracteres: un trozo solo en minúsculas (con puntos o guiones) no entra."""
    if len(t) < MINIMO:
        return False
    clases = sum((any(c.isdigit() for c in t), any(c.isupper() for c in t), any(c.islower() for c in t)))
    # Largo: basta un dígito o mayúsculas y minúsculas. Corto (8-11, p. ej. los
    # trozos de una clave base64 partida por `/`): hacen falta dos clases.
    if len(t) >= 12:
        return any(c.isdigit() for c in t) or clases >= 2
    return clases >= 2


def hp(valor: str, pimienta: bytes) -> str:
    """Huella HMAC-SHA256 recortada a 16 (64 bits)."""
    return hmac.new(pimienta, valor.encode(), hashlib.sha256).hexdigest()[:16]


def cargar_pimienta(ruta: pathlib.Path | None = None) -> bytes | None:
    ruta = ruta or ruta_pimienta()
    try:
        p = ruta.read_bytes().strip()
    except OSError:
        return None
    return p if len(p) >= 32 else None


def agujas_de(valor: str) -> set:
    """Los trozos de un valor que se buscan sin conocerlo.

    Cada variante (la de `variantes`, URL, base64, JSON, líneas de PEM) entra
    entera si es un solo trozo; si los separadores la parten, entran sus trozos
    con entropía."""
    out = set()
    for v in variantes(valor):
        ts = [t for t, _, _ in trozos(v)]
        if len(ts) == 1 and len(ts[0]) >= MINIMO:
            # Un solo trozo: el valor entero salvo separadores en los bordes
            # (comillas, el `=` de relleno de un base64).
            out.add(ts[0])
        else:
            out |= {t for t in ts if _trozo_con_entropia(t)}
    return out


def huella_origen(fichero: pathlib.Path) -> str | None:
    """Huella del fichero CIFRADO: dice si huellas.json es de esta versión del vault."""
    try:
        return hashlib.sha256(fichero.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def generar(pimienta: bytes, previo: dict | None = None, d: _datos.Datos | None = None) -> dict:
    """Construye huellas.json descifrando el vault (necesita la clave).

    Sin la clave `infra`, conserva las huellas de infrastructure del fichero
    anterior si ese fichero cifrado no ha cambiado: regenerar desde la VM 111
    no debe borrar lo que solo se puede calcular con `infra`."""
    d = d or _datos.datos()
    fuera = no_secretos(d.mapa)
    secretos, agujas, cubre = {}, {}, {"services": False, "infrastructure": False}

    def meter(seccion, nombre, valor):
        # Todo entra en `secretos` (lo verifica verificar-vivo); los marcados
        # `es_secreto: false` no son aguja: un ID de cuenta citado en la
        # documentación no es una fuga (2026-10-09).
        secretos[nombre] = {"seccion": seccion, "huella": hp(valor.rstrip("\n"), pimienta)}
        if nombre in fuera:
            return
        for a in agujas_de(valor):
            agujas.setdefault(hp(a, pimienta), nombre)

    texto = _sops(d.servicios)
    if texto is None:
        raise RuntimeError("no se pudo descifrar services: hace falta la clave")
    cubre["services"] = True
    for linea in lineas(texto):
        if "=" in linea and not linea.lstrip().startswith("#"):
            k, v = linea.split("=", 1)
            meter("services", k.strip(), v)
    texto = _sops(d.infra)
    origen = {"services": huella_origen(d.servicios), "infrastructure": huella_origen(d.infra)}
    if texto is not None:
        import yaml
        datos = yaml.safe_load(texto) or {}
        cubre["infrastructure"] = True
        for k, v in datos.items():
            if k != "sops" and isinstance(v, str):
                meter("infrastructure", k, v)
    elif previo and previo.get("origen", {}).get("infrastructure") == origen["infrastructure"]:
        for nombre, e in previo.get("secretos", {}).items():
            if e.get("seccion") == "infrastructure":
                secretos[nombre] = e
        for a, nombre in previo.get("agujas", {}).items():
            if previo["secretos"].get(nombre, {}).get("seccion") == "infrastructure":
                agujas.setdefault(a, nombre)
        cubre["infrastructure"] = previo.get("cubre", {}).get("infrastructure", False)
    return {"version": 1, "pimienta": hp("pimienta", pimienta)[:8], "origen": origen,
            "cubre": cubre, "secretos": dict(sorted(secretos.items())),
            "agujas": dict(sorted(agujas.items()))}


@dataclass
class IndiceHuellas:
    agujas: dict = field(default_factory=dict)   # huella HMAC -> nombre
    secretos: dict = field(default_factory=dict)
    pimienta: bytes = b""
    problemas: list = field(default_factory=list)  # por qué no es completo

    @property
    def util(self) -> bool:
        return bool(self.agujas and self.pimienta)


def _mapa_sin_secretos(d) -> bool:
    """¿El mapa no tiene ningún secreto en `services` ni en `infrastructure`? Ante la duda (no se lee), False."""
    import yaml
    try:
        mapa = yaml.safe_load(d.mapa.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return False
    return isinstance(mapa, dict) and not any(mapa.get(sec) for sec in ("services", "infrastructure"))


def cargar_huellas(fichero: pathlib.Path | None = None, pimienta: bytes | None = None,
                   d: _datos.Datos | None = None) -> IndiceHuellas:
    """Índice sin clave. `problemas` dice lo que falta o está viejo: quien llame
    lo enseña, no lo calla (regla 11)."""
    ind = IndiceHuellas(pimienta=pimienta if pimienta is not None else (cargar_pimienta() or b""))
    if not ind.pimienta:
        ind.problemas.append(f"sin pimienta ({ruta_pimienta()})")
        return ind
    if d is None:
        try:
            d = _datos.datos()
        except _datos.ErrorDatos as e:
            if fichero is None:
                ind.problemas.append(str(e))
                return ind
            d = None
    fichero = fichero or d.huellas
    try:
        datos = json.loads(fichero.read_text())
    except (OSError, ValueError):
        # 0.5.5: una bóveda recién creada aún no tiene secretos: no hay nada que indexar y el índice vacío es el
        # correcto. Sin esto, Salud salía en rojo nada más crearla. Con algún secreto en el mapa, falta de verdad.
        if not (d is not None and not fichero.exists() and _mapa_sin_secretos(d)):
            ind.problemas.append(f"sin {fichero.name}")
        return ind
    if datos.get("pimienta") != hp("pimienta", ind.pimienta)[:8]:
        ind.problemas.append("la pimienta no es la que generó las huellas")
        return ind
    ind.agujas, ind.secretos = datos.get("agujas", {}), datos.get("secretos", {})
    if d is None:
        # Sin datos no se sabe de qué versión del vault es: se busca con lo que
        # hay, pero se dice (regla 11).
        ind.problemas.append(f"no se puede comprobar de qué versión del vault es {fichero.name}: falta BOVEDA_DATOS")
        return ind
    for seccion, f in (("services", d.servicios), ("infrastructure", d.infra)):
        if datos.get("origen", {}).get(seccion) != huella_origen(f):
            ind.problemas.append(f"{fichero.name} es de otra versión de {seccion}: regenerar con ops/vault-huellas.py")
        if not datos.get("cubre", {}).get(seccion):
            ind.problemas.append(f"{fichero.name} no cubre {seccion}")
    return ind


def buscar_por_huellas(texto: str, ind: IndiceHuellas) -> list:
    """-> [(nombre, inicio, fin)] de cada trozo del texto que es un secreto."""
    if not ind.util or not texto:
        return []
    out = []
    for t, ini, fin in trozos(texto):
        if len(t) >= MINIMO:
            nombre = ind.agujas.get(hp(t, ind.pimienta))
            if nombre:
                out.append((nombre, ini, fin))
    return out


def indice_desde_valores(valores: dict, pimienta: bytes) -> IndiceHuellas:
    """Índice de huellas a partir de valores en memoria (pruebas y regeneración)."""
    ind = IndiceHuellas(pimienta=pimienta)
    for nombre, valor in valores.items():
        ind.secretos[nombre] = {"huella": hp(valor.rstrip("\n"), pimienta)}
        for a in agujas_de(valor):
            ind.agujas.setdefault(hp(a, pimienta), nombre)
    return ind


def origen_en_indice(ruta: str, d: _datos.Datos | None = None) -> str | None:
    """Huella de lo que va en el commit (el blob del índice de git), no de la copia de trabajo."""
    d = d or _datos.datos()
    r = subprocess.run(["git", "cat-file", "-p", f":{ruta}"], cwd=d.raiz, capture_output=True, timeout=20)
    return hashlib.sha256(r.stdout).hexdigest()[:16] if r.returncode == 0 else None
