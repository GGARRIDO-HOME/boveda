"""Intérpretes de la salida de texto de las herramientas del motor.

Las herramientas de antes aún no tienen `--json` (parche propuesto en el
informe). Mientras tanto se interpreta su texto, con dos reglas:
  - De cada línea solo se rescatan NOMBRES (variables, secretos, CT) y
    veredictos; las huellas y el resto se descartan.
  - Cada intérprete tiene su prueba de contrato contra la herramienta real
    (tests/test_contrato.py): si alguien cambia un `print`, falla la prueba, no
    la pantalla en producción.
"""
import ast
import re

# Con punto o guion también: una máquina puede tener `FOO.BAR=1`, y si la simulación se la calla no hay casilla que marcar y
# aplicar se niega sin remedio (auditoría 2026-12). Lo que no tiene forma de nombre no se enseña: puede ser un trozo de valor.
_VAR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*$")
# El destino de una línea `CT…`: un guest (número) o, desde la 0.4, una máquina con nombre (`CTweb1`, y en la 0.7.1
# los destinos por SSH). Antes solo se aceptaban números y el ensayo y el plan de una máquina con nombre salían
# vacíos en la web («(sin leer)», ERROR): lo destapó el ensayo real de la 0.7.1.
_DESTINO = r"(\d+|[a-z][a-z0-9.\-]*)"


def _destino(texto: str):
    return int(texto) if texto.isdigit() else texto


def _lista_nombres(txt: str) -> list:
    try:
        l = ast.literal_eval(txt.strip())
    except (ValueError, SyntaxError):
        return []
    if not isinstance(l, (list, tuple, set)):
        return []
    return sorted(x for x in l if isinstance(x, str) and _VAR.match(x))


AJENOS = re.compile(r"OJO: la plantilla de '([a-z0-9][a-z0-9-]*)' pide ([A-Z0-9_, ]+), y el mapa no le destina")


def ensayo(texto: str) -> list:
    """`desplegar-secretos.sh <CT>` (ensayo) -> [{ct, servicio, ruta, veredicto,
    diff, solo_ct, solo_tpl, ajenos, error}]. `ajenos`: secretos que pide la plantilla y el mapa no destina a ese
    programa (0.9.10). Se buscan en todo el texto: salen por stderr, que va detrás de los bloques."""
    bloques, b = [], None
    ajenos = {s: [n.strip() for n in ns.split(",")] for s, ns in AJENOS.findall(texto)}
    for linea in texto.splitlines():
        s = linea.strip()
        m = re.match(r"^═══ CT" + _DESTINO + r" · (\S+) · (\S+)$", s)
        if m:
            b = {"ct": _destino(m.group(1)), "servicio": m.group(2), "ruta": m.group(3), "veredicto": "?",
                 "diff": [], "solo_ct": [], "solo_tpl": [], "ajenos": ajenos.get(m.group(2), []), "error": ""}
            bloques.append(b)
            continue
        if b is None:
            continue
        if s.startswith("IDENTICO"):
            b["veredicto"] = "IDENTICO"
        elif s.startswith("EQUIVALENTE"):
            b["veredicto"] = "EQUIVALENTE"
        elif s.startswith("PARCIAL"):
            b["veredicto"] = "PARCIAL"
        elif s.startswith("NUEVO"):
            b["veredicto"] = "NUEVO"
        elif s.startswith("SOLO CT:"):
            b["solo_ct"] = _lista_nombres(s[len("SOLO CT:"):])
        elif s.startswith("SOLO TPL:"):
            b["solo_tpl"] = _lista_nombres(s[len("SOLO TPL:"):])
        elif re.match(r"^DIFF\s+\d+ OK", s):
            b["veredicto"] = "DIFF"
        elif s.startswith("DIFF"):
            m2 = re.match(r"^DIFF\s+([A-Za-z_][A-Za-z0-9_.-]*):", s)
            if m2:
                b["diff"].append(m2.group(1))
        elif b["ruta"].startswith("/kubernetes/") and s.startswith("NO SE DESPLIEGA "):
            b["error"], b["veredicto"] = s.partition(": ")[2], "ERROR"
        elif b["ruta"].startswith("/kubernetes/") and re.match(r"^(OJO|lo usan:|no se tocan) ?", s):
            b.setdefault("notas", []).append(re.sub(r"^OJO +", "", s))
        elif s.startswith("ERROR") or s.startswith("Error renderando") or "Faltan secretos" in s \
                or "sin resolver" in s or "salio VACIO" in s:
            b["error"] = "error en el ensayo (render o lectura del CT)"
            b["veredicto"] = "ERROR"
    return bloques


def huellas_comprobar(texto: str, rc: int) -> dict:
    problemas = [l.strip()[1:].strip() for l in texto.splitlines() if l.strip().startswith("✗")]
    avisos = [l.strip()[1:].strip() for l in texto.splitlines() if l.strip().startswith("!")]   # 0.8.8
    m = re.search(r"✓ al día: (\d+) secretos", texto)
    return {"ok": rc == 0 and m is not None and not problemas,
            "secretos": int(m.group(1)) if m else None, "problemas": problemas, "avisos": avisos}


