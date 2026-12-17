"""Pruebas de la orden forzada (paso 2c): el envoltorio se ejecuta como proceso, con SSH_ORIGINAL_COMMAND
y binarios falsos (tests/orden_fakes.py). Ninguna prueba toca un nodo.

Lo que cubren: cada operación en su caso bueno; entradas hostiles (inyección por cada argumento, CT
ajeno, rutas parecidas, `..`, enlaces, operación inexistente, demasiados argumentos); salidas hostiles
del CT (salida enorme, huella que no coincide); que ningún valor llega a argv; que la escritura
conserva el inodo y deja como mucho dos copias; y que la configuración mala se niega (fallo cerrado).
"""
import hashlib
import json
import os
import pathlib
import sys

import pytest

from orden_fakes import Banco, ENVOLTORIO
from boveda.conectores import orden_forzada as of

VALOR_RARO = 'v4l0r "con comillas" \'simples\' a=b $HOME y espacios `x`'.encode()


@pytest.fixture
def banco(tmp_path):
    return Banco(tmp_path)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def rechazada(banco, linea, entrada=None):
    rc, out, err = banco.orden(linea, entrada)
    assert rc == of.RECHAZO, (rc, err)
    assert banco.ejecutado() == [], "una orden rechazada no puede ejecutar nada"
    return err


# ── operaciones en su caso bueno ────────────────────────────────────────────

def test_leer_devuelve_el_contenido(banco):
    f = pathlib.Path(banco.p("opt/app/.env"))
    f.write_bytes(b"A=1\n")
    rc, out, err = banco.orden("leer 201 " + banco.p("opt/app/.env"))
    assert rc == 0, err
    assert out == b"A=1\n"


def test_leer_fichero_que_no_existe_da_3(banco):
    rc, _, _ = banco.orden("leer 201 " + banco.p("opt/app/.env"))
    assert rc == of.NO_EXISTE


def test_leer_enlace_simbolico_da_6(banco):
    real = pathlib.Path(banco.p("root/secrets/real"))
    real.write_bytes(b"secreto")
    enlace = pathlib.Path(banco.p("opt/app/.env"))
    enlace.symlink_to(real)
    rc, out, _ = banco.orden("leer 201 " + str(enlace))
    assert rc == of.COMPROBACION
    assert out == b""


def test_leer_fichero_enorme_corta_con_5(banco):
    pathlib.Path(banco.p("opt/app/.env")).write_bytes(b"x" * ((1 << 20) + 10))
    rc, out, _ = banco.orden("leer 201 " + banco.p("opt/app/.env"))
    assert rc == of.DEMASIADA
    assert len(out) <= (1 << 20) + 65536


def test_escribir_nuevo_crea_con_modo_y_devuelve_huella(banco):
    ruta = banco.p("opt/app/.env")
    rc, out, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == 0, err
    # «sha256 HUELLA MODO USUARIO:GRUPO»: la huella, el modo y el dueño que confirma stat
    assert out.decode().split()[:3] == ["sha256", sha(b"A=1\n"), "600"]
    assert pathlib.Path(ruta).read_bytes() == b"A=1\n"
    assert oct(pathlib.Path(ruta).stat().st_mode & 0o777) == "0o600"


def test_escribir_con_huella_previa_correcta_hace_copia(banco):
    ruta = banco.p("opt/app/.env")
    pathlib.Path(ruta).write_bytes(b"VIEJO=1\n")
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {sha(b'VIEJO=1' + b'\n')} - 20260101-010101", entrada=b"NUEVO=2\n")
    assert rc == 0, err
    assert pathlib.Path(ruta).read_bytes() == b"NUEVO=2\n"
    copias = banco.copias(ruta)
    assert len(copias) == 1
    assert copias[0].read_bytes() == b"VIEJO=1\n"
    assert oct(copias[0].stat().st_mode & 0o777) == "0o600"


