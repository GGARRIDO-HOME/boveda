"""Pruebas del lado cliente (paso 2c): construcción de órdenes, `ssh` con opciones estrictas, validación de
lo que vuelve y generación de la configuración del nodo desde el registro.

Las órdenes pasan por un `ssh` falso (tests/orden_fakes.py) que ejecuta el envoltorio como lo haría
`sshd` con `command=`, así que cliente y envoltorio se prueban juntos. Las salidas hostiles
(enormes, huellas que no son, códigos raros) las da el `ssh` falso en distintos modos.
"""
import hashlib
import pathlib
import shlex
import textwrap

import pytest

from orden_fakes import Banco
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import datos as D

VALOR_RARO = 'v4l0r "con comillas" \'simples\' a=b $HOME y espacios `x`'.encode()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def banco(tmp_path):
    return Banco(tmp_path)


def cliente(banco, modo="normal"):
    topo = D.Topologia(nodo_por_defecto="nodo1", nodos={"129": "nodo2"})
    conexiones = {
        "nodo1": op.Conexion(host="nodo1", clave=banco.raiz / "clave", known_hosts=banco.raiz / "kh",
                          ssh=str(banco.ssh_falso(modo))),
        "nodo2": op.Conexion(host="nodo2", clave=banco.raiz / "clave", known_hosts=banco.raiz / "kh",
                            ssh=str(banco.ssh_falso(modo))),
    }
    return op.Orden(conexiones, topo)


def llamadas_ssh(banco):
    return [e for e in banco.ejecutado() if e[0] == "ssh"]


# ── ejecución por ssh, de punta a punta ─────────────────────────────────────

def test_escribir_por_ssh_devuelve_la_huella_del_contenido(banco):
    o = cliente(banco)
    lugar = o.en_ct(201)
    ruta = banco.p("opt/app/.env")
    h = o.escribir(lugar, ruta, b"A=1\n", "0600", "nuevo")
    assert h.huella == sha(b"A=1\n") and (h.modo, h.dueno.split(":")[0]) == ("600", h.dueno.split(":")[0])
    assert open(ruta, "rb").read() == b"A=1\n"


def test_la_orden_ssh_lleva_las_opciones_estrictas(banco):
    o = cliente(banco)
    o.reiniciar(o.en_ct(201), "app-backend")
    args = llamadas_ssh(banco)[-1][1:]
    for esperado in ("BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes",
                     "IdentityAgent=none", "ForwardAgent=no", "ClearAllForwardings=yes"):
        assert esperado in args, esperado
    assert f"UserKnownHostsFile={banco.raiz / 'kh'}" in args
    assert args[args.index("-l") + 1] == "root"
    assert args[args.index("--") + 1] == "nodo1"
    remota = args[-1]
    assert shlex.split(remota) == ["reiniciar", "201", "app-backend"]


def test_el_valor_nunca_va_en_argv_ni_en_la_orden_remota(banco):
    o = cliente(banco)
    ruta = banco.p("opt/app/.env")
    o.escribir(o.en_ct(201), ruta, VALOR_RARO, "0600", "nuevo")
    o.postgres_fila(o.en_ct(201), "dashboard_v2", "public.paneles", "valor", "id=7", VALOR_RARO)
    texto = banco.log.read_text()
    assert "v4l0r" not in texto and "comillas" not in texto
    for llamada in banco.ejecutado():
        assert not any("v4l0r" in a for a in llamada)


def test_postgres_fila_por_ssh_comprueba_la_huella(banco):
    o = cliente(banco)
    h = o.postgres_fila(o.en_ct(201), "dashboard_v2", "public.paneles", "valor", "id=7", VALOR_RARO)
    assert h == sha(VALOR_RARO)


def test_la_huella_de_postgres_tiene_que_ser_la_del_valor(banco):
    with pytest.raises(op.ComprobacionFallida, match="no es la del valor"):
        op._huella_postgres(b"sha256 " + b"0" * 64 + b"\n", VALOR_RARO)


def test_leer_estado_en_fallo_recrear_y_postfix_por_ssh(banco):
    banco.fijar(activo="active", fallidas=["cron.service"])
    pathlib.Path(banco.p("opt/app/.env")).write_bytes(b"A=1\n")
    o = cliente(banco)
    assert o.leer(o.en_ct(201), banco.p("opt/app/.env")) == b"A=1\n"
    assert o.estado(o.en_ct(201), "app-backend") == "active"
    assert o.en_fallo(o.en_ct(201)) == ["cron.service"]
    o.recrear(o.en_ct(201), banco.p("opt/app"))
    o.postfix_recargar(o.lugar_nodo("nodo1"), banco.p("etc/postfix/sasl_passwd"))


