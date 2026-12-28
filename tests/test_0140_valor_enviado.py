"""0.14.0: quien propone puede mandar también el valor, cifrado para quien aprueba.

Hasta la 0.13.0 el valor de una clave nueva tenía que llegarle a quien aprueba por otro sitio (un correo, un chat)."""
import json
import re

import pyrage
import pytest

from boveda import agentes as AG
from boveda import roles as RO
from boveda import seguridad as S
from boveda import valor_enviado as VE
from conftest import FRASE
from test_0130_roles import CONTRA, SUYA, VALOR, Persona, acciones, app, gente, invitar, persona, ref  # noqa: F401  (fixtures)

IDENTIDAD = pyrage.x25519.Identity.generate()
OTRA = pyrage.x25519.Identity.generate()
NUEVO = "sk_live_nueva-clave-del-banco-42"
ALTA = {"nombre": "pasarela_clave", "modo": "externa", "motivo": "la da el banco"}


@pytest.fixture(autouse=True)
def identidad_de_verdad(monkeypatch, doble):
    """Los sobres de cada persona, sin scrypt; la identidad, de verdad: es la que abre el valor."""
    def abrir(cifrada, frase):
        esperada, _, dentro = cifrada.partition(b"\n") if cifrada.startswith(b"SOBRE ") else (b"SOBRE " + FRASE.encode(), b"", str(IDENTIDAD).encode())
        if not frase or b"SOBRE " + frase.encode() != esperada:
            raise S.ContrasenaIncorrecta()
        return bytearray(dentro)
    monkeypatch.setattr(S, "cifrar_identidad", lambda identidad, frase: b"SOBRE " + frase.encode() + b"\n" + bytes(identidad))
    monkeypatch.setattr(S, "abrir_identidad", abrir)
    doble.destinatarios_servicios = [str(IDENTIDAD.to_public())]


@pytest.fixture
def ana(app, gente) -> Persona:  # noqa: F811
    p = persona(app, gente, "ana", RO.ADMINISTRAR)
    assert p.abrir().status_code == 302
    return p


@pytest.fixture
def pepe(app, gente, ana) -> Persona:  # noqa: F811
    return persona(app, gente, "pepe", RO.PROPONER)


def almacen(app) -> AG.Almacen:  # noqa: F811
    return app.extensions["boveda"]["agentes"]


def manda(app, pepe, tipo="alta", valor=NUEVO, **datos) -> dict:  # noqa: F811
    r = pepe.post(f"/proponer/{tipo}", **{**(ALTA if tipo == "alta" else {"motivo": "la da el banco"}), **datos, "valor": valor})
    assert r.status_code == 302, re.findall(r'role="alert">([^<]+)', r.get_data(as_text=True))
    return almacen(app).propuestas()[-1]


def texto(r, codigo=200) -> str:
    t = r.get_data(as_text=True)
    assert r.status_code == codigo, (r.status_code, re.sub(r"<[^>]+>|\s+", " ", t)[-500:])
    return t


def pendiente(html) -> str:
    return re.search(r'name="pendiente" value="([^"]+)"', html).group(1)


def en_disco(estado) -> str:
    return "".join(f.read_text(errors="replace") for f in estado.rglob("*") if f.is_file())


# ── 1. El sobre ──────────────────────────────────────────────────────────────
def test_el_sobre_solo_lo_abre_la_identidad():
    sobre = VE.cerrar(bytearray(NUEVO.encode()), [str(IDENTIDAD.to_public())])
    assert NUEVO not in sobre and VE.abrir(sobre, f"# comentario\n{IDENTIDAD}\n") == NUEVO.encode()
    for mala in (str(OTRA), "", "AGE-SECRET-KEY-1ROTA", str(IDENTIDAD.to_public())):
        assert VE.abrir(sobre, mala) is None
    assert VE.abrir(sobre[:-8] + "AAAAAAA=", str(IDENTIDAD)) is None and VE.abrir("esto no es un sobre", str(IDENTIDAD)) is None


@pytest.mark.parametrize("publicas", [[], ["age1rara"], [str(IDENTIDAD.to_public()), "age1rara"]])
def test_si_no_se_sabe_para_quien_no_se_cifra(publicas):
    with pytest.raises(VE.NoSePuedeCifrar):
        VE.cerrar(b"x", publicas)