def test_escribir_con_huella_previa_distinta_no_toca_nada(banco):
    ruta = banco.p("opt/app/.env")
    pathlib.Path(ruta).write_bytes(b"ACTUAL=1\n")
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 {sha(b'OTRA')} - 20260101-010101", entrada=b"X=1\n")
    assert rc == of.CAMBIO
    assert pathlib.Path(ruta).read_bytes() == b"ACTUAL=1\n"
    assert banco.copias(ruta) == []


def test_escribir_nuevo_sobre_fichero_existente_da_7(banco):
    ruta = banco.p("opt/app/.env")
    pathlib.Path(ruta).write_bytes(b"ACTUAL=1\n")
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"X=1\n")
    assert rc == of.CAMBIO
    assert pathlib.Path(ruta).read_bytes() == b"ACTUAL=1\n"


def test_escribir_con_modo_distinto_al_de_la_configuracion_rechaza(banco):
    ruta = banco.p("opt/app/.env")
    err = rechazada(banco, f"escribir 201 {ruta} 0640 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert "modo" in err


def test_escribir_contenido_vacio_rechaza_sin_ejecutar(banco):
    rechazada(banco, f"escribir 201 {banco.p('opt/app/.env')} 0600 nuevo - 20260101-010101", entrada=b"")


def test_escribir_cambia_el_inodo_y_queda_declarado(banco):
    """La escritura es por renombrado (paso 10.9, revisión): el inodo cambia. Un bind mount de un solo fichero en
    un contenedor sigue viendo el viejo hasta recrear el servicio. Declarado en docs/ORDEN-FORZADA.md."""
    ruta = banco.p("opt/app/.env")
    banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    ino = os.stat(ruta).st_ino
    previo = sha(b"A=1\n")
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {previo} - 20260101-010101", entrada=b"A=2\n")
    assert rc == 0, err
    assert os.stat(ruta).st_ino != ino


def test_escribir_deja_como_mucho_dos_copias(banco):
    """Con tres copias antiguas, la escritura deja dos: la nueva y la más reciente de las viejas.

    Las copias antiguas llevan fechas fijas: dos escrituras en el mismo segundo comparten nombre de copia
    y no probarían la retención."""
    ruta = banco.p("opt/app/.env")
    pathlib.Path(ruta).write_bytes(b"V0\n")
    for i, fecha in enumerate((1_000_000, 2_000_000, 3_000_000), 1):
        vieja = pathlib.Path(f"{ruta}.bak-2020010{i}-000000")
        vieja.write_bytes(b"antigua\n")
        os.utime(vieja, (fecha, fecha))
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {sha(b'V0' + b'\n')} - 20260101-010101", entrada=b"V1\n")
    assert rc == 0, err
    assert len(banco.copias(ruta)) == 2
    assert pathlib.Path(f"{ruta}.bak-20200103-000000").exists()
    assert not pathlib.Path(f"{ruta}.bak-20200101-000000").exists()
    import re
    nueva = [c for c in banco.copias(ruta) if "2020" not in c.name]
    assert len(nueva) == 1 and re.fullmatch(r"\.env\.bak-[0-9]{8}-[0-9]{6}", nueva[0].name), nueva
    assert pathlib.Path(ruta).read_bytes() == b"V1\n"


def test_escribir_repetido_nunca_deja_mas_de_dos_copias(banco):
    ruta = banco.p("opt/app/.env")
    banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"V0\n")
    for i in range(1, 5):
        previo = sha(f"V{i - 1}\n".encode())
        rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {previo} - 20260101-010101", entrada=f"V{i}\n".encode())
        assert rc == 0, err
        assert len(banco.copias(ruta)) <= 2
    assert pathlib.Path(ruta).read_bytes() == b"V4\n"


def test_escribir_sobre_enlace_simbolico_no_escribe_a_traves(banco):
    """Un destino que es un enlace se rechaza (cambio desde que se leyó): el inodo del nombre no es el que se leyó
    por el descriptor, y el fichero al que apunta no cambia ni el enlace se sustituye."""
    real = pathlib.Path(banco.p("root/secrets/real"))
    real.write_bytes(b"ORIGINAL\n")
    enlace = pathlib.Path(banco.p("opt/app/.env"))
    enlace.symlink_to(real)
    rc, _, err = banco.orden(f"escribir 201 {enlace} 0600 {sha(b'ORIGINAL' + b'\n')} - 20260101-010101 "
                             f"{sha(b'X' + b'\n')}", entrada=b"X\n")
    assert rc == 7, err
    assert real.read_bytes() == b"ORIGINAL\n"
    assert enlace.is_symlink()