def test_leer_escribir_dentro_por_ssh(banco):
    o = cliente(banco)
    ruta = banco.p("var/www/config.php")
    h = o.escribir_dentro(o.en_ct(201), "nextcloud_app", ruta, b"<?php ?>\n", "0640", "nuevo")
    assert h.huella == sha(b"<?php ?>\n")
    assert o.leer_dentro(o.en_ct(201), "nextcloud_app", ruta) == b"<?php ?>\n"


def test_codigos_del_nodo_se_traducen_a_excepciones(banco):
    o = cliente(banco)
    ruta = banco.p("opt/app/.env")
    with pytest.raises(op.NoExiste):
        o.leer(o.en_ct(201), ruta)
    pathlib.Path(ruta).write_bytes(b"A=1\n")
    with pytest.raises(op.CambioConcurrente):
        o.escribir(o.en_ct(201), ruta, b"B=2\n", "0600", sha(b"OTRO"))
    with pytest.raises(op.OrdenRechazada):
        o.reiniciar(o.en_ct(201), "no-permitida")
    assert open(ruta, "rb").read() == b"A=1\n"


# ── validación antes de enviar ──────────────────────────────────────────────

@pytest.mark.parametrize("ruta", ["/opt/app/.env;id", "opt/app/.env", "/opt/app/../x", "/opt/$x", '/opt/"x"'])
def test_argumento_no_valido_no_llega_a_ssh(banco, ruta):
    o = cliente(banco)
    with pytest.raises(op.OrdenRechazada):
        o.leer(o.en_ct(201), ruta)
    assert llamadas_ssh(banco) == []


def test_contenido_vacio_no_se_envia(banco):
    o = cliente(banco)
    with pytest.raises(op.OrdenRechazada):
        o.escribir(o.en_ct(201), banco.p("opt/app/.env"), b"", "0600", "nuevo")
    assert llamadas_ssh(banco) == []


def test_ct_que_no_es_numero_no_se_enruta(banco):
    o = cliente(banco)
    with pytest.raises(op.OrdenRechazada):
        o.en_ct("nodo")
    with pytest.raises(op.OrdenRechazada):
        o.en_ct("20;1")


def test_una_vm_se_enruta_por_la_orden_de_su_nodo(banco):
    """0.5: el nodo decide si el guest es CT o VM (por /etc/pve); el cliente lo manda igual."""
    topo = D.Topologia(nodo_por_defecto="nodo1", nodos={"111": "nodo2"}, vms=frozenset({"111"}))
    assert op.Orden({}, topo).en_ct(111) == op.Lugar("nodo2", "111")


def test_nodo_sin_conexion_configurada(banco):
    o = op.Orden({}, D.Topologia(nodo_por_defecto="nodo1"))
    with pytest.raises(op.ErrorConexion):
        o.reiniciar(o.en_ct(201), "app-backend")


# ── salidas hostiles del nodo ───────────────────────────────────────────────

def test_salida_enorme_se_corta(banco):
    o = cliente(banco, "enorme")
    with pytest.raises(op.SalidaExcesiva):
        o.leer(o.en_ct(201), banco.p("opt/app/.env"))


def test_huella_mal_formada_se_rechaza(banco):
    o = cliente(banco, "huella_mala")
    with pytest.raises(op.ComprobacionFallida):
        o.escribir(o.en_ct(201), banco.p("opt/app/.env"), b"A=1\n", "0600", "nuevo")


def test_huella_de_otro_contenido_se_rechaza(banco):
    o = cliente(banco, "huella_ajena")
    with pytest.raises(op.ComprobacionFallida):
        o.escribir(o.en_ct(201), banco.p("opt/app/.env"), b"A=1\n", "0600", "nuevo")
    with pytest.raises(op.ComprobacionFallida):
        o.postgres_fila(o.en_ct(201), "dashboard_v2", "public.paneles", "valor", "id=7", b"x")


def test_estado_con_basura_se_rechaza(banco):
    o = cliente(banco, "estado_sucio")
    with pytest.raises(op.ComprobacionFallida):
        o.estado(o.en_ct(201), "app-backend")


def test_lista_de_fallos_con_nombres_raros_se_rechaza(banco):
    o = cliente(banco, "lista_sucia")
    with pytest.raises(op.ComprobacionFallida):
        o.en_fallo(o.en_ct(201))


def test_codigo_de_salida_desconocido_no_es_exito(banco):
    o = cliente(banco, "rc99")
    with pytest.raises(op.ErrorOrden) as e:
        o.reiniciar(o.en_ct(201), "app-backend")
    assert type(e.value) is op.ErrorOrden


def test_fallo_de_ssh_es_error_de_conexion(banco):
    o = cliente(banco, "rc255")
    with pytest.raises(op.ErrorConexion):
        o.reiniciar(o.en_ct(201), "app-backend")


