"""0.9.10 · Auditoría de 2026-12: confirmar que una variable de la máquina sobra, y retirar solo lo que es del secreto."""
import pytest

from boveda import seguridad as S
from boveda.motor import desplegador as D
from boveda.motor import interpretes as I
from test_099_no_se_pierde_lo_de_la_maquina import Destino, _pendiente, correr, datos, sin_fallos_al_arrancar  # noqa: F401


# ── lo que la simulación enseña es lo que se puede confirmar, y al revés ────────────────────────────

@pytest.mark.parametrize("linea,nombre", [("export FOO=1", "FOO"), ("FOO.BAR=1", "FOO.BAR"), ("foo-bar=1", "foo-bar")])
def test_lo_que_para_el_despliegue_sale_en_la_simulacion_y_se_confirma(datos, monkeypatch, capsys, linea, nombre):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] += (linea + "\n").encode()
    assert correr(datos, ["201"], d, monkeypatch) == 0
    assert I.ensayo(S.sin_ansi(capsys.readouterr().out))[0]["solo_ct"] == [nombre]
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == D.SE_PERDERIAN
    assert correr(datos, ["201", "--aplicar", "--desatendido", "--quitar", nombre], d, monkeypatch) == 0


def test_un_comentario_con_sangria_no_para_nada(datos, monkeypatch):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] += b"  # a=b\n"
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0


def test_export_es_la_misma_variable():
    assert D.claves_env("export A=1\nB=2\n") == ["A", "B"]
    # …pero ponerlo o quitarlo es un cambio, y se dice.
    assert "EQUIVALENTE" in D.comparar("export A=1\n", "# c\nexport A='1'\n")[-1]
    assert D.comparar("A=1\n", "export A=1\n")[-1].strip().startswith("DIFF")


def test_un_trozo_de_valor_no_se_ensena_como_nombre():
    assert I._lista_nombres("['MIIEvQ+x/9', 'A B', 'FOO.BAR', 'OK_1']") == ["FOO.BAR", "OK_1"]


def test_confirmar_para_un_programa_no_vale_para_otro(datos, monkeypatch):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] += b"SUELTA=1\n"
    pedir = ["201", "--aplicar", "--desatendido", "--quitar"]
    assert correr(datos, [*pedir, "otro:SUELTA"], d, monkeypatch) == D.SE_PERDERIAN
    assert correr(datos, [*pedir, "app:SUELTA"], d, monkeypatch) == 0


# ── retirar un secreto ──────────────────────────────────────────────────────────────────────────────

def _retirar(nav, nombre):
    html = nav.post(f"/secretos/{nombre}/retirar/ensayo").get_data(as_text=True)
    return nav.post(f"/secretos/{nombre}/retirar/aplicar", {"pendiente": _pendiente(html)})


def test_retirar_quita_cada_variable_solo_en_su_programa(abierto, doble):
    doble.texto_mapa = doble.texto_mapa.replace(
        "      var: API_TOKEN\n", "      var: API_TOKEN\n    - ct: 202\n      servicio: notas\n      var: TOKEN\n")
    doble.plantillas["notas"] += "TOKEN=${SECRET:api_token}\n"
    assert _retirar(abierto, "api_token").status_code == 200
    quitando = {l[1]: l[2:] for l in doble.llamadas if l[0] == "desplegar-quitando"}
    assert quitando == {201: ("tienda:API_TOKEN",), 202: ("notas:TOKEN",)}


def test_retirar_se_puede_repetir_si_la_primera_entrega_fallo(abierto, doble, app):
    doble.fallar["desplegar"] = "CT parado"
    _retirar(abierto, "tienda_db")
    assert "TIENDA_DB" in doble.vault["services"] and "DB_PASSWORD" not in doble.plantillas["tienda"]
    doble.fallar.clear()
    doble.llamadas.clear()
    diario = app.extensions["boveda"]["diario"]
    for o in list(diario.abiertas()):
        diario.cerrar(o, "cerrada-a-mano")
    assert _retirar(abierto, "tienda_db").status_code == 200
    assert ("desplegar-quitando", 201, "tienda:DB_PASSWORD") in doble.llamadas
    assert "TIENDA_DB" not in doble.vault["services"]