def test_escribir_si_el_ct_devuelve_otra_huella_da_6(banco):
    ruta = banco.p("opt/app/.env")
    banco.fijar(mentir=True)
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == of.COMPROBACION


def test_escribir_si_el_ct_deja_el_fichero_vacio_da_6(banco):
    ruta = banco.p("opt/app/.env")
    banco.fijar(vaciar_stdin=True)
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == of.COMPROBACION


def test_escribir_dentro_pasa_por_docker_exec_del_ct(banco):
    ruta = banco.p("var/www/config.php")
    rc, out, err = banco.orden(f"escribir_dentro 201 nextcloud_app {ruta} 0640 nuevo - 20260101-010101",
                               entrada=b"<?php ?>\n")
    assert rc == 0, err
    assert pathlib.Path(ruta).read_bytes() == b"<?php ?>\n"
    nombres = [e[0] for e in banco.ejecutado()]
    assert "docker" in nombres and "pct" in nombres


def test_leer_dentro(banco):
    ruta = banco.p("var/www/config.php")
    pathlib.Path(ruta).write_bytes(b"cfg\n")
    rc, out, err = banco.orden(f"leer_dentro 201 nextcloud_app {ruta}")
    assert rc == 0, err
    assert out == b"cfg\n"


def test_recrear_usa_las_etiquetas_de_compose(banco):
    d = banco.p("opt/app")
    banco.fijar(labels=f"{d}/docker-compose.yml,{d}/docker-compose.override.yml")
    rc, _, err = banco.orden(f"recrear 201 {d}")
    assert rc == 0, err
    up = [e for e in banco.ejecutado() if e[0] == "docker" and "up" in e]
    assert up, banco.ejecutado()
    args = up[-1]
    assert "--force-recreate" in args
    assert f"{d}/docker-compose.override.yml" in args


def test_recrear_sin_etiqueta_usa_docker_compose_yml(banco):
    d = banco.p("opt/app")
    rc, _, err = banco.orden(f"recrear 201 {d}")
    assert rc == 0, err
    up = [e for e in banco.ejecutado() if e[0] == "docker" and "up" in e][-1]
    assert up[1:] == ["compose", "-f", "docker-compose.yml", "up", "-d", "--force-recreate"]


@pytest.mark.parametrize("nombre", ["compose.yaml", "compose.yml", "docker-compose.yaml"])
def test_recrear_acepta_los_nombres_de_compose_de_hoy(banco, nombre):
    """Ensayo real de la 0.7.2: un proyecto con compose.yaml (el nombre por defecto de docker compose) daba «no
    existe» y la entrega acababa en `systemctl restart` de una unidad que no hay."""
    d = banco.p("opt/app")
    pathlib.Path(d, "docker-compose.yml").unlink()
    pathlib.Path(d, nombre).write_text("services: {}\n")
    rc, _, err = banco.orden(f"recrear 201 {d}")
    assert rc == 0, err
    up = [e for e in banco.ejecutado() if e[0] == "docker" and "up" in e][-1]
    assert up[1:] == ["compose", "-f", nombre, "up", "-d", "--force-recreate"]


def test_recrear_sin_fichero_de_compose_es_no_existe(banco):
    d = banco.p("opt/app")
    pathlib.Path(d, "docker-compose.yml").unlink()
    rc, _, err = banco.orden(f"recrear 201 {d}")
    assert rc == 3, err
    assert not [e for e in banco.ejecutado() if e[0] == "docker" and "up" in e]


def test_reiniciar_unidad_permitida(banco):
    rc, _, err = banco.orden("reiniciar 201 app-backend")
    assert rc == 0, err
    assert ["systemctl", "restart", "app-backend"] in banco.ejecutado()