# ── configuración del nodo, desde el registro ───────────────────────────────

MAPA = textwrap.dedent("""\
    esquema: 1
    services:
      litellm_key:
        rotacion: interna
        destinos:
          - {ct: 118, servicio: litellm, var: LITELLM_KEY}
          - {ct: 118, fichero: /opt/litellm/extra.env, var: X}
      pg_panel:
        rotacion: postgres
        destinos:
          - {ct: 129, formato: postgres_fila, fichero: dashboard_v2, var: "public.paneles.valor:id=7"}
      smtp:
        rotacion: externa
        destinos:
          - {ct: nodo1, fichero: /etc/postfix/sasl_passwd, formato: postfix_sasl}
          - {ct: nodo2, fichero: /etc/postfix/sasl_passwd, formato: postfix_sasl}
      tg:
        rotacion: externa
        destinos:
          - {ct: nodo1, fichero: /root/secrets/bot_token, formato: fichero}
      nc:
        rotacion: interna
        destinos:
          - {ct: 128, formato: php, fichero: /var/www/config.php, dentro: nextcloud_app, modo: '0640'}
          - {ct: 128, fichero: "config.php (clave smtp)", escritura: manual_occ}
    infrastructure:
      tls:
        rotacion: derivada
        destinos:
          - {ct: 129, fichero: /opt/dashboard/tls.pem, formato: pem}
    despliegues:
      litellm: {ct: 118, env: /opt/litellm/.env}
      dashboard-v2: {ct: 129, env: /opt/dashboard/.env, unidad: dash-unit}
    """)

BOVEDA_YAML = textwrap.dedent("""\
    topologia:
      nodo_por_defecto: nodo1
      nodos: {129: nodo2}
    """)


@pytest.fixture
def datos(tmp_path):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(MAPA)
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    return D.Datos.desde(tmp_path)


def test_configuracion_de_nodo1_solo_lleva_lo_de_nodo1(datos):
    cfg = op.configuracion_nodo(datos, "nodo1", ignorar_no_cubiertos=False)
    assert set(cfg["cts"]) == {"118", "128"}
    assert "129" not in cfg["cts"]
    # extra.env es una variable de un .env (formato env_linea): ese formato no fija el modo del fichero
    assert cfg["cts"]["118"]["ficheros"] == {"/opt/litellm/.env": "0600", "/opt/litellm/extra.env": "-"}
    assert cfg["cts"]["118"]["directorios_compose"] == ["/opt/litellm"]
    assert cfg["cts"]["118"]["unidades"] == ["litellm"]
    # php es un formato parcial: el modo del fichero no lo fija la bóveda, aunque el registro lo declare
    assert cfg["cts"]["128"]["contenedores"] == {"nextcloud_app": {"/var/www/config.php": "-"}}
    assert cfg["nodo_ficheros"] == {"/etc/postfix/sasl_passwd": "0600",
                                    "/root/secrets/bot_token": "0600"}
    assert cfg["postfix_mapa"] == "/etc/postfix/sasl_passwd"


def test_configuracion_de_nodo2_lleva_postgres_y_su_unidad(datos):
    cfg = op.configuracion_nodo(datos, "nodo2")
    assert set(cfg["cts"]) == {"129"}
    c = cfg["cts"]["129"]
    assert c["unidades"] == ["dash-unit"]
    assert c["ficheros"] == {"/opt/dashboard/.env": "0600", "/opt/dashboard/tls.pem": "0600"}
    assert c["postgres"] == {"dashboard_v2": {"public.paneles": {"columnas": ["valor"], "condiciones": ["id"]}}}
    assert cfg["postfix_mapa"] == "/etc/postfix/sasl_passwd"


def test_los_manuales_se_cuentan_aparte_y_no_van_a_la_configuracion(datos):
    res = op.construir(datos, "nodo1")
    assert res.manuales == 1
    assert res.no_cubiertos == []
    assert "config.php (clave smtp)" not in op.serializar(res.configuracion)


def test_la_configuracion_se_puede_cargar_en_el_nodo(datos, tmp_path):
    cfg = op.configuracion_nodo(datos, "nodo1")
    ruta = tmp_path / "orden-forzada.json"
    ruta.write_text(op.serializar(cfg))
    ruta.chmod(0o644)
    assert of.cargar_configuracion(str(ruta))["cts"].keys() == {"118", "128"}
    # Serializar dos veces da el mismo texto
    assert op.serializar(cfg) == op.serializar(op.configuracion_nodo(datos, "nodo1"))


