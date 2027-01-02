"""0.19.0: el .env de cada servicio frente a su plantilla, sin descifrar nada. Solo lectura.

Lo usa la comprobación nocturna (motor/nocturna.py). Antes solo miraba la fecha del fichero: decía «cambió fuera de la bóveda» y no qué,
y avisaba igual si alguien lo había vuelto a guardar tal cual. Aquí se compara variable por variable:

  - un ajuste (sin secreto) está en claro en la plantilla: se compara el valor;
  - un secreto, por su huella con pimienta (huellas.json), también dentro de un texto más largo (una dirección con su contraseña);
  - una variable de varias líneas (destino env_ml) solo se mira si está: su valor lo mira `verificacion/vivo.py`.

Salida, por servicio, con la forma de un ensayo (interpretes.ensayo): {"servicio", "ruta", "veredicto", "diff", "solo_ct", "solo_tpl",
"error"}. Solo NOMBRES de variables. Un Secret de Kubernetes no se mira aquí.
"""
from __future__ import annotations

import re

from ..conectores import operaciones as op
from . import datos as _datos
from . import huellas as _huellas
from . import registro, render
from .desplegador import desglosar

KUBERNETES = "/kubernetes/"
INI, FIN = "\ue000", "\ue001"                  # marcan el hueco de un secreto: uso privado de Unicode, no salen en un .env
HUECO = re.compile(f"{INI}([^{INI}{FIN}]*){FIN}")
NOMBRE = re.compile(r"(?=.{1,128}\Z)[A-Za-z_][A-Za-z0-9_.-]*")
TOPE_VALOR = 32 << 10
RARA = "(un nombre que no es normal)"         # el nombre lo escribe la máquina: si no parece una variable, no se repite


def _crudos(texto: str) -> dict:
    """{VAR: lo que hay tras el «=», sin tocar}. De una repetida, None: ya la cuenta `desglosar`."""
    out: dict = {}
    for l in texto.splitlines():
        if l.strip() and not l.lstrip().startswith("#") and "=" in l:
            k, v = l.split("=", 1)
            out[k.strip()] = None if k.strip() in out else v
    return out


def coincide(esperado: str, real: str, ind) -> bool:
    """¿Es `real` lo que dice la plantilla? Lo de alrededor, tal cual, y cada secreto por su huella."""
    nombres = HUECO.findall(esperado)
    if not nombres:
        return esperado == real
    fijos = re.split(f"{INI}[^{INI}{FIN}]*{FIN}", esperado)
    if len(real) > TOPE_VALOR or not real.startswith(fijos[0]):
        return False
    pos = len(fijos[0])
    for i, (n, sigue) in enumerate(zip(nombres, fijos[1:]), 1):
        # Dónde acaba este secreto lo dice su huella, no el primer separador: una contraseña puede llevar «:» o «@».
        huella, ultimo = (ind.secretos.get(n) or {}).get("huella"), i == len(nombres)
        cortes = [len(real) - len(sigue)] if ultimo else range(pos, len(real) + 1)
        fin = next((j for j in cortes if j >= pos and real.startswith(sigue, j) and _huellas.hp(real[pos:j], ind.pimienta) == huella), None)
        if fin is None:
            return False
        pos = fin + len(sigue)
    return pos == len(real)


def bloque(svc: str, ruta: str, real: str | None, d, ind) -> dict:
    """`real`: el texto del fichero en la máquina, o None si no existe."""
    b = {"servicio": svc, "ruta": ruta, "veredicto": "ERROR", "diff": [], "solo_ct": [], "solo_tpl": [], "error": ""}
    huecos = {n: f"{INI}{n}{FIN}" for n in ind.secretos}
    r = render.renderizar(svc, d, huecos or {"": ""})
    if r.rc != 0:
        return {**b, "error": "no se pudo preparar lo que iría en el fichero"}
    if real is None:
        return {**b, "veredicto": "NUEVO"}
    varias = set(render.lineas_env_ml(svc, d, huecos, []))
    al_dia = not any("otra versión" in p for p in ind.problemas)      # con huellas de otro vault, un secreto no se puede mirar
    local, remoto = desglosar(r.texto), desglosar(real)
    de_aqui, de_alli = _crudos(r.texto), _crudos(real)
    for k in sorted(set(local) & set(remoto)):
        if k in varias or INI in local[k] and not al_dia:
            continue
        if coincide(local[k], remoto[k], ind):
            continue
        # Un secreto que empieza o acaba en comillas o en un espacio: `desglosar` se las quita, y su huella es la del valor entero.
        if de_aqui.get(k) and de_alli.get(k) and INI in de_aqui[k] and coincide(de_aqui[k], de_alli[k], ind):
            continue
        b["diff"].append(k)
    b["solo_tpl"] = sorted(set(local) - set(remoto))
    b["solo_ct"] = sorted(set(remoto) - set(local))
    for campo in ("diff", "solo_tpl", "solo_ct"):
        b[campo] = list(dict.fromkeys(k if NOMBRE.fullmatch(k) else RARA for k in b[campo]))
    b["veredicto"] = "DIFF" if b["diff"] else "PARCIAL" if b["solo_tpl"] or b["solo_ct"] else "EQUIVALENTE"
    return b


def comparar(c, cts: list) -> dict:
    """{máquina: [bloques]}, de las que se piden y tienen servicios. Lo que no se puede leer sale con su `error`."""
    d, ind = _datos.datos(), _huellas.cargar_huellas()
    if not ind.pimienta or any("pimienta" in p for p in ind.problemas):
        raise ValueError("sin la pimienta de las huellas no se puede comparar")
    out: dict = {}
    for svc, e in registro.despliegues().items():
        ct, ruta = str(e["ct"]), e["env"]
        if ct not in cts or ruta.startswith(KUBERNETES):
            continue
        try:
            real = c.leer(c.lugar(ct), ruta).decode("utf-8", "replace")
        except op.NoExiste:
            real = None
        except Exception as x:  # noqa: BLE001 - lo que no contesta va en su sitio
            out.setdefault(ct, []).append({"servicio": svc, "ruta": ruta, "veredicto": "ERROR", "diff": [], "solo_ct": [], "solo_tpl": [],
                                           "error": f"no se pudo leer el fichero ({type(x).__name__})"})
            continue
        out.setdefault(ct, []).append(bloque(svc, ruta, real, d, ind))
    return out
