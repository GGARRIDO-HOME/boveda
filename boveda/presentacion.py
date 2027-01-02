"""Cómo se leen en la web las fechas y los registros (0.4.16, fase 3 de la interfaz).

Los registros guardan la hora en ISO 8601 con zona (`2026-11-25T21:28:13+00:00`). La web la enseña legible
(«25 nov 2026, 22:28») en la hora local del servidor, dentro de un `<time datetime>` con la original: el navegador
(confirmar.js) la pasa a la hora de quien mira. Lo que no es una fecha ISO sale tal cual: nunca rompe una página.

La Actividad junta el diario de operaciones y la auditoría de la web en una sola línea de tiempo, por días, con el
nombre de cada acción para las personas y su código al lado (el que sale en los ficheros de registro).
"""
from __future__ import annotations

import datetime

from markupsafe import Markup

MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

# Acciones de la auditoría de la web y operaciones del diario, como se leen. Lo que no está aquí sale con los
# guiones cambiados por espacios.
NOMBRE_ACCION = {
    "acceso": "Vio una página", "acceso-entrada": "Entró en la web", "acceso-salida": "Salió de la web", "acceso-fallo": "Entrada fallida",
    "acceso-contrasena": "Cambió la contraseña de acceso", "acceso-passkey-alta": "Añadió una passkey",
    "acceso-passkey-baja": "Quitó una passkey", "acceso-cerrar-sesiones": "Cerró las otras sesiones",
    "acceso-reautenticacion-fallo": "Confirmación de identidad fallida", "sesion-caducada": "La sesión caducó",
    "desbloqueo": "Abrió la bóveda", "desbloqueo-fallido": "Frase incorrecta al abrir",
    "desbloqueo-limitado": "Demasiados intentos de abrir", "bloqueo": "Cerró la bóveda",
    "alta": "Creó un secreto", "retirar": "Retiró un secreto", "revelar": "Vio un valor",
    "revelar-fallido": "No pudo ver un valor", "revelar-sin-frase": "Intentó ver un valor sin frase",
    "valor-ensayo": "Ensayó un valor nuevo", "valor-cambiado": "Cambió un valor",
    "rotar-ensayo": "Ensayó una rotación", "rotar": "Rotó un secreto", "rotar-entregada": "Entregó una rotación",
    "buscar-copias": "Buscó copias de un secreto", "asignar": "Asignó un secreto a una variable",
    "ensayo": "Ensayó una entrega", "entregar": "Entregó a una máquina", "verificar": "Comprobó los destinos",
    "programa-nuevo": "Añadió un programa", "programa-ensayo": "Ensayó un cambio de programa",
    "programa-valor": "Cambió un valor de configuración", "programa-retirar": "Retiró un programa",
    "programa-mover": "Movió un programa", "programa-datos": "Cambió los datos de un programa",
    "destino-ensayo": "Ensayó un destino", "adoptar": "Adoptó variables de un CT", "quedarse-maquina": "Se quedó con el valor de la máquina", "quedarse-ajuste": "Se quedó con el ajuste de la máquina",
    "commit": "Guardó los cambios", "commit-rechazado": "Guardado rechazado", "subir": "Subió a la copia remota",
    "aceptar-motor": "Aceptó la versión y los datos", "aceptar-motor-fallido": "No pudo aceptar la versión",
    "cerrar-operacion": "Marcó resuelta una operación", "reanudar": "Reanudó una operación",
    "marcar-bd": "Marcó una base de datos", "nodo-conectar": "Conectó un nodo", "nodo-quitar": "Quitó un nodo",
    "nodo-configurar": "Envió la configuración a un nodo", "nodo-oferta-descartada": "Descartó un nodo ofrecido",
    "testigo-crear": "Creó un testigo de agente", "testigo-revocar": "Revocó un testigo de agente",
    "canal-lan-abrir": "Abrió el canal de agentes en la red local", "canal-lan-cerrar": "Cerró el canal de agentes de la red local",
    "agente-codigo": "Creó un código para conectar un agente", "agente-codigo-anular": "Anuló un código de conexión",
    "agente-conectado": "Un agente se conectó por primera vez",
    "miembro-invitar": "Invitó a una persona", "miembro-enlace": "Dio otro enlace a una persona", "miembro-papel": "Cambió lo que puede hacer una persona",
    "miembro-quitar": "Quitó a una persona", "miembros-sin-frase": "Quiso cambiar a una persona sin la frase",
    "frase-propia": "Puso su propia frase", "frase-propia-fallo": "No pudo cambiar su frase",
    "papel-insuficiente": "Intentó algo que su papel no permite",
    "propuesta-de-persona": "Propuso un cambio", "propuesta-de-persona-rechazada": "Mandó una propuesta con el valor de un secreto",
    "propuesta-aprobar": "Aprobó una propuesta", "propuesta-rechazar": "Rechazó una propuesta",
    "propuesta-retirar": "Retiró su propuesta", "propuesta-cerrar": "Cerró una propuesta", "propuesta-aplicar": "Aplicó una propuesta",
    "propuesta-ensayo": "Ensayó una propuesta", "propuesta-recaida": "Propuesta retenida",
    "comparar": "Comparó con las máquinas", "secreto-ficha": "Cambió los datos de un secreto",
    "claves-mirar": "Miró las claves SSH de las máquinas", "clave-conocida": "Reconoció una clave SSH como suya",
    "clave-desconocida": "Dijo que una clave SSH ya no es suya",
    "versiones-actualizar": "Buscó versiones nuevas", "arranque": "Creó la bóveda",
    "arranque-ancla": "Ancló la bóveda recién creada", "arranque-rechazado": "Creación rechazada",
    "instalar-paso": "Paso de la instalación", "instalar-codigo-ok": "Código de instalación aceptado",
    "instalar-codigo-no-valido": "Código de instalación no válido",
    "instalar-kit-descargado": "Descargó el kit de rescate",
}
VISITAS = ("acceso",)
NOMBRE_EVENTO = {"abrir": "empieza", "paso": "paso", "cerrar": "termina", "redespliegue": "redespliegue"}
NOMBRE_CAMPO = {"secreto": "secreto", "destino": "destino", "ct": "máquina", "servicio": "programa",
                "svc": "programa", "var": "variable", "estado": "estado", "resultado": "resultado", "por": "por",
                "tipo": "tipo", "nodo": "nodo", "motivo": "motivo", "nombre": "nombre", "op": "operación", "cts": "máquinas", "ruta": "página"}