def test_leer_el_valor_del_formulario():
    assert VE.leer("") is None and VE.leer("\r\n") is None
    assert VE.leer("abc\r\n") == b"abc" and VE.leer(" a=b'c$ ") == b" a=b'c$ "
    for mal in ("uno\ndos", "uno\rdos", "a\x00b", "x" * 16385):
        with pytest.raises(S.EntradaInvalida) as e:
            VE.leer(mal)
        assert mal not in str(e.value) and "infrastructure" not in str(e.value)


def test_describir_no_lo_ensena():
    assert VE.describir(b"abcd") == "4 caracteres" and "espacio" in VE.describir(b"abcd ") and "abcd" not in VE.describir(b" abcd")


# ── 2. Mandarlo ──────────────────────────────────────────────────────────────
def test_se_guarda_cifrado_y_quien_lo_mando_no_lo_vuelve_a_ver(app, pepe, estado):  # noqa: F811
    p = manda(app, pepe, valor=NUEVO + "\r\n")
    assert VE.abrir(p["sobre"], str(IDENTIDAD)) == NUEVO.encode()
    assert p["datos"] == {"nombre": "pasarela_clave", "modo": "externa"} and p["estado"] == "pendiente" and not p["retenida"]
    assert NUEVO not in en_disco(estado)
    pagina = pepe.ver("/proponer")
    assert "con el valor, cifrado" in pagina and NUEVO not in pagina and p["sobre"] not in pagina
    for ruta in (f"/propuestas/{p['id']}", f"/propuestas/{p['id']}/valor"):
        assert pepe.get(ruta).status_code == 403
    assert pepe.post(f"/propuestas/{p['id']}/valor", frase=FRASE).status_code == 403
    a = [x for x in acciones(app) if x["accion"] == "propuesta-de-persona"][-1]
    assert a["cifrado"] is True and "aviso" not in a


def test_el_valor_entra_en_lo_que_se_aprueba(app, pepe):  # noqa: F811
    clave = b"k"
    uno, otro = (AG.huella_propuesta("pr_1", "alta", {}, "m", clave, s) for s in ("a", "b"))
    assert len({uno, otro, AG.huella_propuesta("pr_1", "alta", {}, "m", clave)}) == 3


def _cosa(app, pepe, tipo, **datos):  # noqa: F811
    if "programa" in datos:
        datos["programa"] = ref(app, "programa", datos["programa"])
    if "secreto" in datos:
        datos["secreto"] = ref(app, "secreto", datos["secreto"])
    return pepe.post(f"/proponer/{tipo}", **{"motivo": "hace falta", "valor": NUEVO, **datos})


@pytest.mark.parametrize("tipo,datos,porque", [
    ("alta", {"nombre": "x_clave", "forma": "env_key", "ct": "201", "fichero": "/opt/x/.env", "clave": "X"}, "la bóveda lo leerá de ahí"),
    ("asignacion", {"programa": "tienda", "variable": "X", "cual": "uno", "secreto": "api_token"}, "ya tiene su valor"),
    ("rotacion", {"secreto": "tienda_db"}, "no admite un valor"),
    ("programa", {"servicio": "nuevo", "ct": "205", "ruta": "/opt/nuevo/.env"}, "no lleva valores"),
    ("alta", {"nombre": "x_clave", "motivo": f"es {NUEVO}, la del banco"}, "también en otro campo"),
    ("alta", {"nombre": "x_clave", "nota": NUEVO}, "también en otro campo"),
    ("alta", {"nombre": "x_clave", "valor": "una\ndos"}, "varias líneas"),
    ("alta", {"nombre": "Mal Nombre"}, "Vuelve a escribir el valor")])
def test_donde_no_va_se_dice_y_no_se_guarda(app, pepe, estado, tipo, datos, porque):  # noqa: F811
    r = _cosa(app, pepe, tipo, **datos)
    t = texto(r, 400)
    assert porque in t and "Vuelve a escribir el valor" in t
    assert re.search(r'<textarea id="valor"[^>]*></textarea>', t) or tipo == "programa", "el valor no vuelve a la página"
    assert almacen(app).propuestas() == [] and NUEVO not in en_disco(estado)


