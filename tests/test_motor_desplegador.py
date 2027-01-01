"""Desplegador y render (paso 2d, reescrito en el paso 10.9).

El desplegador habla con el destino SOLO por operaciones (`boveda.conectores.operaciones`). Aquí el destino es
`tests/dobles.Destino`, en memoria: se mira qué operaciones hace, en qué orden, qué contenido manda y que ningún
valor llega a un argumento. La prueba contra un destino real (la orden forzada y el ssh+pct) está en
`test_paridad_escritores.py` y en `test_orden_operaciones.py`.
"""
import hashlib
import io
import sys
import textwrap

import pytest

from boveda.conectores import operaciones as op
from boveda.motor import desplegador as D
from boveda.motor import render
from dobles import Destino

SECRETO = "s3cr3to-que-no-sale-NUNCA-1234567890"
OTRO = "otro-valor-de-juguete-abcdefghijk"
ENV_VIEJO = b"TOKEN=viejo\nLOG=info\n"
ENV_NUEVO = f"TOKEN={SECRETO}\nLOG=info\n".encode()

SECRETOS = """services:
  app_token: {rotacion: externa, destinos: [{ct: 201, servicio: app, var: TOKEN}, {ct: 201, servicio: app-worker, var: TOKEN}]}
  otro: {rotacion: externa, destinos: [{ct: 201, servicio: otra, var: OTRO}]}
"""
REGISTRO = textwrap.dedent("""\
    services:
      app_token: {rotacion: interna}
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend}
      app-worker: {ct: 201, env: /opt/app/worker.env, secundario: true}
      otra: {ct: 202, env: /opt/otra/.env}
    """)


@pytest.fixture
def datos(tmp_path, monkeypatch):
    (tmp_path / "ops").mkdir()
    # 0.9.10: los secretos, con el destino que tienen: sin él, el desplegador se niega (test_0910_auditoria_desplegar.py).
    (tmp_path / "ops/vault-mapa.yaml").write_text(REGISTRO + SECRETOS)
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n")
    for svc, tpl in (("app", "# cabecera\nTOKEN=${SECRET:app_token}\nLOG=info\n"),
                     ("app-worker", "TOKEN=${SECRET:app_token}\n"),
                     ("otra", "OTRO=${SECRET:otro}\n")):
        (tmp_path / "services" / svc).mkdir(parents=True)
        (tmp_path / "services" / svc / ".env.template").write_text(tpl)
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    monkeypatch.setattr(render, "cargar_secrets", lambda d=None, avisos=None: {"APP_TOKEN": SECRETO,
                                                                                "OTRO": OTRO})
    return tmp_path