def _a_fecha(valor) -> datetime.datetime | None:
    if isinstance(valor, datetime.datetime):
        d = valor
    else:
        try:
            d = datetime.datetime.fromisoformat(str(valor).strip())
        except (TypeError, ValueError):
            return None
    try:
        return (d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)).astimezone()
    except (OverflowError, ValueError, OSError):            # una fecha en el extremo del rango
        return None


def dia_de(valor) -> datetime.date | None:
    """El día de una fecha: `2026-08-27` (como `rotado` en el mapa) tal cual, sin pasar por la zona; una fecha con
    hora, en la hora local. Lo que no es una fecha: None."""
    if isinstance(valor, datetime.date) and not isinstance(valor, datetime.datetime):
        return valor
    texto = str(valor or "").strip()
    if len(texto) == 10:
        try:
            return datetime.date.fromisoformat(texto)
        except ValueError:
            return None
    d = _a_fecha(texto) if texto else None
    return d.date() if d else None


def dia(valor) -> Markup:
    """0.5.1: `<time>` con solo el día («27 ago 2026»), para las fechas sin hora; sin fecha: «sin fecha» (no «nunca»,
    que se confunde con «No se cambia nunca»)."""
    d = dia_de(valor)
    if d is None:
        return Markup('<span class="suave">sin fecha</span>') if not str(valor or "").strip() else Markup("{}").format(valor)
    return Markup('<time datetime="{iso}">{txt}</time>').format(iso=d.isoformat(),
                                                             txt=f"{d.day} {MESES[d.month - 1]} {d.year}")


def fecha_texto(valor, con_anio: bool = True) -> str:
    d = _a_fecha(valor)
    if d is None:
        return str(valor or "")
    dia = f"{d.day} {MESES[d.month - 1]}" + (f" {d.year}" if con_anio else "")
    return f"{dia}, {d:%H:%M}"


def fecha(valor) -> Markup:
    """`<time>` legible de una fecha ISO; lo que no lo es, tal cual (escapado)."""
    d = _a_fecha(valor)
    if d is None:
        return Markup("{}").format(valor or "")
    return Markup('<time datetime="{iso}" data-local="fecha">{txt}</time>').format(
        iso=d.isoformat(timespec="seconds"), txt=fecha_texto(d))


def hace(valor) -> Markup:
    """0.17.0: cuánto hace de una fecha con hora («hace 5 min», «hace 3 h», «hace 2 días»); al pasar por encima, la fecha."""
    d = _a_fecha(valor) if valor else None
    if d is None:
        return Markup("")
    s = max(0, (datetime.datetime.now(datetime.timezone.utc) - d).total_seconds())
    if s < 60:
        txt = "hace un momento"
    elif s < 3600:
        txt = f"hace {int(s // 60)} min"
    elif s < 86400:
        txt = f"hace {int(s // 3600)} h"
    else:
        txt = f"hace {int(s // 86400)} día{'s' if s >= 172800 else ''}"
    return Markup('<time datetime="{iso}" title="{f}">{txt}</time>').format(iso=d.isoformat(timespec="seconds"),
                                                                             f=fecha_texto(d), txt=txt)


