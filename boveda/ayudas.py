"""Los textos de ayuda de la web (0.4.14): el botón «ⓘ» junto a una opción abre un modal con qué es, qué elegir si
dudas y qué pasa si te equivocas. Así la página no se llena de explicaciones.

Los textos viven en `ayudas.yaml` (una clave por opción, `pagina.opcion` o `glosario.termino`) y son del repo,
nunca de quien usa la web. Una plantilla pone `{{ ayuda("programa.reinicio") }}`: sale el botón, y al final de
la página (base.html) el `<dialog>` de cada clave usada, una sola vez aunque se repita. Sin JavaScript, el botón
es un enlace a `/ayuda#clave`, la página con todas.

Una clave que no existe es un error de programación: lo detecta `tests/test_ayudas.py` antes de que llegue a nadie.
En producción no se rompe la página: el botón no sale.
"""
from __future__ import annotations

import functools
import pathlib

import yaml
from flask import g, url_for
from markupsafe import Markup

FICHERO = pathlib.Path(__file__).with_name("ayudas.yaml")
CAMPOS = ("titulo", "que", "dudas", "cuidado")


@functools.lru_cache(maxsize=1)
def todas() -> dict:
    datos = yaml.safe_load(FICHERO.read_text(encoding="utf-8")) or {}
    return {str(k): {c: str(v.get(c, "")).strip() for c in CAMPOS} for k, v in datos.items() if isinstance(v, dict)}


def ancla(clave: str) -> str:
    return "ayuda-" + clave.replace(".", "-").replace("_", "-")


def boton(clave: str, etiqueta: str = "") -> Markup:
    """El «ⓘ» de `clave`. `etiqueta`: de qué opción es, para quien usa lector de pantalla (por defecto, el título)."""
    a = todas().get(clave)
    if a is None:
        return Markup("")
    usadas = g.setdefault("ayudas_usadas", [])
    if clave not in usadas:
        usadas.append(clave)
    nombre = etiqueta or a["titulo"]
    return Markup('<a class="info" href="{u}#{a}" data-ayuda="{a}" role="button" aria-haspopup="dialog" '
                  'aria-label="Qué es: {n}" title="Qué es: {n}">i</a>').format(u=url_for("ayuda"), a=ancla(clave),
                                                                               n=nombre)


def usadas() -> list:
    """[(ancla, texto)] de las claves que ha pedido esta página, en orden: base.html pinta sus `<dialog>`."""
    return [(ancla(c), todas()[c]) for c in g.get("ayudas_usadas", []) if c in todas()]


TUTORIALES = pathlib.Path(__file__).with_name("tutoriales.yaml")


@functools.lru_cache(maxsize=1)
def tutoriales() -> list:
    """0.9.11: los tutoriales paso a paso de /ayuda, por pestañas del menú (tutoriales.yaml, del repo). Cada uno:
    {pestana, titulo, que_es, vistas: [{nombre, que}], acciones: [{id, titulo, cuando, pasos: [..], resultado}]}.
    Lo que no tiene esa forma no sale (lo vigila tests/test_0911_interfaz.py)."""
    try:
        datos = yaml.safe_load(TUTORIALES.read_text(encoding="utf-8")) or []
    except OSError:
        return []
    out = []
    for p in datos if isinstance(datos, list) else []:
        if not isinstance(p, dict) or not p.get("pestana") or not p.get("titulo"):
            continue
        vistas = [{"nombre": str(v.get("nombre", "")), "que": str(v.get("que", ""))}
                  for v in p.get("vistas") or [] if isinstance(v, dict) and v.get("nombre")]
        acciones = [{"id": str(x["id"]), "titulo": str(x.get("titulo", "")), "cuando": str(x.get("cuando") or ""),
                     "pasos": [str(s) for s in x.get("pasos") or [] if s], "resultado": str(x.get("resultado") or "")}
                    for x in p.get("acciones") or [] if isinstance(x, dict) and x.get("id") and x.get("pasos")]
        out.append({"pestana": str(p["pestana"]), "titulo": str(p["titulo"]), "que_es": str(p.get("que_es") or ""),
                    "vistas": vistas, "acciones": acciones})
    return out


def por_secciones() -> list:
    """Para /ayuda: [(sección, [(ancla, texto)])], el glosario primero."""
    grupos: dict = {}
    for clave, a in todas().items():
        grupos.setdefault(clave.split(".", 1)[0], []).append((ancla(clave), a))
    orden = sorted(grupos, key=lambda s: (s != "glosario", s))
    return [(s, grupos[s]) for s in orden]


# Nombres para las personas de los valores internos que la web enseña en selectores y fichas (el valor que se envía
# no cambia: solo lo que se lee).
NOMBRE_REINICIO = {"compose": "docker compose", "systemd": "un servicio de systemd",
                   "kubernetes": "lo que use ese Secret de Kubernetes",
                   "ninguno": "Nada (lo reinicio yo)"}
NOMBRE_MODO = {"interna": "La genera la bóveda (interna)", "externa": "Viene de fuera, la pego yo (externa)",
               "derivada": "Se calcula a partir de otra (derivada)", "no_rotar": "No se cambia nunca (no_rotar)",
               "postgres": "Contraseña de PostgreSQL (postgres)", "mysql": "Contraseña de MySQL (mysql)",
               "manual": "Se cambia a mano (manual)"}
# 0.5.1 (I4): el mismo nombre sin el código entre paréntesis, para la tabla de Secretos.
NOMBRE_MODO_CORTO = {m: t.rsplit(" (", 1)[0] for m, t in NOMBRE_MODO.items()}
NOMBRE_SECCION = {"services": "De programas: una línea, va a un .env",
                  "infrastructure": "De infraestructura: puede tener varias líneas (claves, ficheros)"}
NOMBRE_ALFABETO = {"alnum": "Letras y números", "hex": "Hexadecimal (0-9, a-f)", "simbolos": "Con símbolos (sin comillas ni espacios)",
                   "urlsafe": "Seguro para URL (letras, números, - y _)",
                   "wifi": "Para una red Wi-Fi (letras y números que no se confunden; hasta 63)"}
# 0.7.3: las claves que la bóveda sabe generar (motor/claves.py).
NOMBRE_TIPO = {"ssh": "clave SSH (ed25519)", "wireguard": "clave de WireGuard"}
MODOS_SECRETO = tuple((m, NOMBRE_MODO[m]) for m in ("interna", "externa", "derivada", "no_rotar"))


def registrar(app) -> None:
    app.jinja_env.globals.update(ayuda=boton, ayudas_usadas=usadas, NOMBRE_REINICIO=NOMBRE_REINICIO,
                                 NOMBRE_MODO=NOMBRE_MODO, NOMBRE_MODO_CORTO=NOMBRE_MODO_CORTO, NOMBRE_SECCION=NOMBRE_SECCION,
                                 NOMBRE_ALFABETO=NOMBRE_ALFABETO, MODOS_SECRETO=MODOS_SECRETO, NOMBRE_TIPO=NOMBRE_TIPO)