def correr(datos, argv, destino, monkeypatch, stdin=""):
    monkeypatch.setattr(D.proxmox, "ProxmoxSsh", lambda *a, **k: destino)
    monkeypatch.setattr(D.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    return D.main(argv)


def sin_fallos_al_arrancar(dest):
    dest.ficheros["/opt/app/.env"] = ENV_VIEJO
    dest.compose = set()                         # sin compose: el reinicio es el de la unidad
    dest.unidades = {"app-backend": "active", "app-worker": "active"}
    return dest


# ── ensayo y despliegue ──────────────────────────────────────────────────────

def test_el_ensayo_compara_y_no_toca_nada(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201"], d, monkeypatch) == 0
    out = capsys.readouterr().out
    assert "═══ CT201 · app · /opt/app/.env" in out and "═══ CT201 · app-worker · /opt/app/worker.env" in out
    assert "Dry-run. Añade --aplicar para desplegar." in out
    assert not {"escribir", "reiniciar", "recrear", "cerrojo_tomar"} & set(d.operaciones())


def test_desplegar_escribe_el_env_con_la_huella_de_lo_leido_y_su_copia(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    escrituras = [(args, e) for o, args, e in d.llamadas if o == "escribir"]
    previo = hashlib.sha256(ENV_VIEJO).hexdigest()
    # el .env entero, con la huella de lo que se leyó al comparar, y el sello de este despliegue
    assert escrituras[0][0][0] == "/opt/app/.env" and escrituras[0][0][2] == previo
    assert escrituras[0][1] == ENV_NUEVO
    assert d.ficheros["/opt/app/.env"] == ENV_NUEVO and d.modos["/opt/app/.env"] == "0600"
    copia = [k for k in d.ficheros if k.startswith("/opt/app/.env.bak-")]
    assert copia and d.ficheros[copia[0]] == ENV_VIEJO, "la copia previa es lo que había"
    out = capsys.readouterr().out
    assert "✓ Despliegue completo. Rollback: python -m boveda.motor.desplegador 201 --rollback" in out
    assert SECRETO not in out


def test_el_valor_solo_viaja_por_contenido_nunca_por_argumentos(datos, monkeypatch):
    d = sin_fallos_al_arrancar(Destino())
    correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch)
    assert all(SECRETO not in str(a) for a in d.argumentos())
    assert any(SECRETO.encode() in c for c in d.contenidos_enviados()), "el valor tiene que viajar por contenido"


def test_el_orden_de_las_operaciones_es_el_del_desplegador(datos, monkeypatch):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert d.operaciones() == [
        "cerrojo_tomar",
        "leer", "leer",                      # la comparación de los dos .env
        "en_fallo",                          # lo que ya estaba roto antes de tocar nada
        "escribir", "escribir",              # el principal y el secundario, cada uno con su copia
        "recrear", "reiniciar",              # sin compose: se reinicia la unidad del secundario
        "recrear", "reiniciar",              # y la del principal (app-backend)
        "contenedores", "contenedores", "contenedores",   # healthcheck y dos instantáneas de reinicios
        "cerrojo_soltar",
    ], d.operaciones()
    reinicios = [a for o, a, _ in d.llamadas if o == "reiniciar"]
    assert reinicios == [["app-worker"], ["app-backend"]]


def test_el_secundario_tambien_se_reinicia_y_el_principal_con_su_unidad(datos, monkeypatch):
    d = sin_fallos_al_arrancar(Destino())
    correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch)
    assert [a for o, a, _ in d.llamadas if o == "reiniciar"] == [["app-worker"], ["app-backend"]]


def test_con_compose_se_recrea_el_directorio_del_env_sin_forzar_nada_mas(datos, monkeypatch):
    d = sin_fallos_al_arrancar(Destino())
    d.compose = {"/opt/app"}
    correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch)
    recreos = [a for o, a, _ in d.llamadas if o == "recrear"]
    assert recreos == [["/opt/app"], ["/opt/app"]] and "reiniciar" not in d.operaciones()


def test_un_render_que_falla_no_despliega_y_suelta_el_cerrojo(datos, monkeypatch, capsys):
    (datos / "services/app/.env.template").write_text("A=${SECRET:no_hay}\n")
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "escribir" not in d.operaciones() and d.cerrojo is None
    assert "Faltan secretos" in capsys.readouterr().err


def test_un_ct_que_no_responde_no_es_un_env_vacio(datos, monkeypatch, capsys):
    d = Destino()
    d.fallos["leer"] = op.FalloComando("ssh caído")
    assert correr(datos, ["201"], d, monkeypatch) == 1
    out = capsys.readouterr().out
    assert "no se pudo leer" in out and "respuesta vacia" not in out


def test_un_env_vacio_en_el_ct_no_es_un_env_vacio_que_comparar(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] = b""
    assert correr(datos, ["201"], d, monkeypatch) == 1
    assert "respuesta vacia" in capsys.readouterr().out


def test_tomar_referencia_que_falla_corta(datos, monkeypatch):
    d = sin_fallos_al_arrancar(Destino())
    d.fallos["en_fallo"] = op.FalloComando("el CT no responde")
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "escribir" not in d.operaciones() and d.cerrojo is None


