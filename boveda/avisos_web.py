"""Configuración › Avisos (0.9.0) y la comprobación nocturna (A10). Ver boveda/avisos.py.

Dar de alta un canal, comprobarlo con el código que manda, probarlo, quitarlo y elegir la hora de la comprobación
nocturna: todo pide la sesión desbloqueada y queda en la auditoría (sin secretos: el tipo, el nombre y a dónde llega).
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import threading

from flask import Blueprint, render_template, request, url_for

from . import app as A
from . import avisos as AV

bp = Blueprint("avisos_web", __name__)
log = logging.getLogger("boveda")

# Si un fichero entregado cambió después de la última vez que la bóveda lo entregó o lo simuló (con este margen, por
# los relojes de las máquinas), se avisa. Una operación abierta hace más de esto, también.
MARGEN = 120
A_MEDIAS_VIEJA = 3600
VISTO = A.VIVO_GRAVES + ("OK", "PENDIENTE")        # estados de algo que sí se ha podido mirar


def _pagina(codigo: int = 200, **extra):
    av = A.ext("avisos")
    d = av.leer()
    return render_template("avisos.html", canales=av.canales(), hora=d.get("hora", ""), nocturna=d.get("nocturna"),
                           registro=av.registro(20), tipos=AV.TIPOS, campos=AV.CAMPOS, eventos=AV.EVENTOS,
                           migas=[("Configuración", url_for("vistas_web.configuracion"))], **extra), codigo


@bp.get("/configuracion/avisos")
@A.requiere_desbloqueo
def pagina():
    # Se elige el tipo con un botón y solo se enseña su formulario (?tipo=correo|telegram|webhook).
    tipo = request.args.get("tipo", "")
    return _pagina(tipo_elegido=tipo if tipo in AV.TIPOS else "")


@bp.post("/configuracion/avisos/alta")
@A.requiere_desbloqueo
def alta():
    tipo = request.form.get("tipo", "")
    campos = {k: request.form.get(k, "") for k, _ in AV.CAMPOS.get(tipo, ())}
    try:
        canal, ok, motivo = A.ext("avisos").anadir(tipo, request.form.get("nombre", ""), campos, A.por())
    except AV.Error as e:
        return _pagina(400, error=str(e), tipo_elegido=tipo)
    A.auditar("avisos-canal-alta", canal=canal["id"], tipo=tipo, nombre=canal["nombre"],
              resultado="ok" if ok else "fallo")
    if not ok:
        return _pagina(502, error=f"Canal guardado, pero el código no salió: {motivo}. Corrige el canal (quítalo y "
                                  "dalo de alta otra vez) o pide otro código.", esperando=canal["id"])
    return _pagina(mensaje=f"Te hemos mandado un código por «{canal['nombre']}». Escríbelo aquí para empezar a usarlo.",
                   esperando=canal["id"])


def _cid() -> str:
    cid = request.form.get("canal", "")
    return cid if AV.ID.fullmatch(cid) else ""


@bp.post("/configuracion/avisos/comprobar")
@A.requiere_desbloqueo
def comprobar():
    cid = _cid()
    try:
        A.ext("avisos").comprobar(cid, request.form.get("codigo", ""))
    except AV.Error as e:
        A.auditar("avisos-canal-codigo-fallido", canal=cid or "?")
        return _pagina(400, error=str(e), esperando=cid)
    c = A.ext("avisos").canal(cid)
    A.auditar("avisos-canal-comprobado", canal=cid, tipo=AV.TIPOS[c["tipo"]], nombre=c["nombre"])
    return _pagina(mensaje=f"«{c['nombre']}» comprobado: desde ahora los avisos salen también por él.")


@bp.post("/configuracion/avisos/codigo")
@A.requiere_desbloqueo
def codigo():
    cid = _cid()
    try:
        ok, motivo = A.ext("avisos").mandar_codigo(cid)
    except AV.Error as e:
        return _pagina(404, error=str(e))
    if not ok:
        return _pagina(502, error=f"El código no salió: {motivo}.", esperando=cid)
    return _pagina(mensaje="Código nuevo enviado: el anterior ya no vale.", esperando=cid)


@bp.post("/configuracion/avisos/probar")
@A.requiere_desbloqueo
def probar():
    cid = _cid()
    try:
        ok, motivo = A.ext("avisos").probar(cid)
    except AV.Error as e:
        return _pagina(404, error=str(e))
    A.auditar("avisos-canal-prueba", canal=cid, resultado="ok" if ok else "fallo")
    if not ok:
        return _pagina(502, error=f"La prueba no salió: {motivo}.")
    return _pagina(mensaje="Prueba enviada: mira si ha llegado.")


@bp.post("/configuracion/avisos/quitar")
@A.requiere_desbloqueo
def quitar():
    cid = _cid()
    try:
        c = A.ext("avisos").canal(cid)
        A.ext("avisos").quitar(cid, A.por())
    except AV.Error as e:
        return _pagina(404, error=str(e))
    A.auditar("avisos-canal-quitar", canal=cid, tipo=c["tipo"], nombre=c["nombre"])
    return _pagina(mensaje=f"«{c['nombre']}» quitado. Se avisó por todos los canales, también por él.")


@bp.post("/configuracion/avisos/hora")
@A.requiere_desbloqueo
def hora():
    h = request.form.get("hora", "").strip()
    try:
        A.ext("avisos").poner_hora(h)
    except AV.Error as e:
        return _pagina(400, error=str(e))
    A.auditar("avisos-hora", hora=h or "sin comprobación")
    return _pagina(mensaje=f"Comprobación nocturna a las {h}." if h else "Comprobación nocturna apagada.")


@bp.post("/configuracion/avisos/nocturna")
@A.requiere_desbloqueo
def nocturna_ahora():
    hallazgos = comprobacion_nocturna()
    A.auditar("avisos-nocturna", hallazgos=len(hallazgos))
    return _pagina(mensaje="Comprobación hecha: " + (f"{len(hallazgos)} cosa(s) que mirar, ya avisadas."
                                                     if hallazgos else "todo contesta y nada cambió fuera."))


# ── A10: la comprobación nocturna ─────────────────────────────────────────────────────────────────────

def _epoch(iso) -> float:
    try:
        return _dt.datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _version(texto: str) -> tuple:
    return tuple(int(x) for x in texto.split(".")) if re.fullmatch(r"[0-9]+(\.[0-9]+)*", texto or "") else ()


def _env_de_noche(crudo, cts: list) -> dict:
    """{máquina: [bloques]} de lo que comparó el motor (motor/sin_clave.py), sin lo que no se pudo leer: eso no desmiente lo que ya se sabía."""
    out = {}
    for ct, bloques in (crudo.items() if isinstance(crudo, dict) else ()):
        buenos = [b for b in bloques if isinstance(b, dict) and not b.get("error") and b.get("veredicto") != "ERROR"]
        if ct in cts and buenos:
            out[ct] = buenos
    return out


def _comparar_de_noche(env: dict, hallazgos: list) -> list:
    """Guarda lo que se ha visto de cada máquina y quién cambió. -> las filas de lo que usa cada servicio en marcha."""
    from . import comparar as CMP
    m, visto = A.motor(), A.ext("verificacion")
    filas = []
    try:
        r, filas = m.verificar()
        if not filas and not r.ok:                      # no ha mirado nada: guardarlo borraría lo de la última vez
            raise ValueError((r.texto or "").strip()[-200:])
        visto.guardar_filas(filas, ok=r.ok)
    except Exception:                                   # noqa: BLE001 - lo demás de la noche sigue
        log.exception("nocturna: lo que usa cada servicio")
        hallazgos.append("No se pudo mirar lo que usa cada servicio en marcha: pulsa «Comparar todas» en el Resumen.")
    for ct, bloques in env.items():
        visto.guardar_noche(ct, bloques)
        CMP.quien_cambio(m, ct, bloques, [f for f in filas if str(f.get("ct")) == ct])
    return filas


def _ya_comparado(ct: str, ruta: str, env: dict, filas: list) -> bool:
    """¿Se ha mirado esta noche lo que lleva ese fichero? Entonces su fecha no dice nada nuevo: si algo no coincide, sale con su nombre. Un
    fichero suelto puede cambiar por lo suyo (las rutas de un proxy) sin que lo de la bóveda se toque."""
    if any(b.get("ruta") == ruta for b in env.get(ct, [])):
        return True
    nombres = set()
    mapa = A.motor().mapa()
    for n, e in ((str(n), e) for s in A.S.SECCIONES for n, e in (mapa.get(s) or {}).items() if isinstance(e, dict)):
        for d in e.get("destinos") or []:
            if isinstance(d, dict) and str(d.get("ct")) == ct and d.get("fichero") == ruta:
                nombres.add(frozenset({n, str(d.get("var") or d.get("clave") or d.get("formato"))}))
    vistas = {str(f.get("var")) for f in filas if str(f.get("ct")) == ct and f.get("estado") in VISTO}
    return bool(nombres) and all(x & vistas for x in nombres)


def comprobacion_nocturna() -> list:
    """Nodos y destinos que no contestan o tienen un receptor anterior, lo que cambió fuera de la bóveda, operaciones que
    siguen a medias y personas o passkeys nuevas. Si hay algo, sale por los canales. -> la lista de lo encontrado (textos).

    0.19.0: lo que cambió se dice con su nombre, y queda guardado como si se hubiera pulsado «Comparar»: sale en el Resumen y en la
    ficha de la máquina. Sigue sin la identidad: los ajustes se comparan en claro y los secretos, por su huella. Hasta entonces solo se
    miraba la fecha del fichero; ahora la fecha vale para lo que no se sabe comparar."""
    from . import comparar as CMP
    from .conectores import orden_forzada as of
    av = A.ext("avisos")
    ahora = _dt.datetime.now().astimezone()
    hallazgos, mirado = [], {"nodos": 0, "destinos": 0, "maquinas": 0, "ficheros": 0, "servicios": 0}
    ensayos = A.ext("ensayos").leer()
    try:
        vigentes = {str(d["ct"]) for d in A.despliegues().values() if isinstance(d, dict) and "ct" in d}
    except Exception:                                   # noqa: BLE001 - sin registro, se mira lo que se simuló
        vigentes = set(ensayos)
    cts = sorted(c for c in ensayos if c in vigentes)
    try:
        r = A.motor().nocturna(cts)
        datos = json.loads(r.texto.splitlines()[0]) if r.texto else {}
        if not isinstance(datos, dict) or "error" in datos or not r.ok:
            raise ValueError(datos.get("error") if isinstance(datos, dict) else "")
    except Exception as e:                              # noqa: BLE001
        hallazgos.append(f"No se pudo hacer la comprobación: {str(e)[:200] or type(e).__name__}.")
        datos = {}
    propia = _version(of.RECEPTOR_AL_DIA)
    for clase, nombre_clase in (("nodos", "El nodo"), ("destinos", "El destino")):
        for n, x in sorted((datos.get(clase) or {}).items()):
            mirado[clase] += 1
            if not x.get("ok"):
                hallazgos.append(f"{nombre_clase} {n} no contesta ({str(x.get('motivo', '?'))[:120]}).")
            elif x.get("receptor") and _version(x["receptor"]) < propia:
                hallazgos.append(f"{nombre_clase} {n} tiene el receptor {x['receptor']} y esta bóveda trae el "
                                 f"{of.VERSION_RECEPTOR}: vuelve a pegar su orden de alta para ponerlo al día.")
    env = _env_de_noche(datos.get("env"), cts)
    filas = _comparar_de_noche(env, hallazgos) if datos else []
    mirado["servicios"] = sum(len(bloques) for bloques in env.values())
    for ct, x in sorted((datos.get("ficheros") or {}).items()):
        mirado["maquinas"] += 1
        if not x.get("ok"):
            if env.get(ct):                             # sus servicios sí se han podido comparar: la fecha no hace falta
                continue
            hallazgos.append(f"{ct}: no se pudieron mirar sus ficheros ({str(x.get('motivo', '?'))[:120]}).")
            continue
        e = ensayos.get(ct) or {}
        base = max(_epoch(e.get("entregado")), _epoch(e.get("cuando")))
        for ruta, cuando in sorted((x.get("ficheros") or {}).items()):
            mirado["ficheros"] += 1
            if cuando is None:
                hallazgos.append(f"{ct}: ya no está {ruta}, que entrega la bóveda. Simula {ct} para ver qué.")
            elif base and cuando > base + MARGEN and not _ya_comparado(ct, ruta, env, filas):
                try:
                    fecha = _dt.datetime.fromtimestamp(cuando).astimezone().strftime("%d-%m %H:%M")
                except (OverflowError, OSError, ValueError):
                    # La fecha la da la máquina: una imposible tumbaba la comprobación de TODAS (auditoría 2026-12).
                    fecha = "con una fecha imposible: mira esa máquina"
                hallazgos.append(f"{ct}: {ruta} cambió fuera de la bóveda ({fecha}). Simula {ct} para ver qué.")
    for ct in cts:
        if env.get(ct) or any(str(f.get("ct")) == ct for f in filas):
            # Un cambio hecho en la bóveda que falta aplicar ya sale en el Resumen: no es algo que avisar de noche.
            hallazgos += [f"{ct}: {CMP.frase(x)}." for x in CMP.hallazgos(ct) if not x.get("nuestro")]
    for op, o in sorted(A.ext("diario").abiertas().items()):
        if o.get("tipo") != A.TIPO_ENTREGA and ahora.timestamp() - _epoch(o.get("abierta")) > A_MEDIAS_VIEJA:
            hallazgos.append(f"Sigue a medias una operación «{o.get('tipo', '?')}» desde {o.get('abierta', '?')}: "
                             "reanúdala o márcala como resuelta en el Resumen.")
    try:
        hallazgos += av.personas(A.ext("acceso").cuentas_y_passkeys())
    except Exception:                                   # noqa: BLE001
        log.exception("nocturna: personas")
    av.marcar_nocturna(ahora, hallazgos, mirado)
    if hallazgos:
        av.avisar("nocturna", "La comprobación nocturna encontró:\n- " + "\n- ".join(hallazgos))
    return hallazgos


def nocturna_si_toca(app, en_hilo: bool = True) -> None:
    """La llama el hilo de servidor.py cada pocos segundos. Hace la comprobación una vez al día, pasada su hora, en un
    hilo propio (puede tardar minutos y ese hilo también purga las sesiones). Se apunta el día ANTES de empezar: si
    falla, no se repite cada pocos segundos; se avisa del fallo."""
    if app.extensions["boveda"].get("instalando"):
        return
    av = app.extensions["boveda"].get("avisos")
    ahora = _dt.datetime.now().astimezone()
    if av is None or not av.toca_nocturna(ahora):
        return
    av.marcar_nocturna(ahora, [], {"en_curso": True})

    def hacer():
        from flask import g
        with app.app_context():
            g.quien = "nocturna"
            try:
                comprobacion_nocturna()
            except Exception:                           # noqa: BLE001 - el hilo no puede morir sin decirlo
                log.exception("comprobación nocturna")
                av.marcar_nocturna(ahora, ["La comprobación falló: mira el registro de la bóveda."], {})
                av.avisar("nocturna", "La comprobación nocturna falló: mira el registro de la bóveda.")
    if en_hilo:
        threading.Thread(target=hacer, name="nocturna", daemon=True).start()
    else:
        hacer()
