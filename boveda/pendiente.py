"""0.8.14 (I2 de docs/INTERFAZ-0.9.md): lo que hay que hacer, en una sola lista.

El Resumen la enseña entera, con un botón en cada cosa; la campana y el número del menú la cuentan; el mapa y las
pestañas de estado de Infraestructura, Servicios y Claves SSH pintan cada nodo, máquina o servicio con lo peor que
tiene. Antes cada cosa salía en Operaciones, en Diagnóstico o en las dos.

Cada elemento: {g: grave | leve | info, t: título, d: detalle (texto), acciones: [acción], en: "maq:K" | "svc:S" |
"nodo:N" | None, clave: para las pruebas}. Una acción es un enlace {url, texto} o un formulario {url, texto, post: True,
campos, confirmar, peligro}; con hoja=True se abre en una hoja. Ningún elemento lleva un valor: nombres y cuentas.

Se calcula sin preguntar a ningún nodo ni descifrar nada: el diario, la caché de simulaciones, la última
verificación, el mapa y, si se pide (`completo`, solo el Resumen), las huellas.
"""
from __future__ import annotations

import logging

from flask import url_for

from . import app as A
from . import infra as INF

log = logging.getLogger("boveda.pendiente")

ORDEN = {"grave": 0, "leve": 1, "info": 2}
PEOR = {"grave": 3, "leve": 2, "info": 1, "ok": 0}


def _enlace(url, texto, hoja=False, secundario=False):
    return {"url": url, "texto": texto, "hoja": hoja, "secundario": secundario}


def _form(url, texto, campos=None, confirmar=None, peligro=False, hoja=False, secundario=False):
    return {"url": url, "texto": texto, "post": True, "campos": campos or {}, "confirmar": confirmar,
            "peligro": peligro, "hoja": hoja, "secundario": secundario}


def _sigue(frase: str) -> str:
    """La frase detrás de dos puntos: en minúscula, salvo que empiece por el nombre de una variable (LOG_LEVEL)."""
    return frase if frase[1:2].isupper() else frase[:1].lower() + frase[1:]