# ── un secreto que no es de ese programa se ve en la simulación y se confirma (revisión de la 0.9.10) ───────────────

def test_el_interprete_recoge_los_secretos_ajenos_aunque_salgan_al_final():
    texto = ("═══ CT201 · tienda · /opt/tienda/.env\n  EQUIVALENTE  2 claves coinciden, pero los bytes diferen\n"
             "═══ CT201 · otro · /opt/otro/.env\n  IDENTICO  byte a byte\n"
             "    OJO: la plantilla de 'tienda' pide NOTAS_CLAVE, X_1, y el mapa no le destina eso. Mira quién lo puso.\n")
    assert [b["ajenos"] for b in I.ensayo(texto)] == [["NOTAS_CLAVE", "X_1"], []]


def test_aplicar_un_secreto_ajeno_hay_que_marcarlo(abierto, doble, monkeypatch):
    bloque = {"ct": 201, "servicio": "tienda", "ruta": "/opt/tienda/.env", "veredicto": "EQUIVALENTE", "diff": [],
              "solo_ct": [], "solo_tpl": [], "ajenos": ["NOTAS_CLAVE"], "error": ""}
    ensayo = doble.ensayo
    monkeypatch.setattr(doble, "ensayo", lambda ct, clave: (ensayo(ct, clave)[0], [bloque]))
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert 'id="secretos-ajenos"' in html and "<code>NOTAS_CLAVE</code> en tienda" in html
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 400 and "tienda:NOTAS_CLAVE" in r.get_data(as_text=True)
    assert not [l for l in doble.llamadas if l[0] == "desplegar"]
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "entregar_ajenos": "1"})
    assert r.status_code == 200 and ("desplegar-ajenos", 201, "tienda:NOTAS_CLAVE") in doble.llamadas


def test_el_desplegador_dice_el_secreto_ajeno_y_la_web_lo_entiende(datos, monkeypatch, capsys):  # noqa: F811
    t = datos / "services/app/.env.template"
    t.write_text(t.read_text() + "  # nota ${SECRET:pg_app}\nEXTRA=${SECRET:sobrante}\n")
    from boveda.motor import render as R
    cargar = R.cargar_secrets
    monkeypatch.setattr(R, "cargar_secrets", lambda d, avisos: {**cargar(d, avisos), "SOBRANTE": "x", "PG_APP": "y"})
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201"], d, monkeypatch) == 0
    sal = capsys.readouterr()
    b = next(x for x in I.ensayo(S.sin_ansi(sal.out + sal.err)) if x["servicio"] == "app")
    assert "SOBRANTE" in b["ajenos"] and "PG_APP" not in b["ajenos"], "un comentario no se entrega: no pide nada"
    # Se niega el desplegador, no la página: así vale también al rotar, al cambiar un valor y al retirar.
    ajenos = [x for n in b["ajenos"] for x in ("--ajeno", f"app:{n}")]
    antes = dict(d.ficheros)
    for orden in (["--previa"], ["--aplicar", "--desatendido"], ["--aplicar", "--desatendido", *ajenos[2:]]):
        assert correr(datos, ["201", *orden], d, monkeypatch) == D.SE_PERDERIAN, orden
        assert d.ficheros == antes and "el mapa no destina a ese programa" in capsys.readouterr().err
    assert correr(datos, ["201", "--aplicar", "--desatendido", *ajenos], d, monkeypatch) == 0
    assert b"EXTRA=x" in d.ficheros["/opt/app/.env"]


def test_cambiar_un_valor_no_arrastra_un_secreto_ajeno(abierto, doble, monkeypatch):
    from boveda.motor.contrato import Resultado
    monkeypatch.setattr(doble, "previa", lambda ct, clave, de="": Resultado(D.SE_PERDERIAN, "tienda: NOTAS_CLAVE"))
    html = abierto.post("/secretos/tienda_db/valor/ensayo", {"origen": "pegado", "valor": "otro-valor-largo-1"}
                        ).get_data(as_text=True)
    r = abierto.post("/secretos/tienda_db/valor/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 409 and "NOTAS_CLAVE" in r.get_data(as_text=True)
    assert doble.vault["services"]["TIENDA_DB"] != "otro-valor-largo-1"