def test_estado_y_en_fallo(banco):
    banco.fijar(activo="inactive", fallidas=["cron.service", "mal-unit.service"])
    rc, out, _ = banco.orden("estado 201 app-backend")
    assert rc == 0 and out.strip() == b"inactive"
    rc, out, _ = banco.orden("en_fallo 201")
    assert rc == 0
    assert out.decode().split() == ["cron.service", "mal-unit.service"]


def test_postgres_fila_valor_por_stdin_y_huella(banco):
    rc, out, err = banco.orden("postgres_fila 201 dashboard_v2 public.paneles valor id=7", entrada=VALOR_RARO)
    assert rc == 0, err
    assert out == f"sha256 {sha(VALOR_RARO)}\n".encode()


def test_postgres_fila_sin_fila_da_6(banco):
    banco.fijar(filas=0)
    rc, _, _ = banco.orden("postgres_fila 201 dashboard_v2 public.paneles valor id=7", entrada=b"x")
    assert rc == of.COMPROBACION


def test_postfix_recargar_postmap_y_reload_en_el_nodo(banco):
    rc, _, err = banco.orden(f"postfix_recargar nodo {banco.p('etc/postfix/sasl_passwd')}")
    assert rc == 0, err
    llamadas = banco.ejecutado()
    assert ["postmap", banco.p("etc/postfix/sasl_passwd")] in llamadas
    assert ["systemctl", "reload", "postfix"] in llamadas


def test_leer_fichero_del_nodo(banco):
    f = pathlib.Path(banco.p("root/secrets/bot_token"))
    f.write_bytes(b"tok\n")
    f.chmod(0o600)            # un secreto de root (la comprobación del nodo lo exige, N4)
    rc, out, err = banco.orden("leer nodo " + str(f))
    assert rc == 0, err
    assert out == b"tok\n"


def test_el_registro_no_guarda_contenidos_ni_valores(banco):
    ruta = banco.p("opt/app/.env")
    banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=VALOR_RARO)
    banco.orden("postgres_fila 201 dashboard_v2 public.paneles valor id=7", entrada=VALOR_RARO)
    texto = banco.registro_texto()
    assert "op=escribir" in texto and "op=postgres_fila" in texto
    assert VALOR_RARO.decode() not in texto
    assert "v4l0r" not in texto


def test_ningun_valor_llega_a_argv_ni_a_los_binarios(banco):
    ruta = banco.p("opt/app/.env")
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=VALOR_RARO)
    assert rc == 0
    rc, _, _ = banco.orden("postgres_fila 201 dashboard_v2 public.paneles valor id=7", entrada=VALOR_RARO)
    assert rc == 0
    texto = banco.log.read_text()
    assert "v4l0r" not in texto
    assert "comillas" not in texto
    for llamada in banco.ejecutado():
        assert not any("v4l0r" in a for a in llamada)


def test_postgres_sql_solo_lleva_identificadores(banco):
    banco.orden("postgres_fila 201 dashboard_v2 public.paneles valor id=7", entrada=b"x")
    psql = [e for e in banco.ejecutado() if e[0] == "runuser"]
    assert psql
    sql = " ".join(psql[-1])
    assert "UPDATE public.paneles SET valor = pg_read_file('/dev/shm/.boveda-" in sql
    assert "WHERE id = 7" in sql


# ── entradas hostiles ───────────────────────────────────────────────────────

@pytest.mark.parametrize("linea", [
    "sh 201 /x",
    "leer;id 201 /opt/app/.env",
    "",
    "   ",
    "LEER 201 /opt/app/.env",
    "../leer 201 /opt/app/.env",
])
def test_operacion_desconocida_o_vacia_se_rechaza(banco, linea):
    rechazada(banco, linea)


@pytest.mark.parametrize("linea", [
    "leer 201",
    "leer 201 /opt/app/.env extra",
    "escribir 201 /opt/app/.env 0600",
    "en_fallo",
    "postgres_fila 201 dashboard_v2 public.paneles valor",
])
def test_numero_de_argumentos_distinto_se_rechaza(banco, linea):
    rechazada(banco, linea)