def test_una_copia_que_falla_no_despliega(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.fallos["escribir"] = op.ComprobacionFallida("el CT no dejó copiar")
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "reiniciar" not in d.operaciones() and "recrear" not in d.operaciones()
    assert "ERROR desplegando" in capsys.readouterr().err


def test_si_el_fichero_cambio_entre_medias_no_se_escribe(datos, monkeypatch, capsys):
    """La escritura lleva la huella de lo leído al comparar. Si alguien cambió el .env después, el destino
    rechaza la escritura y el .env de otro queda como estaba."""
    d = sin_fallos_al_arrancar(Destino())
    real = d._leer
    cambiado = []

    def leer_y_cambiar(opn, args):
        valor = real(opn, args)
        if opn == "leer" and args[0] == "/opt/app/.env" and not cambiado:
            cambiado.append(True)
            d.ficheros["/opt/app/.env"] = b"CAMBIO AJENO\n"      # alguien escribe tras la comparación
        return valor
    d._leer = leer_y_cambiar
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert d.ficheros["/opt/app/.env"] == b"CAMBIO AJENO\n"
    assert "ERROR desplegando" in capsys.readouterr().err


def test_un_reinicio_que_falla_lo_dice_y_sale_con_1(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.fallos["reiniciar"] = op.FalloComando("systemctl no reinició")
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "no se reinicio" in capsys.readouterr().err


def test_el_cerrojo_de_otro_no_se_pisa(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.cerrojo = "1234@otro:99"
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    out = capsys.readouterr().out
    assert "Lo tiene:" in out and "1234@otro:99" in out
    assert "escribir" not in d.operaciones() and d.cerrojo == "1234@otro:99"


def test_un_cerrojo_de_0_bytes_se_retira_y_se_sigue(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.cerrojo = ""                                    # lo dejó una implementación antigua: no identifica a nadie
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert "Lock huerfano (0 bytes)" in capsys.readouterr().out
    assert d.operaciones().count("cerrojo_tomar") == 2 and d.cerrojo is None


def test_sin_confirmacion_no_se_despliega(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar"], d, monkeypatch, stdin="n\n") == 0
    assert "escribir" not in d.operaciones()


# ── healthcheck ──────────────────────────────────────────────────────────────

def test_healthcheck_espera_lo_transitorio(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.secuencia_estados = [[("app", "Restarting (1) 2 seconds ago")], [("app", "Created")],
                           [("app", "Up 4 seconds (healthy)")]]
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert d.operaciones().count("contenedores") >= 4


def test_healthcheck_unhealthy_no_es_healthy(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.estados = [("app", "Up 2 minutes (unhealthy)")]
    d.secuencia_estados = [d.estados] * 40
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "UNHEALTHY" in capsys.readouterr().out


def test_healthcheck_descuenta_lo_que_ya_estaba_roto(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.docker = False                                  # sin Docker: se mira la unidad y las unidades en fallo
    d.fallidas = ["cron.service"]                     # ya estaba roto antes de tocar nada
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert "HEALTHY" in capsys.readouterr().out


def test_healthcheck_un_contenedor_en_bucle_se_ve_por_sus_reinicios(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    class Bucle(Destino):
        """Estado, y luego dos instantáneas de reinicios: la segunda ya cuenta uno más."""
        n = 0

        def _contenedores(self):
            self.reinicios = {"/app": 0 if Bucle.n < 2 else 3}
            Bucle.n += 1
            return super()._contenedores()
    d2 = Bucle()
    d2.ficheros = dict(d.ficheros)
    d2.unidades = dict(d.unidades)
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d2, monkeypatch) == 1
    assert "se esta reiniciando en bucle" in capsys.readouterr().out


def test_healthcheck_sin_respuesta(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.fallos["contenedores"] = op.FalloComando("sin respuesta")
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "SIN RESPUESTA" in capsys.readouterr().out


# ── prueba funcional, rollback y reinicio ───────────────────────────────────

def _con_prueba(datos, espera="200"):
    txt = (datos / "ops/vault-mapa.yaml").read_text()
    (datos / "ops/vault-mapa.yaml").write_text(txt.replace(
        "app: {ct: 201, env: /opt/app/.env, unidad: app-backend}",
        "app: {ct: 201, env: /opt/app/.env, unidad: app-backend, "
        "prueba_funcional: {tipo: http, url: 'http://127.0.0.1:8080/health', espera: " + espera + ", timeout: 5}}"))


def test_la_prueba_funcional_se_hace_contra_loopback_con_su_timeout(datos, monkeypatch):
    _con_prueba(datos)
    d = sin_fallos_al_arrancar(Destino())
    d.prueba = "200"
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert [a for o, a, _ in d.llamadas if o == "prueba_http"] == [["http://127.0.0.1:8080/health", "5"]]


def test_una_prueba_que_no_da_el_codigo_esperado_falla_y_ofrece_el_rollback(datos, monkeypatch, capsys):
    _con_prueba(datos)
    d = sin_fallos_al_arrancar(Destino())
    d.prueba = "500"
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    out = capsys.readouterr().out
    assert "HTTP 500 (se esperaba 200)" in out and "ROLLBACK AVAILABLE" in out


def test_sin_respuesta_la_prueba_tambien_falla(datos, monkeypatch, capsys):
    _con_prueba(datos)
    d = sin_fallos_al_arrancar(Destino())
    d.prueba = ""
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "sin respuesta" in capsys.readouterr().out


def test_reinicio_ninguno_escribe_el_env_y_no_toca_el_servicio(datos, monkeypatch, capsys):
    txt = (datos / "ops/vault-mapa.yaml").read_text()
    (datos / "ops/vault-mapa.yaml").write_text(txt.replace(
        "app: {ct: 201, env: /opt/app/.env, unidad: app-backend}",
        "app: {ct: 201, env: /opt/app/.env, reinicio: ninguno}"))
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert "escribir" in d.operaciones()
    assert [a for o, a, _ in d.llamadas if o == "reiniciar"] == [["app-worker"]]   # app no se reinicia (ninguno)
    d = sin_fallos_al_arrancar(Destino())                  # 0.17.0: la salud, del que sí se reinició; de app, ninguna
    assert correr(datos, ["201", "--aplicar", "--desatendido", "--solo", "app"], d, monkeypatch) == 0
    assert "escribir" in d.operaciones() and "contenedores" not in d.operaciones()


def test_rollback_solo_admite_un_sello(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--rollback", "../../x", "--aplicar"], d, monkeypatch) == 1
    assert "espera un sello" in capsys.readouterr().err and d.operaciones() == []


def test_rollback_aplicado_restaura_la_copia_y_comprueba(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env.bak-20260822-153000"] = b"TOKEN=de-entonces\n"
    assert correr(datos, ["201", "--rollback", "20260822-153000", "--aplicar", "--desatendido"], d,
                  monkeypatch) == 0
    assert d.ficheros["/opt/app/.env"] == b"TOKEN=de-entonces\n"
    assert d.llamadas[0][0] == "cerrojo_tomar" and "leer" in d.operaciones()


def test_rollback_sin_copia_no_restaura_nada(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--rollback", "20260822-153000", "--aplicar", "--desatendido"], d,
                  monkeypatch) == 1
    assert "escribir" not in d.operaciones() and d.cerrojo is None


def test_reiniciar_fuerza_la_recreacion_y_no_toca_el_env(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--reiniciar", "--servicio", "app", "--aplicar"], d, monkeypatch) == 0
    assert "escribir" not in d.operaciones()
    assert [a for o, a, _ in d.llamadas if o == "reiniciar"] == [["app-backend"]]


def test_ct_sin_entrada_en_el_registro(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["999"], d, monkeypatch) == 1
    assert "No hay entrada para CT 999" in capsys.readouterr().out


def test_un_argumento_desconocido_se_avisa_y_se_sigue(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--raro"], d, monkeypatch) == 0
    assert "Argumento no reconocido: --raro" in capsys.readouterr().out




@pytest.mark.parametrize("local,remoto,esperado", [
    ("A=1\n", "A=1\n", ["  IDENTICO  byte a byte"]),
    ('A="1"\n', "A=1\n", ["  EQUIVALENTE  1 claves coinciden, pero los bytes diferen"]),
    ("A=1\nB=2\n", "A=1\nC=3\n", ["  SOLO TPL: ['B']", "  SOLO CT:  ['C']", "  PARCIAL  1 OK, +1 tpl, +1 CT"]),
])
def test_comparar_como_el_sh(local, remoto, esperado):
    assert D.comparar(local, remoto) == esperado


def test_comparar_da_huellas_y_nunca_valores():
    lineas = D.comparar(f"A={SECRETO}\n", "A=otro\n")
    assert lineas[0].startswith("  DIFF  A: render=") and lineas[-1] == "  DIFF  0 OK, 1 diff"
    assert SECRETO not in "\n".join(lineas)




# ── render ──
def test_render_sustituye_solo_secret_y_quita_comentarios(datos):
    r = render.renderizar("app")
    assert r.rc == 0 and r.texto == f"TOKEN={SECRETO}\nLOG=info\n" and r.lineas == 2


def test_render_dice_lo_que_falta_y_lo_que_no_casa(datos):
    (datos / "services/app/.env.template").write_text("A=${SECRET:no_hay}\nB=${SECRET:EN_MAYUS}\n")
    r = render.renderizar("app")
    assert r.rc == 1 and "Faltan secretos: NO_HAY" in r.avisos[-1]
    (datos / "services/app/.env.template").write_text("B=${SECRET:EN_MAYUS}\n")
    r = render.renderizar("app")
    assert r.rc == 1 and "Referencias sin resolver" in r.avisos[-1]
    assert render.renderizar("no-existe").rc == 1
    assert render.renderizar("../../etc").rc == 1


def test_render_por_stdout_no_mezcla_avisos(datos, monkeypatch, capsys):
    def con_aviso(d=None, avisos=None):
        avisos.append("  No se puede descifrar infrastructure.sops.yaml (clave 'infra' no presente).")
        return {"APP_TOKEN": SECRETO}
    monkeypatch.setattr(render, "cargar_secrets", con_aviso)
    assert render.main(["--render", "app", "--stdout"]) == 0
    c = capsys.readouterr()
    assert c.out == f"TOKEN={SECRETO}\nLOG=info\n" and "infra" in c.err


# ── reinicio y prueba funcional (campos opcionales del registro) ──────────────

REGISTRO_PROGRAMAS = textwrap.dedent("""\
    despliegues:
      app: {ct: 201, env: /opt/app/.env, unidad: app-backend, reinicio: systemd, prueba_funcional: {tipo: http, url: "http://127.0.0.1:8080/salud", espera: 200, timeout: 7}}
      otra: {ct: 202, env: /opt/otra/.env, reinicio: ninguno}
    """)


def _registro(datos, texto):
    (datos / "ops/vault-mapa.yaml").write_text(texto)
    with open(datos / "ops/vault-mapa.yaml", "a") as f:
        f.write(SECRETOS)


def _ordenes_nuevas(n):
    """Órdenes que solo existen con los campos nuevos (las de siempre también usan is-active)."""
    nuevas = ("curl", 'case "$s" in', "sh -c 'systemctl restart")
    return [c for _, c, _ in n.llamadas if any(x in c for x in nuevas)]




def test_si_el_healthcheck_falla_la_prueba_no_corre(datos, monkeypatch, capsys):
    _con_prueba(datos)
    d = sin_fallos_al_arrancar(Destino())
    d.prueba = "200"
    d.estados = [("app", "Up 2 minutes (unhealthy)")]
    d.secuencia_estados = [d.estados] * 40
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "prueba_http" not in d.operaciones(), "una prueba funcional no se lanza sobre un servicio enfermo"


def test_sin_los_campos_nuevos_no_se_emite_ninguna_orden_nueva(datos, monkeypatch):
    """Un registro sin `reinicio` ni `prueba_funcional` hace lo de siempre: ni prueba, ni reinicio de unidad
    para el principal (compose), ni operaciones que no existían."""
    d = sin_fallos_al_arrancar(Destino())
    d.compose = {"/opt/app"}
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert "prueba_http" not in d.operaciones()
    assert "recrear" in d.operaciones() and "reiniciar" not in d.operaciones()   # compose, como siempre


# ── --ct-destino (0.2.1): el programa de un CT, en otro CT ─────────────────────

def test_ct_destino_en_ensayo_compara_en_el_destino_y_no_toca_nada(datos, monkeypatch, capsys):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--ct-destino", "202"], d, monkeypatch) == 0
    out = capsys.readouterr().out
    assert "═══ CT202 · app · /opt/app/.env" in out and "Programa de CT201, desplegado en CT202" in out
    assert "Dry-run. Añade --aplicar para desplegar." in out
    assert not {"escribir", "reiniciar", "recrear", "cerrojo_tomar"} & set(d.operaciones())


def test_ct_destino_aplicar_escribe_el_programa_del_origen_en_el_destino_y_lo_anota(datos, monkeypatch, capsys,
                                                                                     tmp_path):
    diario_dir = tmp_path / "diario"
    monkeypatch.setenv("BOVEDA_DIARIO", str(diario_dir))
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--ct-destino", "202", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    lugares = [(o, a[0]) for o, a, _ in d.llamadas if o == "escribir"]
    # el programa del origen (su principal y su secundario) y ningún fichero del CT de origen
    assert lugares == [("escribir", "/opt/app/.env"), ("escribir", "/opt/app/worker.env")]
    assert d.cerrojo is None, "el cerrojo se suelta al acabar"
    import json
    eventos = [json.loads(l) for l in (diario_dir / "diario.jsonl").read_text().splitlines()]
    red = [e for e in eventos if e.get("evento") == "redespliegue"]
    assert len(red) == 1 and red[0]["origen"] == "201" and red[0]["destino"] == "202" \
        and red[0]["programa"] == "app"
    assert SECRETO not in capsys.readouterr().out


@pytest.mark.parametrize("extra,rc", [
    (["--ct-destino", "x1"], 2),            # no es un guest
    (["--ct-destino", "0202"], 2),          # con ceros a la izquierda
    (["--ct-destino", "201"], 2),           # el mismo CT de origen
    (["--ct-destino"], 2),                  # sin valor
    (["--ct-destino", "202", "--rollback", "20260101-000000"], 2),
    (["--ct-destino", "202", "--reiniciar"], 2),
])
def test_ct_destino_invalido_no_toca_nada(datos, monkeypatch, capsys, extra, rc):
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", *extra, "--aplicar", "--desatendido"], d, monkeypatch) == rc
    assert not {"escribir", "reiniciar", "recrear", "cerrojo_tomar"} & set(d.operaciones())


def test_ct_destino_en_la_lista_fija_de_prohibidos_no_se_despliega(datos, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_AGENTES_PROHIBIDOS", "202")
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--ct-destino", "202", "--aplicar", "--desatendido"], d, monkeypatch) == 1
    assert "no puede ser destino" in capsys.readouterr().err
    assert not {"escribir", "reiniciar", "cerrojo_tomar"} & set(d.operaciones())


def test_ct_destino_fuera_de_la_lista_de_prohibidos_si_se_puede(datos, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_AGENTES_PROHIBIDOS", "111")
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--ct-destino", "202"], d, monkeypatch) == 0


def test_sin_ct_destino_el_despliegue_es_el_de_siempre(datos, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("BOVEDA_DIARIO", str(tmp_path / "diario"))
    d = sin_fallos_al_arrancar(Destino())
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == 0
    assert not (tmp_path / "diario" / "diario.jsonl").exists(), "sin la opción, el diario no se toca"
    assert "Programa de CT" not in capsys.readouterr().out