def hora(valor) -> Markup:
    d = _a_fecha(valor)
    if d is None:
        return Markup("{}").format(valor or "")
    return Markup('<time datetime="{iso}" data-local="hora">{txt}</time>').format(
        iso=d.isoformat(timespec="seconds"), txt=f"{d:%H:%M}")


def dia_texto(valor, hoy: datetime.date | None = None) -> str:
    d = _a_fecha(valor)
    if d is None:
        return "Sin fecha"
    hoy = hoy or datetime.datetime.now().astimezone().date()
    if d.date() == hoy:
        return "Hoy"
    if d.date() == hoy - datetime.timedelta(days=1):
        return "Ayer"
    return f"{d.day} {MESES[d.month - 1]} {d.year}"


def nombre_accion(codigo) -> str:
    c = str(codigo or "")
    return NOMBRE_ACCION.get(c) or (c.replace("-", " ").replace("_", " ").capitalize() if c else "—")


def linea_de_tiempo(diario: list, auditoria: list, ver: str = "todo", buscar: str = "",
                    hoy: datetime.date | None = None, visitas: bool = False) -> list:
    """[(día, [entrada])], ver `sucesos`."""
    return agrupar(sucesos(diario, auditoria, ver, buscar, visitas), hoy)


def sucesos(diario: list, auditoria: list, ver: str = "todo", buscar: str = "", visitas: bool = False) -> list:
    """[entrada] filtradas, la más reciente primero. entrada = {cuando, origen ("operacion"|"web"), titulo, codigo,
    quien, pares: [(campo, valor)]}. `ver`: todo | operaciones | web. `buscar`: texto en cualquier campo.
    Las páginas vistas (`acceso`, una por petición) solo salen con `visitas`: taparían lo demás."""
    filas = []
    diario = [e for e in diario if isinstance(e, dict)]            # una línea dañada no tumba la página
    auditoria = [e for e in auditoria if isinstance(e, dict)]
    # Los pasos y el cierre de una operación no repiten su tipo: se toma del evento que la abrió.
    tipos = {str(e.get("op")): e.get("tipo") for e in diario if e.get("tipo") and e.get("op")}
    if ver in ("todo", "operaciones"):
        for e in diario:
            op = str(e.get("op") or "")
            evento = str(e.get("evento") or "")
            tipo = e.get("tipo") or tipos.get(op)
            titulo = nombre_accion(tipo) if tipo else "Operación"
            if evento:
                titulo = f"{titulo} ({NOMBRE_EVENTO.get(evento, evento)})"
            pares = [(NOMBRE_CAMPO.get(k, k), str(e[k])) for k in ("secreto", "destino", "estado", "resultado")
                     if e.get(k) not in (None, "", "-")]
            filas.append({"cuando": e.get("cuando"), "origen": "operacion", "titulo": titulo,
                          "codigo": op, "quien": str(e.get("por") or ""), "pares": pares,
                          "menor": evento in ("paso", "cerrar")})
    if ver in ("todo", "web"):
        for e in auditoria:
            if e.get("accion") in VISITAS and not visitas:
                continue
            pares = [(NOMBRE_CAMPO.get(k, k), ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v))
                     for k, v in e.items()
                     if k not in ("cuando", "quien", "accion") and v not in (None, "")]
            filas.append({"cuando": e.get("cuando"), "origen": "web", "titulo": nombre_accion(e.get("accion")),
                          "codigo": str(e.get("accion") or ""), "quien": str(e.get("quien") or ""), "pares": pares,
                          "menor": False})
    q = buscar.strip().lower()
    if q:
        filas = [f for f in filas if q in " ".join([f["titulo"], f["codigo"], f["quien"]]
                                                   + [f"{k} {v}" for k, v in f["pares"]]).lower()]
    filas.sort(key=lambda f: (_a_fecha(f["cuando"]) or datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc)), reverse=True)
    return filas


def agrupar(filas: list, hoy: datetime.date | None = None) -> list:
    """[(día, [entrada])] en el orden de `filas`."""
    dias: list = []
    for f in filas:
        d = dia_texto(f["cuando"], hoy)
        if not dias or dias[-1][0] != d:
            dias.append((d, []))
        dias[-1][1].append(f)
    return dias


def fecha_epoch(segundos) -> Markup:
    try:
        return fecha(datetime.datetime.fromtimestamp(int(segundos), datetime.timezone.utc))
    except (TypeError, ValueError, OverflowError, OSError):
        return Markup("")


def registrar(app) -> None:
    app.jinja_env.filters.update(fecha=fecha, hora=hora, fecha_texto=fecha_texto, fecha_epoch=fecha_epoch, dia=dia,
                                 hace=hace)
