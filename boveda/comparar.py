"""0.17.0: «Comparar», una sola cosa donde había cuatro.

La web tenía «Simular cambios», «Simular los pendientes», «Comprobar si alguno cambió» y «Comprobar los destinos ahora». Las cuatro
respondían a trozos de la misma pregunta: ¿tiene esta máquina lo que dice la bóveda? Comparar lo mira todo y deja UNA lista de cosas
por decidir:

  - el fichero de cada servicio frente a lo que escribiría la bóveda (el ensayo del desplegador);
  - lo que usa el proceso en marcha y los ficheros sueltos (motor/verificacion/vivo.py, por huellas);
  - de lo que no coincide, QUIÉN cambió: la máquina o la bóveda. Para saberlo se recuerda la huella de la última vez que las dos
    coincidían: la que siga teniéndola es la que no se ha movido. «Comprobar si alguno cambió» comparaba con la huella del día en
    que se importó, y tras rotar desde la bóveda decía «cambió en la máquina» sin que nadie la hubiera tocado.

En el estado de la bóveda (nombres y huellas con pimienta; ningún valor):

  comparaciones.json   {"version": 1, "todo": {"cuando", "ok"}, "lugares": {CT: {"cuando", "filas", "quien", "iguales", "noche"}}}

`noche` (0.19.0): los .env que miró la comprobación nocturna, {"cuando", "bloques"}, con la forma de un ensayo. Vale hasta que se vuelva a
comparar o a aplicar (`ultimo`).

Antes la comprobación de los destinos vivía en memoria y se perdía en cada reinicio.
"""
from __future__ import annotations

import concurrent.futures
import datetime
import json
import logging
import os
import pathlib
import re
import tempfile
import threading

from . import app as A
from . import infra as INF
from . import mapa_texto as MT
from . import seguridad as S

log = logging.getLogger("boveda.comparar")

FICHERO = "comparaciones.json"
A_LA_VEZ = 3                    # procesos del motor a la vez: la máquina de la bóveda es pequeña
MAX_QUIEN = 24                  # diferencias de las que se pregunta quién cambió; las demás salen sin decirlo
HUELLA = re.compile(r"[0-9a-f]{16}\Z")
LINEA_ENTERA = re.compile(r"\$\{SECRET:([a-z0-9_]+)\}\Z")
MAL_VIVO = ("DISTINTO", "RANCIO")
MAL_FICHERO = ("DISTINTO", "NO EXISTE", "NO CAPTURADO")