def test_un_valor_que_ya_esta_en_la_boveda_no_se_dice_a_quien_lo_manda(app, ana, pepe):  # noqa: F811
    """Si se le dijera, el formulario serviría para adivinar. A quien aprueba, sí."""
    distinto, igual = manda(app, pepe), manda(app, pepe, nombre="otra_clave", valor=VALOR)
    assert not igual["retenida"] and distinto["estado"] == igual["estado"]
    assert almacen(app).valores_hoy("u:pepe") == 0 and "ya está" not in pepe.ver("/proponer")
    t = texto(ana.post(f"/propuestas/{igual['id']}/aprobar", hash=igual["hash"], seguir="1", origen="enviado"))
    assert "ya está guardado en api_token" in t and VALOR not in t


def test_sin_clave_publica_no_se_admite(app, pepe, doble, estado):  # noqa: F811
    doble.destinatarios_servicios = []
    t = texto(pepe.post("/proponer/alta", **ALTA, valor=NUEVO), 503)
    assert "No se ha guardado nada" in t and almacen(app).propuestas() == [] and NUEVO not in en_disco(estado)
    assert pepe.post("/proponer/alta", **ALTA).status_code == 302           # sin valor, sigue


def test_un_agente_no_puede_mandar_un_valor(app):  # noqa: F811
    _, token = almacen(app).crear_testigo("bot", "proponer")
    for sobra in ({"valor": NUEVO}, {"sobre": "x"}):
        for cuerpo in ({"tipo": "alta", "datos": {"nombre": "x", **sobra}, "motivo": ""}, {"tipo": "alta", "datos": {"nombre": "x"}, **sobra}):
            r = app.test_client().post("/api/agente/v1/propuestas", json=cuerpo, headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 400
    assert almacen(app).propuestas() == []


# ── 3. Aprobarlo ─────────────────────────────────────────────────────────────
def test_de_punta_a_punta(app, ana, pepe, doble, estado):  # noqa: F811
    """Pepe manda la clave; bea, que solo aprueba y abre con SU frase, la guarda sin que pase por ningún otro sitio."""
    p = manda(app, pepe)
    bea = invitar(app, ana)
    bea.abrir(SUYA)
    t = bea.ver(f"/propuestas/{p['id']}")
    assert "lo manda «pepe», cifrado" in t and 'value="enviado" checked' in t and NUEVO not in t and "lo pones tú" not in t
    t = texto(bea.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1", origen="enviado"))
    assert f"El valor es el que mandó «pepe»: {len(NUEVO)} caracteres." in t and NUEVO not in t
    assert "PASARELA_CLAVE" not in doble.vault["services"]
    t = texto(bea.post(f"/propuestas/{p['id']}/aplicar", pendiente=pendiente(t)))
    assert doble.vault["services"]["PASARELA_CLAVE"] == NUEVO and NUEVO not in t
    p = almacen(app).propuesta(p["id"])
    assert p["estado"] == "aplicada" and "sobre" not in p and "sobre" not in (estado / "agentes.json").read_text()
    assert NUEVO not in en_disco(estado)


def test_quien_aprueba_puede_poner_otro(app, ana, pepe, doble):  # noqa: F811
    p = manda(app, pepe)
    t = texto(ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1", origen="pegado", valor="el-que-pone-ana"))
    assert "el que has puesto tú" in t and "pepe»:" not in t
    texto(ana.post(f"/propuestas/{p['id']}/aplicar", pendiente=pendiente(t)))
    assert doble.vault["services"]["PASARELA_CLAVE"] == "el-que-pone-ana"
    assert "lo_mando" not in [x for x in acciones(app) if x["accion"] == "propuesta-aplicar"][-1]


def test_una_asignacion_con_un_secreto_nuevo(app, ana, pepe, doble):  # noqa: F811
    p = manda(app, pepe, "asignacion", programa=ref(app, "programa", "tienda"), variable="PASARELA", cual="nuevo", nombre="pasarela_clave",
              modo="externa")
    t = texto(ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1", origen="enviado"))
    texto(ana.post(f"/propuestas/{p['id']}/aplicar", pendiente=pendiente(t)))
    assert doble.vault["services"]["PASARELA_CLAVE"] == NUEVO and "PASARELA=${SECRET:pasarela_clave}" in doble.plantillas["tienda"]


def test_ver_el_valor_pide_la_frase_y_queda_apuntado(app, ana, pepe):  # noqa: F811
    p = manda(app, pepe)
    ruta = f"/propuestas/{p['id']}/valor"
    assert f'action="{ruta}"' in ana.ver(ruta) and "Ver el valor que manda" in ana.ver(f"/propuestas/{p['id']}")
    for mala in ("", "otra frase cualquiera"):
        assert NUEVO not in texto(ana.post(ruta, frase=mala), 403)
    assert acciones(app)[-1]["accion"] == "revelar-fallido"
    t = texto(ana.post(ruta, frase=FRASE))
    assert NUEVO in t and f'href="/propuestas/{p["id"]}"' in t and "/secretos/pasarela_clave" not in t
    a = acciones(app)[-1]
    assert (a["accion"], a["secreto"], a["propuesta"]) == ("revelar", "pasarela_clave", p["id"])
    sin = pepe.post("/proponer/alta", nombre="otra", motivo="x")
    assert sin.status_code == 302 and ana.get(f"/propuestas/{almacen(app).propuestas()[-1]['id']}/valor").status_code == 404


def test_con_la_boveda_cerrada_no_se_abre(app, ana, pepe):  # noqa: F811
    p = manda(app, pepe)
    ana.post("/bloquear")
    r = ana.post(f"/propuestas/{p['id']}/valor", frase=FRASE)
    assert r.status_code in (302, 403) and NUEVO not in r.get_data(as_text=True)


def test_si_la_clave_de_la_boveda_cambio_se_dice(app, ana, pepe, doble):  # noqa: F811
    doble.destinatarios_servicios = [str(OTRA.to_public())]
    p = manda(app, pepe)
    t = texto(ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"], seguir="1", origen="enviado"), 409)
    assert "no se puede abrir" in t and "pasarela_clave" not in doble.texto_mapa


# ── 4. Rotar con el valor que manda ──────────────────────────────────────────
@pytest.fixture
def rotacion(app, ana, pepe):  # noqa: F811
    """Una propuesta de cambiar api_token (externa) con el valor nuevo, ya aprobada."""
    p = manda(app, pepe, "rotacion", secreto=ref(app, "secreto", "api_token"))
    assert ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"]).status_code == 302
    return almacen(app).propuesta(p["id"])


def ensayar(ana, p, **campos):
    ana.get(f"/secretos/api_token/rotar?propuesta={p['id']}")            # busca las copias, como en el navegador
    return ana.post("/secretos/api_token/rotar/ensayo", **{"origen": "enviado", "propuesta": p["id"], **campos})


def test_rotar_con_el_valor_que_manda(app, ana, rotacion, doble):  # noqa: F811
    pid = rotacion["id"]
    assert f"/secretos/api_token/rotar?propuesta={pid}" in ana.ver(f"/propuestas/{pid}")
    t = ana.ver(f"/secretos/api_token/rotar?propuesta={pid}")
    assert "El que manda «pepe»" in t and NUEVO not in t and "El que manda" not in ana.ver("/secretos/api_token/rotar")
    t = texto(ensayar(ana, rotacion))
    assert "El valor es el que mandó «pepe»" in t and NUEVO not in t and doble.vault["services"]["API_TOKEN"] == VALOR
    texto(ana.post("/secretos/api_token/rotar/aplicar", pendiente=pendiente(t)))
    assert doble.vault["services"]["API_TOKEN"] == NUEVO
    p = almacen(app).propuesta(pid)
    assert p["estado"] == "aplicada" and "sobre" not in p


def test_rotar_con_otro_no_cierra_la_propuesta(app, ana, rotacion, doble):  # noqa: F811
    t = texto(ensayar(ana, rotacion, origen="pegado", valor="el-que-pone-ana"))
    texto(ana.post("/secretos/api_token/rotar/aplicar", pendiente=pendiente(t)))
    assert doble.vault["services"]["API_TOKEN"] == "el-que-pone-ana" and almacen(app).propuesta(rotacion["id"])["estado"] == "aprobada"


def test_una_propuesta_no_vale_para_otro_secreto_ni_sin_aprobar(app, ana, pepe, rotacion, doble):  # noqa: F811
    sin_aprobar = manda(app, pepe, "rotacion", secreto=ref(app, "secreto", "api_token"))
    un_alta = manda(app, pepe)
    for pid in (sin_aprobar["id"], un_alta["id"], "", "pr_no_existe"):
        assert ensayar(ana, {"id": pid}).status_code == 409, pid
    with app.app_context():
        from boveda import agentes_web as AGW
        assert AGW.para_rotar("api_token", rotacion["id"]) and AGW.para_rotar("tienda_db", rotacion["id"]) is None
    assert doble.vault["services"]["API_TOKEN"] == VALOR


def test_si_la_retiran_con_la_pagina_abierta_no_se_rota(app, ana, pepe, rotacion, doble):  # noqa: F811
    t = texto(ensayar(ana, rotacion))
    assert pepe.post(f"/proponer/{rotacion['id']}/retirar").status_code == 302
    assert "ya no está aprobada" in texto(ana.post("/secretos/api_token/rotar/aplicar", pendiente=pendiente(t)), 409)
    assert doble.vault["services"]["API_TOKEN"] == VALOR


def test_si_quien_la_mando_ya_no_esta_no_se_rota(app, ana, gente, rotacion):  # noqa: F811
    gente.borrar_usuario("pepe")
    assert "ya no está en la bóveda" in texto(ensayar(ana, rotacion), 409)


# ── 5. El sobre no se queda ──────────────────────────────────────────────────
@pytest.mark.parametrize("como", ["retirar", "rechazar", "quitar"])
def test_al_cerrarla_el_valor_se_borra(app, ana, pepe, estado, como):  # noqa: F811
    p = manda(app, pepe)
    assert p["sobre"] in (estado / "agentes.json").read_text()
    if como == "retirar":
        assert pepe.post(f"/proponer/{p['id']}/retirar").status_code == 302 and "retirada" in pepe.ver("/proponer")
    elif como == "rechazar":
        assert ana.post(f"/propuestas/{p['id']}/rechazar").status_code == 302
    else:
        assert ana.post("/miembros/pepe/quitar", frase=FRASE).status_code == 302
    assert almacen(app).propuesta(p["id"])["estado"] == ("retirada" if como == "retirar" else "rechazada")
    assert p["sobre"] not in en_disco(estado)


def test_retirar_solo_la_suya_y_si_sigue_abierta(app, ana, pepe, gente):  # noqa: F811
    p = manda(app, pepe)
    luis = persona(app, gente, "luis", RO.PROPONER)
    for quien in (luis, ana):
        assert quien.post(f"/proponer/{p['id']}/retirar").status_code == 409
    assert almacen(app).propuesta(p["id"])["estado"] == "pendiente"
    assert pepe.post(f"/proponer/{p['id']}/retirar").status_code == 302
    assert pepe.post(f"/proponer/{p['id']}/retirar").status_code == 409
    assert ana.post(f"/propuestas/{p['id']}/aprobar", hash=p["hash"]).status_code == 409


# ── 6. Cuando se va ──────────────────────────────────────────────────────────
def test_al_quitarle_salen_los_valores_que_mando(app, ana, pepe, rotacion, doble):  # noqa: F811
    otra = manda(app, pepe)
    assert "ni que lo haya mandado" in ana.ver("/miembros/pepe/quitar"), "mientras no se use, no es el valor de nada"
    t = texto(ensayar(ana, rotacion))
    texto(ana.post("/secretos/api_token/rotar/aplicar", pendiente=pendiente(t)))
    t = texto(ana.post(f"/propuestas/{otra['id']}/aprobar", hash=otra["hash"], seguir="1", origen="enviado"))
    texto(ana.post(f"/propuestas/{otra['id']}/aplicar", pendiente=pendiente(t)))
    t = ana.ver("/miembros/pepe/quitar")
    assert 'href="/secretos/api_token"' in t and 'href="/secretos/pasarela_clave"' in t


# ── 7. El motor de verdad ────────────────────────────────────────────────────
def test_las_claves_publicas_salen_del_vault(tmp_path):
    from boveda.motor.paquete import MotorPaquete
    m = MotorPaquete.__new__(MotorPaquete)
    m.raiz = tmp_path
    assert m.destinatarios() == []
    f = tmp_path / "vault/sops/services.sops.env"
    f.parent.mkdir(parents=True)
    f.write_text("A=ENC[x]\nsops_age__list_0__map_recipient=age1uno\nsops_age__list_1__map_recipient=age1dos\n")
    assert m.destinatarios() == ["age1dos", "age1uno"]


def test_nada_de_esto_deja_el_valor_en_la_auditoria(app, ana, pepe, estado):  # noqa: F811
    manda(app, pepe)
    assert NUEVO not in json.dumps(acciones(app)) and CONTRA not in json.dumps(acciones(app))
