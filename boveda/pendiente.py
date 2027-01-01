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
ALINEADOS = ("IDENTICO", "EQUIVALENTE")


def _enlace(url, texto, hoja=False, secundario=False):
    return {"url": url, "texto": texto, "hoja": hoja, "secundario": secundario}


def _form(url, texto, campos=None, confirmar=None, peligro=False, hoja=False, secundario=False):
    return {"url": url, "texto": texto, "post": True, "campos": campos or {}, "confirmar": confirmar,
            "peligro": peligro, "hoja": hoja, "secundario": secundario}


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
                      f"Sin ellas «Comprobar los destinos» no puede dar veredicto: {problemas}.",
                      [_form(url_for("regenerar_huellas_post"), "Regenerar las huellas")] if abierta else [],
                      clave="huellas")
        except Exception:                               # noqa: BLE001
            log.exception("huellas")

    # 4. Máquinas cuya última simulación no cuadró, y servicios que nunca se han simulado.
    try:
        vigentes = {(str(d["ct"]), n) for n, d in A.despliegues().items()}
    except Exception:                                   # noqa: BLE001
        vigentes = set()
    ensayos = A.ext("ensayos").leer()
    simulados = set()
    for ct, d in sorted(ensayos.items()):
        malos = []
        for b in d.get("bloques", []):
            if (str(ct), b.get("servicio")) not in vigentes:
                continue
            simulados.add((str(ct), b.get("servicio")))
            if b.get("veredicto") not in ALINEADOS:
                malos.append(b)
        mq = a["maquinas"].get(str(ct))
        texto = mq["texto"] if mq else str(ct)
        if malos and not d.get("entregado"):
            error = any(b.get("veredicto") == "ERROR" or b.get("error") for b in malos)
            poner("grave" if error else "leve",
                  f"{texto}: {'errores' if error else 'cambios sin aplicar'} en {', '.join(b.get('servicio', '?') for b in malos)}",
                  "La última simulación no coincide con lo que hay en la máquina: revísala y aplica.",
                  [_form(url_for("entregar_ensayo"), "Simular cambios", {"ct": str(ct)}, hoja=True)],
                  en=f"maq:{ct}", clave="diferencias")
        elif malos:
            poner("leve", f"{texto}: aplicado después de simular",
                  "Se entregó después de la última simulación: simula otra vez para confirmar que ya coincide.",
                  [_form(url_for("entregar_ensayo"), "Simular cambios", {"ct": str(ct)}, hoja=True)],
                  en=f"maq:{ct}", clave="entregado")
        solo = sorted({v for b in d.get("bloques", []) for v in (b.get("solo_ct") or [])
                       if (str(ct), b.get("servicio")) in vigentes})
        if solo and abierta:
            poner("leve", f"{texto}: {len(solo)} variable(s) solo en la máquina",
                  "La bóveda no las conoce y la próxima entrega las quitaría: impórtalas o quítalas de la máquina.",
                  [_enlace(url_for("adoptar", ct=str(ct)), "Importarlas")], en=f"maq:{ct}", clave="importar")
    nunca = sorted(vigentes - simulados, key=lambda x: (len(x[0]), x[0], x[1]))
    if nunca:
        poner("leve", f"{len(nunca)} servicio(s) sin simular nunca",
              "No se sabe si su fichero en la máquina coincide con lo que entregaría la bóveda: "
              + ", ".join(f"{svc} ({ct})" for ct, svc in nunca[:6]) + ("…" if len(nunca) > 6 else "") + ".",
              [_form(url_for("simular_pendientes"), "Simular los pendientes")] if abierta else [], clave="sin_simular")
        for ct, svc in nunca:
            poner("info", f"{svc}: sin simular", "", [], en=f"svc:{svc}", clave="svc_sin_simular")

    # 5. La última comprobación de los destinos.
    v = A.ext("verificacion").get("todo")
    if v and (v.get("graves") or v.get("rara")):
        # 0.9.12: solo lo que no coincide de verdad. Lo que no se puede comprobar desde aquí no es una diferencia.
        malas = v.get("graves") or []
        poner("grave", "La última comprobación de los destinos encontró diferencias",
              (", ".join(f"{f.get('ct')} · {f.get('var')}: {f.get('estado')}" for f in malas[:5])
               + ("…" if len(malas) > 5 else "") + ".") if malas
              else "La comprobación no terminó bien y no dice en qué destino: vuelve a lanzarla.",
              [_form(url_for("verificar"), "Comprobar los destinos ahora")], clave="verificacion")
        for ct in sorted({str(f.get("ct")) for f in malas}):
            if ct in a["maquinas"]:
                poner("info", "Diferencias en la comprobación", "", [], en=f"maq:{ct}", clave="maq_verificacion")
    if v and v.get("sin_respuesta"):
        cts = sorted({str(f.get("ct")) for f in v["sin_respuesta"]})
        poner("leve", f"{len(cts)} máquina(s) no respondieron a la comprobación",
              ", ".join(cts) + ": sus destinos quedan sin comprobar. Si está apagada a propósito, no hay nada que hacer.",
              [_form(url_for("verificar"), "Comprobar los destinos ahora")], clave="verificacion_sin_respuesta")
        for ct in cts:
            if ct in a["maquinas"]:
                poner("info", "No respondió a la comprobación", "", [], en=f"maq:{ct}", clave="maq_verificacion")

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
                  [_form(url_for("vistas_web.claves_ssh_mirar"), "Mirar las claves", hoja=True)], clave="claves_sin_mirar")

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