def test_una_vm_con_destinos_entra_en_la_configuracion_de_su_nodo(tmp_path):
    """0.5: las VM van por el agente de QEMU (la orden forzada); su programa y sus destinos entran como los de un CT."""
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(textwrap.dedent("""\
        esquema: 1
        services:
          vmsec:
            rotacion: interna
            destinos:
              - {ct: 111, servicio: x, var: VM_VAR}
        despliegues:
          x: {ct: 111, env: /opt/x/.env}
        """))
    (tmp_path / "boveda.yaml").write_text("topologia: {nodo_por_defecto: nodo1, nodos: {111: nodo2}, vms: [111]}\n")
    d = D.Datos.desde(tmp_path)
    cfg = op.configuracion_nodo(d, "nodo2")
    assert cfg["cts"]["111"]["ficheros"] == {"/opt/x/.env": "0600"}
    assert op.construir(d, "nodo2").no_cubiertos == []


def test_destino_sin_ruta_queda_como_no_cubierto(tmp_path):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(textwrap.dedent("""\
        esquema: 1
        services:
          huerfano:
            rotacion: interna
            destinos:
              - {ct: 118, var: SIN_RUTA}
        despliegues:
          litellm: {ct: 118, env: /opt/litellm/.env}
        """))
    (tmp_path / "boveda.yaml").write_text("topologia: {nodo_por_defecto: nodo1}\n")
    res = op.construir(D.Datos.desde(tmp_path), "nodo1")
    assert res.no_cubiertos and "sin fichero" in res.no_cubiertos[0][1]
    with pytest.raises(op.NoCubierto):
        op.configuracion_nodo(D.Datos.desde(tmp_path), "nodo1")


def test_ruta_con_espacio_no_se_genera(tmp_path, monkeypatch):
    """Dos barreras: el esquema 1 ya rechaza la ruta (desde el 2026-11-14), y el
    generador también, por si le llega un registro sin validar."""
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(textwrap.dedent("""\
        esquema: 1
        services:
          raro:
            rotacion: interna
            destinos:
              - {ct: 118, fichero: "/opt/litellm/mi .env", var: X}
        despliegues:
          litellm: {ct: 118, env: /opt/litellm/.env}
        """))
    (tmp_path / "boveda.yaml").write_text("topologia: {nodo_por_defecto: nodo1}\n")
    from boveda.motor import registro
    with pytest.raises(registro.ErrorRegistro, match="ruta absoluta sin comillas"):
        op.construir(D.Datos.desde(tmp_path), "nodo1")
    monkeypatch.setattr(registro, "validar", lambda datos: [])
    res = op.construir(D.Datos.desde(tmp_path), "nodo1")
    assert any("no permitida" in m for _, m in res.no_cubiertos)


# ── el modo por ruta: un formato parcial no le quita el modo fijado (paso 10.9) ─

def _datos_de(tmp_path, mapa):
    (tmp_path / "ops").mkdir(exist_ok=True)
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(mapa)
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    return D.Datos.desde(tmp_path)


MAPA_MISMA_RUTA = textwrap.dedent("""\
    esquema: 1
    services:
      uno:
        rotacion: interna
        destinos:
          - {ct: 118, fichero: /opt/litellm/.env, var: UNO}
    despliegues:
      litellm: {ct: 118, env: /opt/litellm/.env}
    """)


def test_un_formato_parcial_no_le_quita_el_modo_al_env_del_desplegador(tmp_path):
    cfg = op.configuracion_nodo(_datos_de(tmp_path, MAPA_MISMA_RUTA), "nodo1")
    assert cfg["cts"]["118"]["ficheros"]["/opt/litellm/.env"] == "0600"


MAPA_MODOS_DISTINTOS = textwrap.dedent("""\
    esquema: 1
    services:
      uno:
        rotacion: interna
        destinos:
          - {ct: 118, fichero: /opt/litellm/.env, formato: fichero, modo: '0640'}
    despliegues:
      litellm: {ct: 118, env: /opt/litellm/.env}
    """)


def test_dos_modos_fijados_distintos_para_una_ruta_son_un_conflicto(tmp_path):
    with pytest.raises(op.NoCubierto, match="dos modos fijados distintos"):
        op.configuracion_nodo(_datos_de(tmp_path, MAPA_MODOS_DISTINTOS), "nodo1")


MAPA_DUENO = textwrap.dedent("""\
    esquema: 1
    services:
      uno:
        rotacion: interna
        destinos:
          - {ct: 118, fichero: /opt/litellm/clave.pem, formato: pem, modo: '0400', dueno: root}
    despliegues:
      litellm: {ct: 118, env: /opt/litellm/.env}
    """)


def test_el_dueno_de_un_fichero_entero_llega_a_la_configuracion(tmp_path):
    cfg = op.configuracion_nodo(_datos_de(tmp_path, MAPA_DUENO), "nodo1")
    assert cfg["cts"]["118"]["ficheros"]["/opt/litellm/clave.pem"] == "0400 root"