def calcular(arbol: dict | None = None, completo: bool = False) -> list:
    """La lista entera, en el orden en que conviene hacerla. `completo` añade lo que cuesta un poco (las huellas):
    solo el Resumen lo pide."""
    a = arbol if arbol is not None else A.arbol()
    m = A.motor()
    abierta = A.desbloqueada()
    out: list = []

    def poner(g, t, d="", acciones=(), en=None, clave=""):
        out.append({"g": g, "t": t, "d": d, "acciones": list(acciones), "en": en, "clave": clave})

    # 1. Versión o datos por aceptar: hasta entonces, solo lectura.
    try:
        e = m.estado_motor()
        if not e.anclado:
            poner("grave", "Hay una versión o unos datos por aceptar",
                  f"Solo lectura hasta que lo revises: {e.motivo}.",
                  [_enlace(url_for("aceptar"), "Revisar y aceptar")], clave="aceptar")
    except Exception:                                   # noqa: BLE001 - la lista no tumba la portada
        log.exception("estado del motor")

    # 1b. 0.10.0: lo que hay fuera (novedades.py): cambios del repositorio sin traer y una versión nueva.
    try:
        from . import novedades as NOV
        nov = NOV.ver()
        if nov["detras"]:
            llega = NOV.que_llega() if completo else []
            que = f" Llega: {'; '.join(llega[:3])}{'…' if len(llega) > 3 or nov['detras'] > 3 else ''}." if llega else ""
            ver = _enlace(url_for("repositorio_web.pagina"), "Ver el repositorio", secundario=abierta)
            if nov["delante"]:
                poner("grave", "Las dos copias de los datos se han separado",
                      f"Aquí hay {nov['delante']} cambio(s) sin subir y en el repositorio {nov['detras']} que aquí no "
                      f"están. La bóveda no los mezcla sola: hay que recolocar unos encima de los otros.{que}", [ver],
                      clave="separadas")
            else:
                poner("leve", f"{nov['detras']} cambio(s) en el repositorio de datos sin traer",
                      "Tráelos antes de cambiar nada aquí: si no, las dos copias se separan. Después te enseña qué cambia y "
                      f"te pide aceptarlo.{que}",
                      ([_form(url_for("repositorio_web.traer"), "Traer")] if abierta else []) + [ver], clave="traer")
        if nov["version"]:
            poner("leve", f"Hay una versión nueva de la bóveda: {nov['version']['nueva']}",
                  f"Tienes la {nov['version']['actual']}. Antes de instalar se comprueba su firma.",
                  [_enlace(url_for("versiones_web.pagina"), "Ver e instalar")], clave="version")
    except Exception:                                   # noqa: BLE001
        log.exception("novedades")

    # 2. Operaciones a medias: hasta cerrarlas no se puede empezar otra.
    try:
        abiertas = A.ext("diario").abiertas()
    except Exception:                                   # noqa: BLE001
        abiertas = {}
    for op, o in abiertas.items():
        hechos = ", ".join(f"{k}: {v}" for k, v in (o.get("hechos") or {}).items()) or "sin pasos hechos todavía"
        acc = []
        if abierta:
            acc = [_form(url_for("reanudar"), "Reanudar", hoja=True,
                         confirmar="¿Reanudar? Las rotaciones cortadas se completan con OTRO valor en todos sus destinos."),
                   _form(url_for("cerrar_operacion", op=op), "Marcarla como resuelta", secundario=True, peligro=True,
                         confirmar="¿Marcarla como resuelta a mano? Solo si ya la has completado o deshecho.")]
        poner("grave", f"{o.get('tipo', 'Operación')} de {o.get('secreto', '?')} a medias",
              f"Desde {str(o.get('abierta', ''))[:16].replace('T', ' ')}. Hecho: {hechos}.", acc, clave="abierta")

    # 3. Las huellas (solo en el Resumen: las calcula el motor).
    if completo and not A.solo_lectura_motivo():
        try:
            _, huellas = m.huellas_comprobar()
            if huellas is not None and not huellas.get("ok"):
                problemas = "; ".join(str(p) for p in (huellas.get("problemas") or [])[:3]) or "no están al día"
                poner("leve", "Las huellas no están al día",
                      f"Sin ellas no se puede comparar lo que usa cada servicio: {problemas}.",
                      [_form(url_for("regenerar_huellas_post"), "Regenerar las huellas")] if abierta else [],
                      clave="huellas")
        except Exception:                               # noqa: BLE001
            log.exception("huellas")

    # 4. 0.17.0: lo que no cuadra, máquina por máquina (boveda/comparar.py): una cosa por máquina y su ficha para decidirla. Antes
    # eran tres listas (la simulación, lo que solo tiene la máquina y la comprobación de los destinos), a veces con lo mismo.
    try:
        desp = A.despliegues()
    except Exception:                                   # noqa: BLE001
        desp = {}
    from . import comparar as CMP
    ensayos, visto = A.ext("ensayos").leer(), A.ext("verificacion").leer()
    mapa = m.mapa() if desp else {}
    for ct in sorted({str(d["ct"]) for d in desp.values()}, key=lambda x: (len(x), x)):
        cosas = CMP.hallazgos(ct, ensayos.get(ct) or {}, visto["lugares"].get(ct) or {}, mapa)
        if not cosas:
            continue
        mq = a["maquinas"].get(ct)
        texto = (mq["texto"] + (f" · {mq['nombre']}" if mq.get("nombre") else "")) if mq else ct
        frases = [CMP.frase(x) for x in cosas]
        uno = cosas[0] if len(cosas) == 1 else {}
        acc = [_enlace(url_for("maquina", destino=ct), "Ver y decidir", secundario=uno.get("tipo") == "aplicar" and abierta)]
        if uno.get("tipo") == "aplicar" and abierta:        # solo hay una cosa y se sabe cuál: sin pasar por la ficha
            acc.insert(0, _form(url_for("entregar_ensayo"), "Ver y aplicar", {"ct": ct, "servicio": uno["svc"]}, hoja=True))
        poner("grave" if any(x["g"] == "grave" for x in cosas) else "leve",
              f"{texto}: {_sigue(frases[0])}" if uno else f"{texto}: {len(cosas)} cosas por decidir",
              "" if uno else ". ".join(frases[:4]) + ("…" if len(frases) > 4 else "."), acc, en=f"maq:{ct}", clave="diferencias")
    simulados = {(str(ct), b.get("servicio")) for ct, d in ensayos.items() for b in d.get("bloques", [])}
    nunca = sorted({(str(d["ct"]), n) for n, d in desp.items()} - simulados, key=lambda x: (len(x[0]), x[0], x[1]))
    if nunca:
        poner("leve", f"{len(nunca)} servicio(s) sin comparar nunca",
              "No se sabe si su fichero en la máquina coincide con lo que dice la bóveda: "
              + ", ".join(f"{svc} ({ct})" for ct, svc in nunca[:6]) + ("…" if len(nunca) > 6 else "") + ".",
              [_form(url_for("comparar_todas"), "Comparar todas")] if abierta else [], clave="sin_comparar")
        for ct, svc in nunca:
            poner("info", f"{svc}: sin comparar", "", [], en=f"svc:{svc}", clave="svc_sin_comparar")

    # 5. Lo de los sitios que no tienen servicios (un nodo, otra máquina) y una pasada entera que no terminó bien.
    v = A.ext("verificacion").get("todo")
    con = {str(d["ct"]) for d in desp.values()}
    malas = [f for f in (v or {}).get("graves") or [] if str(f.get("ct")) not in con]
    if malas:
        poner("grave", f"{len(malas)} destino(s) no tienen lo que dice la bóveda",
              ", ".join(f"{f.get('ct')} · {f.get('var')}" for f in malas[:5]) + ("…" if len(malas) > 5 else "")
              + ". Abre cada secreto: al rotarlo o cambiar su valor se vuelve a escribir.", [_form(url_for("comparar_todas"), "Comparar todas")], clave="destinos_distintos")
    callan = sorted({str(f.get("ct")) for f in (v or {}).get("sin_respuesta") or []} - con)
    if callan:
        poner("leve", f"{len(callan)} máquina(s) no respondieron al comparar",
              ", ".join(callan) + ": sus destinos quedan sin mirar. Si está apagada a propósito, no hay nada que hacer.",
              [_form(url_for("comparar_todas"), "Comparar todas")], clave="sin_respuesta")
    if v and v.get("rara"):
        poner("leve", "La última comparación no terminó bien", "No dice en qué sitio: vuelve a lanzarla.",
              [_form(url_for("comparar_todas"), "Comparar todas")], clave="comparacion_rara")

    # 6. Valores del vault sin secreto en el mapa.
    try:
        n_sobrantes = len(A.sobrantes())
    except Exception:                                   # noqa: BLE001
        n_sobrantes = 0
    if n_sobrantes:
        poner("leve", f"{n_sobrantes} valor(es) del vault sin secreto en el mapa",
              "Están cifrados pero ningún secreto los declara: quítalos o dales un secreto.",
              [_enlace(url_for("vault_sobrantes"), "Verlos")], clave="sobrantes")

    # 7. Máquinas que aún entran por el SSH del sistema.
    if abierta:
        try:
            from . import destinos as DS
            from . import destinos_web as DW
            migrar = DW._por_migrar(DS.cargar_seguro(A.cfg().estado))
        except Exception:                               # noqa: BLE001
            migrar = []
        if migrar:
            poner("leve", f"{len(migrar)} máquina(s) por migrar",
                  "Van todavía por el SSH del sistema, que se retira: dalas de alta como destino con el mismo nombre.",
                  [_enlace(url_for("destinos_web.pagina") + "#por-migrar", "Darlas de alta")], clave="migrar")

    # 7b. 0.16.2: nadie ha mirado nunca qué claves SSH abren las máquinas. No es un fallo: es lo que le falta a esa página.
    if completo and abierta and any(n["conectado"] for n in a["nodos"]):
        from . import quien_entra as QE
        if not QE.cargar(A.cfg().estado)[0]:
            poner("info", "Aún no se ha mirado qué claves SSH abren tus máquinas",
                  "Cada máquina dice qué claves tiene y a cuáles deja entrar. Solo se leen sus huellas: no cambia nada.",
                  [_form(url_for("vistas_web.claves_ssh_mirar"), "Mirar las claves")], clave="claves_sin_mirar")

    # 7c. 0.19.0: la comprobación nocturna encontró algo y no hay ningún canal: nadie se entera hasta que abre la bóveda.
    if completo and abierta:
        av = A.ext("avisos")
        halladas = len((av.leer().get("nocturna") or {}).get("hallazgos") or [])
        if halladas and not av.canales():
            poner("info", "No tienes ningún canal de aviso",
                  f"La última comprobación nocturna encontró {halladas} cosa{'s' if halladas > 1 else ''} y solo se ve al abrir la bóveda. Con un "
                  "canal (correo, Telegram o webhook) te llega.",
                  [_enlace(url_for("avisos_web.pagina"), "Añadir un canal")], clave="sin_canal")

    # 8. Propuestas de agentes y de personas.
    if abierta:
        from . import agentes_web as AW
        try:
            props = [p for p in A.ext("agentes").propuestas() if p["estado"] == "pendiente"]
        except Exception:                               # noqa: BLE001
            props = []
        for p in props:
            quien = (p.get("testigo") or {}).get("nombre", "?")
            # 0.10.0: con su nombre y contando en la campana: es algo que solo puedes hacer tú.
            poner("grave" if p.get("retenida") else "leve",
                  f"{quien} propone: {AW.resumen(p)}",
                  "Sospechosa: lleva un valor del vault. Ábrela y recházala." if p.get("retenida") else
                  "Mira qué cambia y decide. Hasta que lo confirmes no se guarda nada.",
                  [_enlace(url_for("agentes_web.propuesta_ver", pid=p["id"]), "Revisarla")], clave="propuesta")

    # 9. Una operación en curso (el cerrojo): no es un fallo, pero hasta que acabe no se puede empezar otra.
    try:
        ocupado = m.ocupado()
    except Exception:                                   # noqa: BLE001
        ocupado = None
    if ocupado:
        poner("info", "Hay una operación en curso", f"{ocupado}. Hasta que termine no se puede empezar otra.",
              clave="ocupado")

    out.sort(key=lambda x: ORDEN[x["g"]])
    return out


