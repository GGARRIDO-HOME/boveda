"""El asistente de instalación en cuatro etapas (0.4.5): lo que ve quien instala.

Por dentro siguen los diez pasos de siempre (boveda/instalacion.py y boveda/pasos_recuperacion.py), cada uno con su
comprobación y repetible si algo falla a mitad. Las etapas solo los agrupan para que la persona haga lo mínimo:

  1. Tu identidad   comprobaciones y quién entra (solos; solo se ven si fallan) + la frase y la clave de rescate
  2. Tus datos      empezar de cero, conectar un repo que ya tienes o importar
  3. Preparar       la frase una vez y «¿usarás nodos de Proxmox?»: pimienta, clave de firma y huellas, seguidos
  4. Tu kit         descargarlo y confirmar que está guardado: después, anclar y terminar, solos

Cada etapa hace sus pasos con `instalacion.ejecutar_paso`, el mismo camino que la página de cada paso: se apuntan en
el diario igual y ninguno se salta lo que exige. Si uno falla, la etapa para ahí, dice cuál y por qué, y al volver a
pulsar sigue desde el que falta. La frase no se guarda entre etapas: se pide en «Tu identidad» y otra vez en
«Preparar» (también sirve para comprobar que la recuerdas antes de que haga falta de verdad).
"""
from dataclasses import dataclass

from flask import abort, g, redirect, request, url_for

from . import instalacion as INS


@dataclass(frozen=True)
class Etapa:
    nombre: str
    titulo: str
    pasos: tuple          # nombres de los pasos internos, en orden
    todos_seguidos: bool  # True: un envío hace todos los que faltan; False: solo el primero que falta


ETAPAS = (
    Etapa("identidad", "Tu identidad", ("comprobaciones", "quien_entra", "identidad"), False),
    Etapa("datos", "Tus datos", ("datos",), False),
    Etapa("preparar", "Preparar la bóveda", ("pimienta", "claves_nodos", "huellas"), True),
    Etapa("kit", "Tu kit de recuperación", ("kit", "anclar", "terminar"), True),
)


def etapa_por_nombre(nombre: str) -> Etapa | None:
    return next((e for e in ETAPAS if e.nombre == nombre), None)


def _estado(ctx) -> dict:
    """{nombre de paso: hecho} de todos los pasos registrados."""
    return {f["paso"].nombre: f["hecho"] for f in INS._estado_de_pasos(ctx)}


def _hecha(etapa: Etapa, estado: dict) -> bool:
    return all(estado.get(n, False) for n in etapa.pasos)


def _primera_pendiente(estado: dict) -> Etapa:
    return next((e for e in ETAPAS if not _hecha(e, estado)), ETAPAS[-1])


def _vista(s, etapa: Etapa, ctx, codigo: int = 200, resultados: list | None = None, extra: dict | None = None,
           estado: dict | None = None):
    if estado is None:
        estado = _estado(ctx)
    i = ETAPAS.index(etapa)
    bloqueada = any(not _hecha(e, estado) for e in ETAPAS[:i])
    pendientes = [n for n in etapa.pasos if not estado.get(n, False)]
    pasos = {n: INS.paso_por_nombre(n) for n in etapa.pasos}
    vistas = {n: {**p.vista(ctx), "hecho": estado.get(n, False)} for n, p in pasos.items() if p is not None}
    siguiente = ETAPAS[i + 1] if i + 1 < len(ETAPAS) else None
    return INS._pagina("instalar_etapa.html", codigo, csrf=s.csrf, etapa=etapa, numero=i + 1, total=len(ETAPAS),
                       etapas=ETAPAS, hechas={x.nombre: _hecha(x, estado) for x in ETAPAS}, estado=estado,
                       hecha=_hecha(etapa, estado), bloqueada=bloqueada,
                       pendiente=pendientes[0] if pendientes else None, pasos=pasos, vistas=vistas,
                       siguiente=siguiente, resultados=resultados or [], extra=extra or {},
                       accion=url_for("instalar.etapa_post", nombre=etapa.nombre))


def etapas():
    s = INS._exigir_autorizada()
    if s is None:
        return redirect(url_for("instalar.inicio"))
    ctx = INS.Ctx(INS._cfg(), g.quien)
    return redirect(url_for("instalar.etapa", nombre=_primera_pendiente(_estado(ctx)).nombre))


def etapa(nombre):
    s = INS._exigir_autorizada()
    if s is None:
        return redirect(url_for("instalar.inicio"))
    e = etapa_por_nombre(nombre)
    if e is None:
        abort(404)
    return _vista(s, e, INS.Ctx(INS._cfg(), g.quien))


def _formulario(etapa: Etapa) -> dict:
    form = request.form.to_dict()
    # «Preparar»: la casilla de nodos. Sin marcar, el paso de la clave de firma se pospone (retomable después).
    if etapa.nombre == "preparar" and form.get("nodos") != "si":
        form["accion"] = "posponer"
    return form


def etapa_post(nombre):
    s = INS._exigir_autorizada()
    INS._csrf_o_403(s)
    e = etapa_por_nombre(nombre)
    if e is None:
        abort(404)
    cfg = INS._cfg()
    ctx = INS.Ctx(cfg, g.quien, form=_formulario(e))
    estado = _estado(ctx)
    i = ETAPAS.index(e)
    if any(not _hecha(x, estado) for x in ETAPAS[:i]):
        return _vista(s, e, ctx, codigo=409,
                      resultados=[("Antes", False, "Antes de esta etapa hay que terminar las anteriores.")])
    resultados, extra, codigo = [], {}, 200
    for n in e.pasos:
        p = INS.paso_por_nombre(n)
        if p is None or p.comprobar(ctx):
            continue
        previos = [q for q in INS.PASOS if q.orden < p.orden]
        if not all(q.comprobar(ctx) for q in previos):
            resultados.append((p.titulo, False, "Falta un paso anterior."))
            codigo = 409
            break
        r = INS.ejecutar_paso(ctx, p)
        resultados.append((p.titulo, r.ok, r.mensaje))
        extra.update(r.extra or {})
        if not r.ok:
            codigo = 400
            break
        estado = {**estado, n: True}
        if not e.todos_seguidos:
            break
    # La página se pinta con el estado ya sabido, SIN volver a preguntar al ayudante: tras «terminar», el ayudante
    # espera unos segundos y reinicia esta web; si la web le preguntaba otra vez, esperaba a su propio reinicio y
    # moría sin contestar (502 de Tailscale en /instalar/etapa/kit, visto en la instalación real de la 0.4.5).
    return _vista(s, e, ctx, codigo=codigo, resultados=resultados, extra=extra, estado=estado)


INS.bp.add_url_rule("/etapas", endpoint="etapas", view_func=etapas, methods=["GET"])
INS.bp.add_url_rule("/etapa/<nombre>", endpoint="etapa", view_func=etapa, methods=["GET"])
INS.bp.add_url_rule("/etapa/<nombre>", endpoint="etapa_post", view_func=etapa_post, methods=["POST"])