def test_ct_ajeno_se_rechaza(banco):
    rechazada(banco, "leer 999 " + banco.p("opt/app/.env"))
    rechazada(banco, "en_fallo 999")


def test_ct_nodo_en_operaciones_de_ct(banco):
    rechazada(banco, "reiniciar nodo app-backend")


@pytest.mark.parametrize("sufijo", [".bak", "x", "/hijo", ".env/", "/../app/.env"])
def test_ruta_parecida_a_una_permitida_se_rechaza(banco, sufijo):
    base = banco.p("opt/app/.env")
    rechazada(banco, f"leer 201 {base + sufijo}")


def test_ruta_relativa_o_con_dotdot_se_rechaza(banco):
    rechazada(banco, "leer 201 opt/app/.env")
    rechazada(banco, "leer 201 " + banco.p("opt/app/../app/.env"))


@pytest.mark.parametrize("linea", [
    'leer 201 "/opt/app/.env"',
    "leer 201 /opt/app/.env;id",
    "leer 201 /opt/app/$(id)",
    "leer 201 /opt/app/`id`",
    "leer 201 /opt/app/.env|id",
    "leer 201 /opt/app/.env&id",
    "leer 201 '/opt/app/.env'",
    "leer 201 /opt/app/.env\nleer 201 /etc/shadow",
    "leer 201 /opt/app/.env\rid",
    "leer 201 /opt/app/\\.env",
    "leer 201 /opt/app/.env#x",
    "leer 201 /opt/app/.env\t",
])
def test_inyeccion_en_la_orden_se_rechaza(banco, linea):
    rechazada(banco, linea)


def test_inyeccion_por_cada_argumento(banco):
    """Cada posición de cada operación recibe una carga de inyección: nada se ejecuta."""
    cargas = ["x;touch PWN", "$(touch PWN)", "`touch PWN`", "a|b", "a&b", "a>b", "../../etc"]
    plantillas = [
        "leer {c} {r}", "escribir {c} {r} 0600 nuevo", "leer_dentro {c} {d} {r}",
        "recrear {c} {r}", "reiniciar {c} {u}", "estado {c} {u}", "en_fallo {c}",
        "postgres_fila {c} {b} {rel} {col} {cond}", "postfix_recargar {c}",
    ]
    base = {"c": "201", "r": banco.p("opt/app/.env"), "d": "nextcloud_app", "u": "app-backend",
            "b": "dashboard_v2", "rel": "public.paneles", "col": "valor", "cond": "id=7"}
    for plantilla in plantillas:
        for clave in (k for k in base if "{" + k + "}" in plantilla):
            for carga in cargas:
                args = {**base, clave: carga}
                linea = plantilla.format(**args)
                rc, _, _ = banco.orden(linea, entrada=b"x")
                assert rc == of.RECHAZO, (linea, rc)
    assert banco.ejecutado() == []
    assert not (banco.raiz / "PWN").exists()


def test_unidad_con_guion_o_ajena_se_rechaza(banco):
    rechazada(banco, "reiniciar 201 --help")
    rechazada(banco, "reiniciar 201 otra-unidad")


def test_contenedor_ajeno_se_rechaza(banco):
    rechazada(banco, f"leer_dentro 201 otro_contenedor {banco.p('var/www/config.php')}")


def test_postgres_base_relacion_o_condicion_ajenas_se_rechazan(banco):
    rechazada(banco, "postgres_fila 201 otra_base public.paneles valor id=7", entrada=b"x")
    rechazada(banco, "postgres_fila 201 dashboard_v2 public.otra valor id=7", entrada=b"x")
    rechazada(banco, "postgres_fila 201 dashboard_v2 public.paneles valor nombre=7", entrada=b"x")
    rechazada(banco, "postgres_fila 201 dashboard_v2 public.paneles valor id=7;drop", entrada=b"x")
    rechazada(banco, "postgres_fila 201 dashboard_v2 public.paneles otra id=7", entrada=b"x")