def visibles(lista: list) -> list:
    """Lo que sale en la lista del Resumen: las marcas de una caja del mapa sin título propio no."""
    return [x for x in lista if not x["clave"].startswith(("svc_", "maq_"))]


def contar(lista: list) -> int:
    """Lo que cuenta la campana: lo grave y lo que hay que revisar."""
    return sum(1 for x in visibles(lista) if x["g"] in ("grave", "leve"))


# ── El estado de cada caja: el color del mapa y las pestañas ────────────────────
NIVEL_ESTADO = {"error": "grave", "cambios": "leve", "sin_ensayar": "leve", "al_dia": "ok", "entregado": "ok",
                "sin_programas": "ok"}


def _peor(*niveles) -> str:
    return max(niveles, key=lambda n: PEOR.get(n, 0)) if niveles else "ok"


def niveles(arbol: dict, lista: list) -> dict:
    """{"maq:K" | "svc:S" | "nodo:N": grave | leve | ok}: lo peor de cada caja y de lo que tiene debajo."""
    por: dict = {}
    for x in lista:
        if x["en"]:
            g = "leve" if x["g"] == "info" else x["g"]
            por[x["en"]] = _peor(por.get(x["en"], "ok"), g)
    out: dict = {}
    for k, mq in arbol["maquinas"].items():
        nv = _peor(NIVEL_ESTADO.get(mq["estado"], "ok"), por.get(f"maq:{k}", "ok"))
        for p in mq["programas"]:
            ns = _peor(NIVEL_ESTADO.get(p["estado"], "ok"), por.get(f"svc:{p['svc']}", "ok"))
            out[f"svc:{p['svc']}"] = _peor(out.get(f"svc:{p['svc']}", "ok"), ns)
            nv = _peor(nv, ns)
        out[f"maq:{k}"] = nv
    for n in arbol["nodos"]:
        out[f"nodo:{n['nombre']}"] = _peor("ok" if n["conectado"] else "leve",
                                           *[out.get(f"maq:{mq['clave']}", "ok") for mq in n["maquinas"]])
    return out


def nivel_secreto(s: dict, hoy) -> str:
    """Hay que actuar si falta en el vault; revisar si no tiene destinos o lleva más de un año sin cambiar."""
    if not s.get("en_vault"):
        return "grave"
    if not s.get("destinos") or A.es_viejo(s, hoy):
        return "leve"
    return "ok"


def cuentas(items, nivel) -> dict:
    """Para las pestañas: {"": todos, "grave": n, "leve": n, "ok": n}."""
    items = list(items)
    c = {"": len(items), "grave": 0, "leve": 0, "ok": 0}
    for i in items:
        c[nivel(i)] = c.get(nivel(i), 0) + 1
    return c


def estado_valido(v: str) -> str:
    return v if v in ("grave", "leve", "ok") else ""