class Comparaciones:
    """Lo último que se comparó, por máquina. También responde a `.get("todo")`: el veredicto de la última pasada entera, con la
    forma de siempre (app.veredicto_verificacion), para el Resumen, las fichas y la API."""

    def __init__(self, fichero):
        self.fichero = pathlib.Path(fichero)
        self._lock = threading.Lock()

    def leer(self) -> dict:
        try:
            d = json.loads(self.fichero.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        lugares = d.get("lugares") if isinstance(d.get("lugares"), dict) else {}
        return {"version": 1, "todo": d.get("todo") if isinstance(d.get("todo"), dict) else None,
                "lugares": {str(k): v for k, v in lugares.items() if isinstance(v, dict)}}

    def lugar(self, ct) -> dict:
        return self.leer()["lugares"].get(str(ct)) or {}

    def get(self, clave, defecto=None):
        d = self.leer()
        if clave != "todo" or not d["todo"]:
            return defecto
        filas = [f for v in d["lugares"].values() for f in v.get("filas") or []]
        return {"cuando": d["todo"].get("cuando", ""), **A.veredicto_verificacion(d["todo"].get("ok") is True or self._arreglado(d, filas), filas)}

    @staticmethod
    def _arreglado(d: dict, filas: list) -> bool:
        """La pasada entera salió mal por unas filas que ya se han vuelto a comparar y están bien."""
        return d["todo"].get("motivos") is True and not any(f.get("estado") in A.VIVO_GRAVES + ("SIN RESPUESTA",) for f in filas)

    def guardar_filas(self, filas: list, cts=None, ok: bool | None = None) -> None:
        """Las filas de una pasada entera (`cts` None) o de unas máquinas. Lo que se sabía de quién cambió se conserva."""
        cuando = ahora_iso()
        por: dict = {}
        for f in filas:
            por.setdefault(str(f.get("ct")), []).append(f)
        with self._lock:
            d = self.leer()
            lugares = d["lugares"]
            for ct in ([str(c) for c in cts] if cts is not None else set(lugares) | set(por)):
                lugares[ct] = {**lugares.get(ct, {}), "cuando": cuando, "filas": por.get(ct, [])}
            if cts is None:
                d["todo"] = {"cuando": cuando, "ok": ok is True,
                             "motivos": any(f.get("estado") in A.VIVO_GRAVES + ("SIN RESPUESTA",) for f in filas)}
            self._escribir(d)

    def guardar_quien(self, ct, quien: dict, iguales: dict) -> None:
        with self._lock:
            d = self.leer()
            d["lugares"][str(ct)] = {**d["lugares"].get(str(ct), {}), "quien": quien, "iguales": iguales}
            self._escribir(d)

    def guardar_noche(self, ct, bloques: list) -> None:
        with self._lock:
            d = self.leer()
            d["lugares"][str(ct)] = {**d["lugares"].get(str(ct), {}), "noche": {"cuando": ahora_iso(), "bloques": bloques}}
            self._escribir(d)

    def _escribir(self, d: dict) -> None:
        """Con el cerrojo ya tomado."""
        self.fichero.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.fichero.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
                os.fchmod(f.fileno(), 0o600)
            os.replace(tmp, self.fichero)
        except BaseException:
            pathlib.Path(tmp).unlink(missing_ok=True)
            raise


def ahora_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _momento(iso) -> float:
    try:
        return datetime.datetime.fromisoformat(str(iso)).timestamp()
    except ValueError:
        return 0.0


def ultimo(ensayo: dict, lugar: dict) -> dict:
    """Lo más reciente que se sabe de los ficheros de una máquina: el ensayo, o lo que miró después la comprobación nocturna."""
    noche = lugar.get("noche") or {}
    if not noche.get("bloques") or _momento(noche.get("cuando")) <= max(_momento(ensayo.get("cuando")), _momento(ensayo.get("entregado"))):
        return ensayo
    vistos = {b.get("servicio") for b in noche["bloques"]}
    return {"cuando": noche["cuando"], "bloques": noche["bloques"] + [b for b in ensayo.get("bloques") or []
                                                                      if b.get("servicio") not in vistos and b.get("veredicto") != "ERROR"]}


# ── comparar ─────────────────────────────────────────────────────────────────
def resumen(pendientes: list) -> dict:
    """La línea de «Comparar todas» del Resumen, con la misma cuenta que su lista de pendientes."""
    v = A.ext("verificacion").get("todo")
    de = {k: [x for x in pendientes if x["clave"] == k] for k in ("diferencias", "destinos_distintos", "sin_respuesta", "comparacion_rara")}
    n = len(de["diferencias"])
    partes = ([f"{n} máquina{'s' if n > 1 else ''} con algo por decidir"] if n else []) + [x["t"] for k in list(de)[1:] for x in de[k]]
    if partes:
        nivel = "grave" if any(x["g"] == "grave" for xs in de.values() for x in xs) else "leve"
        return {"nivel": nivel, "titulo": "; ".join(partes), "cuando": v["cuando"] if v else "", "v": v}
    if not v:
        return {"nivel": "nada", "titulo": "Las máquinas aún no se han comparado con la bóveda", "cuando": "", "v": None}
    return {"nivel": "ok", "titulo": "Las máquinas tienen lo que dice la bóveda", "cuando": v["cuando"], "v": v}


def etiquetas(arbol: dict) -> dict:
    """{máquina: (texto, clase)} de las que tienen servicios, para su fila en una lista: «igual», «2 por decidir» o «sin comparar»."""
    ensayos, visto, mapa = A.ext("ensayos").leer(), A.ext("verificacion").leer()["lugares"], A.motor().mapa()
    out = {}
    for k, m in arbol["maquinas"].items():
        if not m["programas"]:
            continue
        lugar = visto.get(k) or {}
        ensayo = ultimo(ensayos.get(k) or {}, lugar)
        if not ensayo.get("bloques") and not lugar.get("filas"):
            out[k] = ("sin comparar", "")
            continue
        cosas = hallazgos(k, ensayo, lugar, mapa)
        out[k] = (f"{len(cosas)} por decidir", "mal" if any(x["g"] == "grave" for x in cosas) else "ojo") if cosas else ("igual", "ok")
    return out


def una(ct) -> tuple:
    """Compara una máquina -> (Resultado, bloques) del ensayo. El ensayo va primero: si el nodo tenía una configuración vieja, él
    se la manda, y sin ella lo vivo de un servicio nuevo saldría «sin respuesta»."""
    r, bloques = A.ensayar(ct)
    m = A.motor()
    _, filas = m.verificar(ct=ct)
    A.ext("verificacion").guardar_filas(filas, [ct])
    quien_cambio(m, ct, bloques, filas)
    return r, bloques


def todas(cts: list) -> tuple:
    """Compara todas: los ensayos, de tres en tres, a la vez que la pasada entera de lo vivo. -> (Resultado de lo vivo, filas)."""
    m, clave = A.motor(), A.g.sesion.clave()
    cts = list(dict.fromkeys(cts))
    topo, conectados = INF.leer_topologia(A.cfg().datos), A.nodos_conectados()
    primeros, vistos = [], set()
    for ct in cts:                      # uno de cada nodo, por delante: es el que le manda su configuración si la tiene vieja
        n = INF.nodo_de(ct, topo, conectados) or str(ct)
        if n not in vistos:
            vistos.add(n)
            primeros.append(ct)
    hechos = {ct: m.ensayo(ct, clave) for ct in primeros}
    with concurrent.futures.ThreadPoolExecutor(A_LA_VEZ) as ex:
        vivo = ex.submit(m.verificar)
        resto = {ct: ex.submit(m.ensayo, ct, clave) for ct in cts if ct not in hechos}
        hechos |= {ct: f.result() for ct, f in resto.items()}
        r, filas = vivo.result()
    A.ext("verificacion").guardar_filas(filas, ok=r.ok)
    for ct in cts:
        _, bloques = A.guardar_ensayo(ct, *hechos[ct])
        quien_cambio(m, ct, bloques, [f for f in filas if str(f.get("ct")) == str(ct)])
    return r, filas


def _huella_boveda(huellas: dict, seccion: str, nombre: str) -> str:
    h = huellas.get(A.clave_en_vault(nombre, seccion))
    h = h.get("huella") if isinstance(h, dict) else None
    return h if isinstance(h, str) and HUELLA.match(h) else ""


def sin_comillas(valor: str) -> str:
    """El valor de una línea de la plantilla, como lo lee el motor de la máquina (adopcion.valor_env): sin una comilla en cada borde."""
    for q in ('"', "'"):
        valor = valor[:-1] if valor.endswith(q) else valor
        valor = valor[1:] if valor.startswith(q) else valor
    return valor


def quien_cambio(m, ct, bloques: list, filas: list) -> None:
    """De cada variable que no coincide y es un secreto entero o un ajuste (0.19.0), quién se movió. Se guarda {clave: {secreto, seccion,
    huella, quien, ajuste}} con clave «SERVICIO:VARIABLE» o «fichero:SECRETO», y quien: maquina | boveda | los_dos | no_se_sabe."""
    try:
        mapa, pim = m.mapa(), A.pimienta_bytes()
        huellas = (m.huellas() or {}).get("secretos") or {}
        iguales = dict(A.ext("verificacion").lugar(ct).get("iguales") or {})
        mirar = []                                      # [(clave, secreto, sección, ruta, variable, tipo, huella de la bóveda)]
        for b in bloques:
            svc, ruta = str(b.get("servicio")), str(b.get("ruta") or "")
            if b.get("veredicto") in ("ERROR", "NUEVO", "?") or b.get("error") or ruta.startswith("/kubernetes/"):
                continue
            for linea in (m.plantilla(svc) or "").splitlines():
                var, hay, valor = linea.partition("=")
                s = LINEA_ENTERA.match(valor.strip())
                if linea.startswith("#") or not hay or not s and ("${SECRET:" in valor or not pim):
                    continue
                var, n = var.strip(), s.group(1) if s else ""
                seccion = (MT.seccion_de(mapa, n) if n else "") or "services"
                nuestra = _huella_boveda(huellas, seccion, n) if n else S.hp(sin_comillas(valor), pim)
                if var in (b.get("diff") or []):
                    mirar.append((f"{svc}:{var}", n, seccion, ruta, var, "env_key", nuestra))
                elif var not in (b.get("solo_tpl") or []):
                    iguales[f"{svc}:{var}"] = nuestra
        for f in filas:
            if f.get("tipo") != "fichero":
                continue
            n, seccion = str(f.get("var")), MT.seccion_de(mapa, str(f.get("var")))
            c = captura(mapa, n)
            if f.get("estado") == "OK" and seccion:
                iguales[f"fichero:{n}"] = _huella_boveda(huellas, seccion, n)
            elif f.get("estado") in MAL_FICHERO and len(c) == 4 and str(c[0]) == str(ct) and c[1] in ("fichero", "fichero_b64"):
                mirar.append((f"fichero:{n}", n, seccion, c[2], "", c[1], _huella_boveda(huellas, seccion, n)))

        def preguntar(x):
            _, info = m.huella_captura(ct, x[3], x[4], x[2], x[5])
            return info.get("huella") if info.get("ok") else ""
        quien = {}
        with concurrent.futures.ThreadPoolExecutor(A_LA_VEZ) as ex:
            de_la_maquina = list(ex.map(preguntar, mirar[:MAX_QUIEN]))
        for (clave, n, seccion, ruta, var, _, nuestra), suya in zip(mirar, de_la_maquina):
            antes = iguales.get(clave) or (_al_importar(mapa, n, ct, ruta) if n else "")
            if not (suya and nuestra and antes):
                q = "no_se_sabe"
            elif suya == antes:
                q = "boveda"
            else:
                q = "maquina" if nuestra == antes else "los_dos"
            quien[clave] = {"secreto": n, "seccion": seccion, "huella": suya or "", "quien": q, **({} if n else {"ajuste": True})}
        A.ext("verificacion").guardar_quien(ct, quien, {k: v for k, v in iguales.items() if v})
    except Exception:                                   # noqa: BLE001 - sin esto la diferencia se ve igual, sin decir quién cambió
        log.exception("quién cambió en %s", ct)


def captura(mapa: dict, nombre: str) -> list:
    e = (mapa.get(MT.seccion_de(mapa, nombre) or "") or {}).get(nombre)
    c = e.get("captura") if isinstance(e, dict) else None
    return c if isinstance(c, list) else []


def _al_importar(mapa: dict, nombre: str, ct, ruta: str) -> str:
    """La huella del día en que se importó de esa misma máquina y fichero: entonces las dos tenían lo mismo."""
    c = captura(mapa, nombre)
    if len(c) < 4 or str(c[0]) != str(ct) or str(c[2]) != ruta:
        return ""
    h = ((mapa[MT.seccion_de(mapa, nombre)][nombre].get("origen") or {}).get("huella")) or ""
    return h if isinstance(h, str) and HUELLA.match(h) else ""


# ── lo que hay que decidir ───────────────────────────────────────────────────
def hallazgos(ct, ensayo: dict | None = None, lugar: dict | None = None, mapa: dict | None = None) -> list:
    """Lo que no cuadra en una máquina, según lo último que se comparó (no pregunta a nadie). Cada cosa:

      {"tipo", "g": grave | leve, "svc", "vars", y según el tipo: secreto, seccion, huella, los_dos, captura, motivo, dueno}

      maquina       un secreto cambió en la máquina: hay que decir cuál es el bueno
      ajuste        0.19.0: lo mismo con un ajuste (un valor que no es secreto)
      aplicar       la bóveda tiene algo que la máquina aún no: ver y aplicar (`nuestro`: se sabe que es un cambio de la bóveda)
      solo_ct       la máquina tiene variables que la bóveda no conoce
      reiniciar     el fichero está bien y el servicio sigue con lo de antes (`dueno`: lo reinicia una persona)
      fichero       un fichero suelto no tiene lo que dice la bóveda
      error         no se pudo comparar · sin_respuesta: la máquina no contestó
    """
    ct = str(ct)
    lugar = lugar if lugar is not None else A.ext("verificacion").lugar(ct)
    ensayo = ultimo(ensayo if ensayo is not None else (A.ext("ensayos").leer().get(ct) or {}), lugar)
    mapa = mapa if mapa is not None else A.motor().mapa()
    desp = {n: d for n, d in A.despliegues(mapa).items() if str(d["ct"]) == ct}
    quien, antes_igual = lugar.get("quien") or {}, lugar.get("iguales") or {}
    out, iguales = [], set()

    def poner(tipo, g, svc="", vars_=(), **k):
        out.append({"tipo": tipo, "g": g, "svc": svc, "vars": list(vars_), **k})

    for b in ensayo.get("bloques") or []:
        svc = str(b.get("servicio"))
        if svc not in desp and b.get("veredicto") != "ERROR":
            continue
        if b.get("veredicto") == "ERROR" or b.get("error"):
            poner("error", "grave", svc if svc in desp else "", motivo=str(b.get("error") or "no se pudo leer"))
            continue
        if b.get("veredicto") in INF.AL_DIA:
            iguales.add(svc)
            continue
        pendientes, nuestro = [], b.get("veredicto") != "NUEVO"
        for var in b.get("diff") or []:
            q = quien.get(f"{svc}:{var}") or {}
            if q.get("quien") in ("maquina", "los_dos") and q.get("ajuste"):
                poner("ajuste", "leve", svc, [var], huella=q.get("huella") or "", los_dos=q["quien"] == "los_dos")
            elif q.get("quien") in ("maquina", "los_dos"):
                poner("maquina", "leve", svc, [var], **_de(q, mapa, ct))
            else:
                pendientes.append(var)
                nuestro = nuestro and q.get("quien") == "boveda"
        for var in b.get("solo_tpl") or []:
            pendientes.append(var)
            nuestro = nuestro and f"{svc}:{var}" not in antes_igual         # si ya la tuvo, alguien la ha quitado de allí
        if pendientes or b.get("veredicto") == "NUEVO":
            poner("aplicar", "leve", svc, pendientes, nuevo=b.get("veredicto") == "NUEVO", entregado=bool(ensayo.get("entregado")), nuestro=nuestro)
        if b.get("solo_ct"):
            poner("solo_ct", "leve", svc, b["solo_ct"])
        elif not pendientes and not b.get("diff") and b.get("veredicto") != "NUEVO":    # cambia algo que el desglose no nombra
            poner("aplicar", "leve", svc, [], nuevo=False, entregado=bool(ensayo.get("entregado")))

    de_quien: dict = {}
    en_otro_fichero = set()                      # (servicio, nombre): no van en el .env, así que lo que toca es escribirlos
    for e in (x for s in ("services", "infrastructure") for x in (mapa.get(s) or {}).values() if isinstance(x, dict)):
        for d in e.get("destinos") or []:
            if isinstance(d, dict) and str(d.get("ct")) == ct and d.get("servicio") in desp:
                nombre = str(d.get("var") or d.get("clave") or d.get("formato"))
                de_quien.setdefault(nombre, set()).add(d["servicio"])
                if d.get("formato") and d["formato"] != "env_ml":
                    en_otro_fichero.add((d["servicio"], nombre))
    viejas: dict = {}
    for f in lugar.get("filas") or []:
        var, estado = str(f.get("var")), f.get("estado")
        if estado == "SIN RESPUESTA":
            if not any(x["tipo"] in ("sin_respuesta", "error") for x in out):
                poner("sin_respuesta", "leve")
        elif f.get("tipo") == "fichero" and estado in MAL_FICHERO:
            q = quien.get(f"fichero:{var}") or {"secreto": var}
            if q.get("quien") in ("maquina", "los_dos"):
                poner("maquina", "leve", "", [], **_de(q, mapa, ct))
            else:
                poner("fichero", "grave", "", [], secreto=var, falta=estado != "DISTINTO")
        elif f.get("tipo") == "env" and estado in MAL_VIVO:
            for svc in de_quien.get(var, set()) & iguales:       # si su fichero no coincide, lo que toca es aplicar
                viejas.setdefault(svc, set()).add(var)
    for svc, vs in sorted(viejas.items()):
        fuera = sorted(v for v in vs if (svc, v) in en_otro_fichero)
        if fuera:
            poner("aplicar", "leve", svc, fuera, nuevo=False, entregado=False)
        if len(fuera) == len(vs):
            continue
        poner("reiniciar", "leve", svc, sorted(vs - set(fuera)), dueno=desp[svc].get("reinicio") == "ninguno")
    out.sort(key=lambda x: (x["g"] != "grave", ["error", "maquina", "ajuste", "fichero", "aplicar", "solo_ct", "reiniciar", "sin_respuesta"].index(x["tipo"])))
    return out


def por_servicio(cosas: list) -> dict:
    """{servicio: (texto, clase)} de los que tienen algo por decidir, para su fila. Lo más grave de cada uno."""
    textos = {"error": ("no se pudo comparar", "mal"), "maquina": ("cambió en la máquina", "ojo"),
              "ajuste": ("cambió en la máquina", "ojo"), "aplicar": ("sin aplicar", "ojo"),
              "solo_ct": ("tiene variables sin guardar", "ojo"), "reiniciar": ("falta reiniciarlo", "ojo")}
    out: dict = {}
    for x in cosas:
        if x["svc"] and x["tipo"] in textos:
            out.setdefault(x["svc"], textos[x["tipo"]])
    return out


def frase(x: dict) -> str:
    """Una cosa por decidir, en una frase sin punto final. Es lo que sale en el Resumen y encabeza su fila en la ficha."""
    vs = ", ".join(x["vars"][:4]) + ("…" if len(x["vars"]) > 4 else "")
    t = x["tipo"]
    if t == "maquina":
        return f"{x['secreto']} cambió en la máquina" + (" y también en la bóveda" if x["los_dos"] else "")
    if t == "ajuste":
        return f"{vs} de {x['svc']} se cambió a mano en la máquina" + (" y también en la bóveda" if x["los_dos"] else "")
    if t == "aplicar":
        if x["nuevo"]:
            return f"El fichero de {x['svc']} aún no existe"
        return f"{x['svc']} tiene cambios de la bóveda sin aplicar" + (f" ({vs})" if vs else "")
    if t == "solo_ct":
        n = len(x["vars"])
        return f"{x['svc']} tiene {f'{n} variables' if n > 1 else 'una variable'} que la bóveda no conoce ({vs})"
    if t == "reiniciar":
        return f"{x['svc']} sigue usando el valor de antes ({vs})"
    if t == "fichero":
        return f"Falta el fichero de {x['secreto']}" if x["falta"] else f"El fichero de {x['secreto']} tiene otro valor"
    if t == "error":
        return f"No se pudo comparar{' ' + x['svc'] if x['svc'] else ''}: {x['motivo']}"
    return "No contestó al mirar lo que usan sus servicios"


def _de(q: dict, mapa: dict, ct: str) -> dict:
    """Lo que hace falta para ofrecer «El de la máquina»: que la bóveda sepa leerlo de ahí y guardarlo."""
    n, c = q["secreto"], captura(mapa, q["secreto"])
    suya = bool(c) and str(c[0]) == ct and A.capturable(c, MT.seccion_de(mapa, n) or "")
    return {"secreto": n, "huella": q.get("huella") or "", "los_dos": q.get("quien") == "los_dos", "captura": suya and bool(q.get("huella"))}


def estado(ct, svc: str = "") -> dict:
    """La línea de estado de una máquina, o de uno de sus servicios: {"nivel", "titulo", "cuando", "cosas"}."""
    lugar = A.ext("verificacion").lugar(ct)
    ensayo = ultimo(A.ext("ensayos").leer().get(str(ct)) or {}, lugar)
    bloques = [b for b in ensayo.get("bloques") or [] if not svc or b.get("servicio") in (svc, "(ninguno)", "?")]
    if not bloques and (svc or not lugar.get("filas")):     # con la bóveda cerrada solo se mira lo que tienen los sitios: también cuenta
        return {"nivel": "nada", "titulo": "Aún no se ha comparado con la máquina" if svc else "Aún no se ha comparado con la bóveda",
                "cuando": "", "cosas": []}
    cuando = ensayo.get("cuando") or lugar.get("cuando") or ""
    cosas = [x for x in hallazgos(ct, ensayo, lugar) if not svc or x["svc"] == svc or not x["svc"] and x["tipo"] in ("error", "sin_respuesta")]
    if not cosas:
        return {"nivel": "ok", "titulo": "Igual que en la máquina" if svc else "Todo coincide con la bóveda",
                "cuando": cuando, "cosas": []}
    return {"nivel": "grave" if any(x["g"] == "grave" for x in cosas) else "leve",
            "titulo": f"{len(cosas)} cosa{'s' if len(cosas) != 1 else ''} por decidir", "cuando": cuando, "cosas": cosas}
