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

_VAR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _lista_nombres(txt: str) -> list:
    try:
        l = ast.literal_eval(txt.strip())
    except (ValueError, SyntaxError):
        return []
    if not isinstance(l, (list, tuple, set)):
        return []
    return sorted(x for x in l if isinstance(x, str) and _VAR.match(x))


def ensayo(texto: str) -> list:
    """`desplegar-secretos.sh <CT>` (ensayo) -> [{ct, servicio, ruta, veredicto,
    diff, solo_ct, solo_tpl, error}]."""
    bloques, b = [], None
    for linea in texto.splitlines():
        s = linea.strip()
        m = re.match(r"^═══ CT(\d+) · (\S+) · (\S+)$", s)
        if m:
            b = {"ct": int(m.group(1)), "servicio": m.group(2), "ruta": m.group(3), "veredicto": "?",
                 "diff": [], "solo_ct": [], "solo_tpl": [], "error": ""}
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
            m2 = re.match(r"^DIFF\s+([A-Za-z_][A-Za-z0-9_]*):", s)
            if m2:
                b["diff"].append(m2.group(1))
        elif s.startswith("ERROR") or s.startswith("Error renderando") or "Faltan secretos" in s \
                or "sin resolver" in s or "salio VACIO" in s:
            b["error"] = "error en el ensayo (render o lectura del CT)"
            b["veredicto"] = "ERROR"
    return bloques


def huellas_comprobar(texto: str, rc: int) -> dict:
    problemas = [l.strip()[1:].strip() for l in texto.splitlines() if l.strip().startswith("✗")]
    m = re.search(r"✓ al día: (\d+) secretos", texto)
    return {"ok": rc == 0 and m is not None and not problemas,
            "secretos": int(m.group(1)) if m else None, "problemas": problemas}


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


_ESTADOS_VIVO = ("OK", "DISTINTO", "RANCIO", "n/d")


def verificar(texto: str) -> list:
    """`verificar-vivo.py [--por-huellas]` -> [{ct, var, estado}] (sin huellas)."""
    filas, ct = [], None
    for l in texto.splitlines():
        s = l.strip()
        m = re.match(r"^── CT(\S+)$", s)
        if m:
            ct = m.group(1)
            continue
        m = re.match(r"^(\S+): SIN RESPUESTA", s)
        if m:
            filas.append({"ct": m.group(1), "var": "—", "estado": "SIN RESPUESTA"})
            continue
        if ct is None:
            continue
        m = re.match(r"^(OK|DISTINTO|RANCIO|n/d)\s+([A-Za-z_][A-Za-z0-9_]*)\b", s)
        if m:
            filas.append({"ct": ct, "var": m.group(2), "estado": m.group(1)})
        if s.startswith("────") or s.startswith("variables de .env"):
            ct = None
    return filas


def rotar_plan(texto: str) -> dict:
    """`boveda.py rotar <n>` (ensayo) -> {plan: [{ct, servicio, ruta, var}], reinicios, error}."""
    plan = []
    for m in re.finditer(r"^\s+CT(\d+)\s+(\S+)\s+(/\S+)\s+([A-Z][A-Z0-9_]*)\s+→", texto, re.M):
        plan.append({"ct": int(m.group(1)), "servicio": m.group(2), "ruta": m.group(3), "var": m.group(4)})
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