def coherencia(texto: str, rc: int) -> dict:
    lineas, fallos, avisos = [], [], []
    for l in texto.splitlines():
        s = l.strip()
        if s.startswith("OK "):
            lineas.append(s[3:].strip())
        elif s.startswith("INCOHERENTE:"):
            fallos = [x.strip() for x in s[len("INCOHERENTE:"):].split(";") if x.strip()]
        elif s.startswith("AVISO"):
            avisos.append(s[len("AVISO"):].strip())
    ok = rc == 0 and "Las listas cuadran." in texto
    if not ok and not fallos:
        # 0.5.5: la herramienta se paró antes de comparar (p. ej. un registro que no vale): sin esto, Salud decía
        # «Las listas no cuadran» con la lista vacía. La última línea con texto es el motivo.
        ultima = next((re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in reversed(texto.splitlines()) if l.strip()), "")
        fallos = [ultima or f"la comprobación terminó con el código {rc} sin decir por qué"]
    return {"ok": ok, "lineas": lineas, "fallos": fallos, "avisos": avisos}


def estado_cli(texto: str, rc: int) -> dict:
    m = re.search(r"Registro: (\d+) despliegues", texto)
    abiertas = re.findall(r"^\s{4}([0-9a-f]{6,})\s+(\S+)\s+(\S+)\s+desde", texto, re.M)
    return {"despliegues": int(m.group(1)) if m else None,
            "abiertas": [{"op": a, "tipo": t, "secreto": s} for a, t, s in abiertas],
            "ninguna": "Ninguna operación abierta." in texto}


_ESTADOS_VIVO = ("OK", "DISTINTO", "RANCIO", "PENDIENTE", "n/d")
# 0.9.12: los de los ficheros sueltos y los de escritura manual. Antes la web no los leía: un fichero DISTINTO (el token del
# CI del CT 917, cambiado en la máquina) solo se notaba en que la comprobación «encontró diferencias», sin decir cuál.
_ESTADOS_FICHERO = ("OK", "DISTINTO", "NO EXISTE", "NO CAPTURADO", "BLOQUEADO", "SIN RESPUESTA")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def verificar(texto: str) -> list:
    """`verificar-vivo.py [--por-huellas]` -> [{ct, var, estado, tipo}] (sin huellas). `tipo`: «env» (una variable de
    un .env; `var` es la variable), «fichero» (un fichero suelto; `var` es el secreto) o «manual» (no se comprueba)."""
    filas, ct, seccion = [], None, "env"
    for l in texto.splitlines():
        s = _ANSI.sub("", l).strip()
        if s.startswith("Destinos que son un fichero suelto"):
            seccion, ct = "fichero", None
            continue
        if s.startswith("Destinos de escritura manual"):
            seccion, ct = "manual", None
            continue
        if seccion == "env":
            m = re.match(r"^── CT(\S+)$", s)
            if m:
                ct = m.group(1)
                continue
            m = re.match(r"^(\S+): SIN RESPUESTA", s)
            if m:
                filas.append({"ct": m.group(1), "var": "—", "estado": "SIN RESPUESTA", "tipo": "env"})
                continue
            if ct is None:
                continue
            m = re.match(r"^(OK|DISTINTO|RANCIO|PENDIENTE|n/d)\s+([A-Za-z_][A-Za-z0-9_.:=-]*)", s)
            if m:
                filas.append({"ct": ct, "var": m.group(2), "estado": m.group(1), "tipo": "env"})
            if s.startswith("────") or s.startswith("variables de .env"):
                ct = None
        elif seccion == "fichero":
            m = re.match(r"^── (\S+)$", s)
            if m:
                ct = m.group(1)
                continue
            m = re.match(r"^SIN RESPUESTA no se pudo leer el guest (\S+)", s)
            if m:
                filas.append({"ct": m.group(1), "var": "—", "estado": "SIN RESPUESTA", "tipo": "fichero"})
                continue
            m = re.match(r"^(" + "|".join(_ESTADOS_FICHERO) + r")\s+([a-z0-9_]+)\b", s)
            if m and ct is not None:
                filas.append({"ct": ct, "var": m.group(2), "estado": m.group(1), "tipo": "fichero"})
        else:
            m = re.match(r"^MANUAL\s+([a-z0-9_]+)\s+ct (\S+)", s)
            if m:
                filas.append({"ct": m.group(2), "var": m.group(1), "estado": "MANUAL", "tipo": "manual"})
    return filas


def rotar_plan(texto: str) -> dict:
    """`boveda.py rotar <n>` (ensayo) -> {plan: [{ct, servicio, ruta, var}], reinicios, error}."""
    plan = []
    # 0.15.0: la clave de un Secret de Kubernetes puede ir en minúsculas y con puntos o guiones.
    for m in re.finditer(r"^\s+CT" + _DESTINO + r"\s+(\S+)\s+(/\S+)\s+([A-Za-z_][A-Za-z0-9_.-]*)\s+→", texto, re.M):
        if not m.group(3).startswith("/kubernetes/") and not re.fullmatch(r"[A-Z][A-Z0-9_]*", m.group(4)):
            continue
        plan.append({"ct": _destino(m.group(1)), "servicio": m.group(2), "ruta": m.group(3), "var": m.group(4)})
    m = re.search(r"Reinicios: (.*)$", texto, re.M)
    error = ""
    if not plan:
        primeras = [l.strip() for l in texto.splitlines() if l.strip()]
        error = primeras[0] if primeras else "la herramienta no devolvió un plan"
    return {"plan": plan, "reinicios": m.group(1).strip() if m else "", "error": error,
            "completada": "Rotado" in texto and "5/5" in texto}


def poner(texto: str, rc: int) -> dict:
    m = re.search(r"OK ([A-Za-z0-9_]+)\s", texto)
    return {"ok": rc == 0, "clave": m.group(1) if m else None,
            "sin_cambios": "ya vale exactamente eso" in texto}