def test_huella_con_formato_malo_se_rechaza(banco):
    rechazada(banco, f"escribir 201 {banco.p('opt/app/.env')} 0600 abc", entrada=b"x")


def test_sin_orden_original_se_rechaza(banco):
    rc, _, _ = banco.orden("")
    assert rc == of.RECHAZO


def test_interpretar_rechaza_nul_y_comillas_aunque_shlex_las_entienda():
    for raw in ['leer 201 /x\x00', 'leer 201 "/opt/app/.env"', "leer 201 /opt/app/.env\n"]:
        with pytest.raises(of.Parada) as e:
            of.interpretar(raw)
        assert e.value.codigo == of.RECHAZO


# ── configuración: fallo cerrado ────────────────────────────────────────────

def _config_mala(banco, contenido, modo=0o644):
    ruta = banco.raiz / "mala.json"
    ruta.write_text(contenido)
    ruta.chmod(modo)
    return ruta


@pytest.mark.parametrize("contenido", [
    "no es json",
    json.dumps({"version": 2, "cts": {}}),
    json.dumps({"version": 1, "cts": {}, "extra": 1}),
    json.dumps({"version": 1, "cts": {"201": {"ficheros": {"/opt/../etc/x": "0600"}}}}),
    json.dumps({"version": 1, "cts": {"201": {"ficheros": {"/opt/app/$x": "0600"}}}}),
    json.dumps({"version": 1, "cts": {"201": {"ficheros": {"/opt/app/x": "777"}}}}),
    json.dumps({"version": 1, "cts": {"abc": {}}}),
    json.dumps({"version": 1, "cts": {"201": {"unidades": ["--help"]}}}),
    json.dumps({"version": 1, "ruta_binarios": "relativo:/usr/bin"}),
])
def test_configuracion_mala_se_niega(banco, contenido):
    rc, _, err = banco.orden("en_fallo 201", config_ruta=_config_mala(banco, contenido))
    assert rc == of.CONFIG_MALA, err
    assert banco.ejecutado() == []


def test_configuracion_escribible_por_otros_se_niega(banco):
    rc, _, _ = banco.orden("en_fallo 201", config_ruta=_config_mala(banco, json.dumps({"version": 1}), 0o666))
    assert rc == of.CONFIG_MALA
    assert banco.ejecutado() == []


def test_configuracion_de_otro_dueno_se_niega(banco, monkeypatch):
    ruta = _config_mala(banco, json.dumps({"version": 1}), 0o644)
    with pytest.raises(of.ConfiguracionNoValida, match="root"):
        monkeypatch.setattr(of.os, "geteuid", lambda: 4242)
        of.cargar_configuracion(str(ruta))


def test_configuracion_en_un_directorio_escribible_se_niega(banco, tmp_path):
    d = tmp_path / "abierto"
    d.mkdir()
    f = d / "orden.json"
    f.write_text(json.dumps({"version": 1}))
    f.chmod(0o600)
    d.chmod(0o777)
    try:
        with pytest.raises(of.ConfiguracionNoValida, match="directorio"):
            of.cargar_configuracion(str(f))
    finally:
        d.chmod(0o700)


def test_configuracion_que_no_existe_se_niega(banco):
    rc, _, _ = banco.orden("en_fallo 201", config_ruta=banco.raiz / "no-esta.json")
    assert rc == of.CONFIG_MALA


def test_el_envoltorio_se_puede_copiar_y_ejecutar_suelto(banco, tmp_path):
    """Corre como fichero suelto, sin el paquete: solo biblioteca estándar."""
    copia = tmp_path / "suelto" / "orden_forzada.py"
    copia.parent.mkdir()
    copia.write_text(ENVOLTORIO.read_text())
    rc, out, err = banco.orden("en_fallo 201", config_ruta=banco.cfg_path)
    assert rc == 0, err
    env = {"SSH_ORIGINAL_COMMAND": "en_fallo 201"}
    import subprocess
    r = subprocess.run([sys.executable, "-I", str(copia), str(banco.cfg_path)], env=env, capture_output=True)
    assert r.returncode == 0, r.stderr
