"""Escritores por formato y conectores «tal cual» (paso 2b).

Cada formato se prueba EJECUTANDO su guion con `sh` sobre ficheros temporales
(conector `Local`), con binarios falsos de `docker`, `postmap`, `systemctl` y `su`
en el PATH cuando el formato los necesita. Lo que se mira es el fichero que
queda, byte a byte, y la huella que el guion devuelve al releer.

Las pruebas de contrato (marca `contrato`, necesitan BOVEDA_MOTOR_REAL con un
checkout de las herramientas de antes) comparan el guion y el argv de ssh con los del escritor
viejo, byte a byte.
"""
import hashlib
import importlib.util
import os
import pathlib
import re
import stat
import subprocess
import sys
import unittest.mock

import pytest

from boveda.conectores import base, local, operaciones as op_, proxmox
from boveda.motor import datos, escritores as E

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import referencia_escritores as REF                     # noqa: E402  (el guion viejo, solo para el contrato)

VALOR_RARO = 'v4l0r "con comillas" \'simples\' a=b $HOME `x` \\barra \\n ñ'


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def _falso(dir_: pathlib.Path, nombre: str, cuerpo: str) -> None:
    f = dir_ / nombre
    f.write_text("#!/bin/sh\n" + cuerpo)
    f.chmod(0o755)


@pytest.fixture
def binarios(tmp_path, monkeypatch):
    """docker, postmap, systemctl y su falsos que dejan rastro de su argv."""
    b = tmp_path / "bin"
    b.mkdir()
    rastro = tmp_path / "rastro"
    # docker exec -i NOMBRE sh -c ORDEN  →  sh -c ORDEN, aquí mismo
    _falso(b, "docker", f'printf "docker %s\\n" "$*" >> {rastro}\n'
                        'if [ "$1" = exec ]; then shift; [ "$1" = -i ] && shift; shift; exec "$@"; fi\n')
    _falso(b, "postmap", f'printf "postmap %s\\n" "$*" >> {rastro}\n')
    _falso(b, "systemctl", f'printf "systemctl %s\\n" "$*" >> {rastro}\n')
    # su - postgres -c "psql ... UPDATE ... pg_read_file('/dev/shm/.dst') ..." / "... SELECT ..."
    guardado = tmp_path / "fila"
    # El guion nombra un temporal con nombre al azar: el falso lo saca del propio SQL.
    cuerpo_su = ('printf "su %s\\n" "$*" >> RASTRO\n'
                 'case "$*" in *UPDATE*) s="$*"; p=${s#*pg_read_file(}; p=${p%%)*}; '
                 'p=$(printf "%s" "$p" | tr -d "\'"); cat "$p" > GUARDADO ;;\n'
                 '*SELECT*) cat GUARDADO ;; esac\n')
    _falso(b, "su", cuerpo_su.replace("RASTRO", str(rastro)).replace("GUARDADO", str(guardado)))
    # El escritor nuevo llama a runuser (la orden forzada). Su UPDATE devuelve la huella del valor (RETURNING).
    cuerpo_runuser = ('printf "runuser %s\\n" "$*" >> RASTRO\n'
                      'case "$*" in *UPDATE*) s="$*"; p=${s#*pg_read_file(}; p=${p%%)*}; '
                      'p=$(printf "%s" "$p" | tr -d "\'"); cat "$p" > GUARDADO; '
                      'sha256sum "$p" | cut -c1-64 ;;\n'
                      '*SELECT*) cat GUARDADO ;; esac\n')
    _falso(b, "runuser", cuerpo_runuser.replace("RASTRO", str(rastro)).replace("GUARDADO", str(guardado)))
    _falso(b, "chown", "exit 0\n")
    # Como root (en el CT) shred puede con un fichero 0400; aquí no, y lo dejaría.
    _falso(b, "shred", 'for f; do [ -f "$f" ] && chmod u+w "$f"; done\nexec /usr/bin/shred "$@"\n')
    monkeypatch.setenv("PATH", f"{b}:{os.environ['PATH']}")
    return rastro


def _escribir(formato, ruta, valor, ct="201", **kw):
    return E.escribir_resultado(ct, formato, str(ruta), valor, conector=local.Local(), **kw)


# ── cada formato, ejecutado ──────────────────────────────────────────────────

def test_fichero_escribe_el_valor_entero_con_salto_y_0600(tmp_path):
    f = tmp_path / "token"
    r = _escribir("fichero", f, VALOR_RARO)
    assert r.ok and r.huella == h(VALOR_RARO)
    assert f.read_text() == VALOR_RARO + "\n"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_pem_no_anade_salto(tmp_path):
    pem = "-----BEGIN PRIVATE KEY-----\nQUJD\nREVG\n-----END PRIVATE KEY-----"
    f = tmp_path / "clave.pem"
    assert _escribir("pem", f, pem + "\n").ok
    assert f.read_text() == pem


def test_yaml_parchea_una_clave_y_deja_el_resto_byte_a_byte(tmp_path):
    f = tmp_path / "conf.yaml"
    original = "# comentario\nusers:\n  name: admin\n  password: viejo   \notra: 1\n"
    f.write_text(original)
    assert _escribir("yaml", f, "N$u'e\"vo", clave="password").ok
    assert f.read_text() == original.replace("password: viejo   ", "password: N$u'e\"vo")


def test_yaml_con_seccion_no_pisa_la_misma_clave_de_otra_seccion(tmp_path):
    """pve.yml tiene un token_value por nodo: rotar el de nodo2 escribía encima del de nodo1."""
    f = tmp_path / "pve.yml"
    f.write_text("nodo1:\n  token_value: A\nnodo2:\n  token_value: B\n")
    assert _escribir("yaml", f, "NUEVO", clave="token_value", seccion="nodo2").ok
    assert f.read_text() == "nodo1:\n  token_value: A\nnodo2:\n  token_value: NUEVO\n"


def test_yaml_sin_la_clave_falla_sin_tocar(tmp_path):
    f = tmp_path / "conf.yaml"
    f.write_text("a: 1\n")
    r = _escribir("yaml", f, "x", clave="password")
    assert not r.ok and "no hay clave" in r.motivo and f.read_text() == "a: 1\n"


def test_yaml_lista_parchea_el_elemento_y_conserva_comillas(tmp_path):
    f = tmp_path / "dyn.yml"
    f.write_text('http:\n  basicAuth:\n    users:\n      - "admin:$apr1$viejo"\n      - "otro:$apr1$x"\n')
    nuevo = "admin:$apr1$NUEVO/h4sh"
    assert _escribir("yaml_lista", f, nuevo, clave="admin").ok
    assert f.read_text() == ('http:\n  basicAuth:\n    users:\n      - "admin:$apr1$NUEVO/h4sh"\n'
                             '      - "otro:$apr1$x"\n')


def test_env_ml_escapa_los_saltos_y_repone_el_final(tmp_path):
    f = tmp_path / ".env"
    f.write_text("A=1\nJWT_KEY=viejo\nB=2\n")
    pem = '-----BEGIN KEY-----\nQU"JD\\x\n-----END KEY-----'
    r = _escribir("env_ml", f, pem, clave="JWT_KEY")
    assert r.ok and r.huella == h(pem + "\n")
    assert f.read_text() == 'A=1\nJWT_KEY="-----BEGIN KEY-----\\nQU\\"JD\\\\x\\n-----END KEY-----\\n"\nB=2\n'


def test_env_linea_cambia_una_linea_y_cambia_el_inodo_declarado(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# cabecera\nA=1\nTOKEN=viejo\nB=  con espacios  \n")
    inodo = f.stat().st_ino
    assert _escribir("env_linea", f, "TOKEN=" + VALOR_RARO, clave="TOKEN").ok
    assert f.read_text() == f"# cabecera\nA=1\nTOKEN={VALOR_RARO}\nB=  con espacios  \n"
    assert f.stat().st_ino != inodo, "la escritura es por renombrado: cambia el inodo (declarado)"


def test_env_linea_se_niega_si_la_variable_no_esta_una_sola_vez(tmp_path):
    f = tmp_path / ".env"
    for texto in ("A=1\n", "T=1\nT=2\n"):
        f.write_text(texto)
        assert not _escribir("env_linea", f, "T=x", clave="T").ok
        assert f.read_text() == texto


def test_php_entiende_las_dos_sintaxis_y_no_confunde_prefijos(tmp_path):
    f = tmp_path / "config.php"
    f.write_text("<?php\n$CONFIG = array (\n  'dbpassword' => 'otra',\n  'dbpass' => 'vieja',\n);\n")
    assert _escribir("php", f, "Nu3va$x", clave="dbpass").ok
    assert "'dbpass' => 'Nu3va$x'" in f.read_text() and "'dbpassword' => 'otra'" in f.read_text()
    g = tmp_path / "moodle.php"
    g.write_text("<?php\n$CFG->dbpass = 'vieja';\n$CFG->dbuser = 'u';\n")
    assert _escribir("php", g, "Nu3va", clave="dbpass").ok
    assert g.read_text() == "<?php\n$CFG->dbpass = 'Nu3va';\n$CFG->dbuser = 'u';\n"


def test_php_dentro_de_un_contenedor(tmp_path, binarios):
    f = tmp_path / "config.php"
    f.write_text("<?php\n  'mail_smtppassword' => 'vieja',\n")
    assert _escribir("php", f, "Nu3va", clave="mail_smtppassword", dentro="nextcloud").ok
    assert "'mail_smtppassword' => 'Nu3va'" in f.read_text()
    assert "Nu3va" not in binarios.read_text(), "el valor apareció en el argv de docker"


def test_postfix_sasl_cambia_lo_que_va_tras_el_ultimo_dos_puntos_y_compila(tmp_path, binarios):
    f = tmp_path / "sasl_passwd"
    f.write_text("[smtp.example.com]:587 usuario@example.com:vieja\n")
    assert _escribir("postfix_sasl", f, "Nu3va$'x", ct="nodo1").ok
    assert f.read_text() == "[smtp.example.com]:587 usuario@example.com:Nu3va$'x\n"
    rastro = binarios.read_text()
    assert f"postmap {f}" in rastro and "systemctl reload postfix" in rastro
    assert "Nu3va" not in rastro


def test_postfix_sasl_con_dos_puntos_en_el_valor_se_rechaza_antes_de_escribir(tmp_path, binarios):
    """Un «:» en el valor no se puede verificar (la relectura toma lo que va tras el
    ÚLTIMO «:»), así que se rechaza antes de tocar nada: sin copia, sin escritura y sin
    postmap. Antes se escribía y luego salía «distinto»."""
    f = tmp_path / "sasl_passwd"
    original = "[smtp.example.com]:587 usuario@example.com:vieja\n"
    f.write_text(original)
    r = _escribir("postfix_sasl", f, "Nu3:va", ct="nodo1")
    assert not r.ok and "':'" in r.motivo
    assert f.read_text() == original
    rastro = binarios.read_text() if binarios.exists() else ""     # sin llamadas, no hay rastro
    assert "postmap" not in rastro and "systemctl" not in rastro


def test_postfix_sasl_la_contrasena_vieja_con_dos_puntos_no_deja_restos(tmp_path, binarios):
    """La contraseña antigua lleva «:»: el escritor tenía que reemplazarla ENTERA. Con
    `rsplit` quedaba «usuario:pa:Nu3va»: la huella salía bien y postfix autentica con
    «pa:Nu3va». Ahora parte por el primer «:» del campo usuario."""
    f = tmp_path / "sasl_passwd"
    f.write_text("[smtp.example.com]:587 usuario@example.com:vi:eja\n")
    assert _escribir("postfix_sasl", f, "Nu3va", ct="nodo1").ok
    assert f.read_text() == "[smtp.example.com]:587 usuario@example.com:Nu3va\n"


def test_postgres_fila_el_valor_no_va_en_la_orden_sql(tmp_path, binarios):
    if not os.access("/dev/shm", os.W_OK):
        pytest.skip("sin /dev/shm escribible")
    antes = _temporales_shm()
    r = E.escribir_resultado("129", "postgres_fila", "panel", VALOR_RARO, clave="disp.bots.token:id=1",
                             conector=local.Local())
    assert r.ok, r.motivo
    rastro = binarios.read_text()
    assert re.search(r"UPDATE disp\.bots SET token = pg_read_file\('/dev/shm/\.boveda-[0-9a-f]{16}'\) WHERE id = 1", rastro)
    assert VALOR_RARO not in rastro and "v4l0r" not in rastro
    assert _temporales_shm() - antes == set(), "el valor se quedó en /dev/shm"


def _temporales_shm():
    return set(pathlib.Path("/dev/shm").glob(".boveda-*"))


def test_postgres_fila_si_el_update_falla_borra_el_valor_y_lo_dice(tmp_path, binarios, monkeypatch):
    """Antes, con `set -e`, un UPDATE fallido mataba el guion ANTES de la limpieza: el
    valor se quedaba en /dev/shm y el mensaje de error no salía. Se compara con lo que
    había ANTES: otro proceso o una prueba anterior pueden dejar sus propios temporales."""
    if not os.access("/dev/shm", os.W_OK):
        pytest.skip("sin /dev/shm escribible")
    antes = _temporales_shm()
    fallo = tmp_path / "fallo"
    fallo.mkdir()
    _falso(fallo, "runuser", 'echo "psql: error simulado"; exit 1\n')
    monkeypatch.setenv("PATH", f"{fallo}:{os.environ['PATH']}")
    r = E.escribir_resultado("129", "postgres_fila", "panel", VALOR_RARO, clave="disp.bots.token:id=1",
                             conector=local.Local())
    assert not r.ok and "el UPDATE falló" in r.motivo
    assert _temporales_shm() - antes == set(), "el guion dejó temporales en /dev/shm"


def test_la_copia_previa_deja_como_mucho_dos(tmp_path):
    f = tmp_path / "token"
    f.write_text("0\n")
    for i in range(4):
        for vieja in tmp_path.glob("token.bak-*"):      # el sello es por segundo: se fuerza uno nuevo
            vieja.rename(vieja.with_name(f"token.bak-2000010{i}-00000{i}"))
        assert _escribir("fichero", f, f"valor-{i}-{'x' * 10}").ok
    assert len(list(tmp_path.glob("token.bak-*"))) <= 2


# ── lo que no se ejecuta ─────────────────────────────────────────────────────

@pytest.mark.parametrize("kw,campo", [
    ({"ruta": "/opt/a'b"}, "ruta"), ({"ruta": "/opt/a;id"}, "ruta"), ({"ruta": "/opt/a b"}, "ruta"),
    ({"ruta": "relativa/x"}, "ruta"), ({"ruta": "/opt/../etc/shadow"}, "ruta"), ({"ruta": "/opt/x/.."}, "ruta"),
    ({"ruta": "/opt/$(id)"}, "ruta"), ({"ruta": "/opt/x", "clave": "k'ey"}, "clave"),
    ({"ruta": "/opt/x", "clave": "a b"}, "clave"), ({"ruta": "/opt/x", "dentro": "a/b"}, "dentro"),
    ({"ruta": "/opt/x", "seccion": "a:b"}, "seccion"),
    ({"ruta": "/no/es/una/base", "formato": "postgres_fila"}, "ruta"),
])
def test_entrada_hostil_se_rechaza(kw, campo):
    assert E.entrada_valida(**kw) == campo


def test_lo_rechazado_no_llega_al_conector():
    g = base.Grabadora()
    for formato, ruta in (("fichero", "/opt/a'b"), ("toml", "/opt/x")):
        assert not E.escribir_resultado("201", formato, ruta, "valor-largo-1234", conector=g).ok
    assert g.llamadas == []


def test_un_valor_con_una_linea_como_el_antiguo_delimitador_se_escribe_intacto(tmp_path):
    """Hasta el paso 10.9 el valor iba en un heredoc, y una línea igual al delimitador lo cortaba. Ahora el valor
    viaja por stdin: no hay delimitador que proteger."""
    f = tmp_path / "token"
    valor = "a\nFIN_VALOR_000000000000\nb"
    assert _escribir("fichero", f, valor).ok
    assert f.read_text() == valor + "\n"


def test_un_valor_no_se_puede_salir_del_heredoc(tmp_path):
    """Ni comillas, ni $( ), ni un delimitador parecido ejecutan nada."""
    f = tmp_path / "token"
    testigo = tmp_path / "pwned"
    valor = f"'$(touch {testigo})'\n`touch {testigo}`\nFIN_VALOR_\n__DELIM__\nEOF_VAL"
    assert _escribir("fichero", f, valor).ok
    assert not testigo.exists()
    assert f.read_text() == valor + "\n"


# ── verificar releyendo ──────────────────────────────────────────────────────

class _Distinto(local.Local):
    """El destino confirma la escritura, pero al releer devuelve otra cosa (otra escritura, o un cambio ajeno)."""

    def leer(self, lugar, ruta, dentro=None):
        if getattr(self, "escrito", False):
            return b"otro contenido\n"
        return super().leer(lugar, ruta, dentro)

    def escribir(self, *a, **k):
        r = super().escribir(*a, **k)
        self.escrito = True
        return r


def test_escrito_pero_distinto_no_es_ok(tmp_path):
    f = tmp_path / "token"
    r = E.escribir_resultado("201", "fichero", str(f), "valor-largo-1234", conector=_Distinto())
    assert not r.ok and r.motivo == "distinto"


class _Respuesta(local.Local):
    """Un destino que responde a `escribir` con lo que se le diga, sin ejecutar nada."""

    def __init__(self, respuesta: bytes):
        self.respuesta = respuesta

    def _correr(self, lugar, opn, args, entrada, tope):
        if opn == "leer":
            raise op_.NoExiste("no existe")                  # el fichero no existe: la escritura es «nuevo»
        if opn == "escribir":
            return self.respuesta
        raise AssertionError(f"no se esperaba {opn}")

    def lugar(self, ct):
        return op_.Lugar("local", str(ct))


_SHA = hashlib.sha256(b"valor-largo-1234\n").hexdigest()
_OTRO = hashlib.sha256(b"otro\n").hexdigest()


@pytest.mark.parametrize("respuesta,motivo", [
    (b"", "mal formada"),                                                   # nada
    (b"ERROR: algo", "mal formada"),                                        # no es la forma de la respuesta
    (f"sha256 {_SHA} 600".encode(), "mal formada"),                         # sin dueño
    (f"sha256 {_OTRO} 600 root:root".encode(), "no es la del contenido"),   # otro contenido: el destino miente
    (f"sha256 {_SHA} 644 root:root".encode(), "modo 644 tras escribir"),    # el modo que queda no es el pedido
    (b"sha256 zz 600 root:root", "mal formada"),                            # huella mal formada
])
def test_una_respuesta_de_escritura_que_no_cuadra_no_es_ok(respuesta, motivo, tmp_path):
    """Cada respuesta mala falla por SU motivo, no por la relectura (que también daría error)."""
    r = E.escribir_resultado("201", "fichero", str(tmp_path / "x"), "valor-largo-1234",
                             conector=_Respuesta(respuesta))
    assert not r.ok and motivo in r.motivo, r.motivo


def test_un_guest_que_miente_con_la_huella_buena_de_otro_valor_no_pasa(tmp_path):
    r = E.escribir_resultado("201", "fichero", str(tmp_path / "x"), "valor-largo-1234",
                             conector=_Respuesta(f"sha256 {_OTRO} 600 root:root".encode()))
    assert not r.ok and "no es la del contenido" in r.motivo


# ── ningún valor en argv ─────────────────────────────────────────────────────

@pytest.fixture
def ssh_falso(tmp_path, monkeypatch):
    """Un `ssh` que apunta su argv y su stdin, y ejecuta el comando remoto en local; y un `pct` que
    ejecuta lo que va tras `--`. Así el camino ssh → pct → guion es real y solo cambia la máquina."""
    b = tmp_path / "bin-ssh"
    b.mkdir()
    argv, stdin = tmp_path / "argv", tmp_path / "stdin"
    _falso(b, "ssh", f'printf "%s\\n" "$@" >> {argv}\nfor ultimo; do :; done\n'
                     f'tee -a {stdin} | bash -c "$ultimo"\n')
    _falso(b, "pct", 'shift 2\n[ "$1" = -- ] && shift\nexec "$@"\n')
    monkeypatch.setenv("PATH", f"{b}:{os.environ['PATH']}")
    return tmp_path


def test_ningun_valor_llega_a_argv_por_ssh(ssh_falso):
    topo = datos.Topologia(nodo_por_defecto="nodo1", nodos={}, vms=frozenset(), hosts=frozenset({"copias"}))
    casos = (("fichero", VALOR_RARO, None), ("env_linea", "TOKEN=" + VALOR_RARO, "TOKEN"))
    for formato, valor, clave in casos:
        destino = ssh_falso / f"{formato}.env"
        destino.write_text("TOKEN=viejo\n")
        conector = proxmox.ProxmoxSsh(topo, ssh="ssh")
        conector.exigir_root = False           # el directorio de la prueba no es de root (lo prueba test_orden_operaciones_nuevas)
        r = E.escribir_resultado("201", formato, str(destino), valor, clave, conector=conector)
        assert r.ok, r.motivo
    argv = (ssh_falso / "argv").read_text()
    assert "v4l0r" not in argv and VALOR_RARO not in argv
    assert "v4l0r" in (ssh_falso / "stdin").read_text()


# ── conectores: argv y destinos ──────────────────────────────────────────────

TOPO = datos.Topologia(nodo_por_defecto="nodo1", nodos={"111": "nodo2", "138": "nodo2"},
                       vms=frozenset({"100", "111"}), hosts=frozenset({"copias"}))


def _argv(conector, metodo, *args):
    with unittest.mock.patch.object(base.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        getattr(conector, metodo)(*args)
    return run.call_args.args[0], run.call_args.kwargs


def test_proxmox_lleva_cada_destino_por_su_camino():
    c = proxmox.ProxmoxSsh(TOPO)
    op = list(proxmox.OPCIONES_ESCRITOR)
    assert _argv(c, "script", "118", "x")[0] == ["ssh", *op, "nodo1", "pct exec 118 -- sh -s"]
    assert _argv(c, "script", "138", "x")[0] == ["ssh", *op, "nodo2", "pct exec 138 -- sh -s"]
    assert _argv(c, "script", "111", "x")[0] == ["ssh", *op, "nodo2", "qm guest exec 111 --pass-stdin 1 -- sh -s"]
    assert _argv(c, "script", "copias", "x")[0] == ["ssh", *op, "copias", "sh -s"]
    assert _argv(c, "script", "nodo1", "x")[0] == ["ssh", *op, "nodo1", "sh -s"]
    argv, kw = _argv(c, "script", "118", "el-guion")
    assert kw["input"] == "el-guion" and "el-guion" not in argv


def test_proxmox_como_el_desplegador():
    c = proxmox.ProxmoxSsh(TOPO, opciones=proxmox.OPCIONES_DESPLEGADOR)
    argv, kw = _argv(c, "orden", "118", "sh -c 'cat > \"/opt/a/.env\"'", "contenido")
    assert argv == ["ssh", *proxmox.OPCIONES_DESPLEGADOR, "nodo1", "pct exec 118 -- sh -c 'cat > \"/opt/a/.env\"'"]
    assert kw["input"] == "contenido"
    assert _argv(c, "en_nodo", "nodo1", "rm -f '/x'")[0][-2:] == ["nodo1", "rm -f '/x'"]


@pytest.mark.parametrize("guest", ["118; id", "$(id)", "-oProxyCommand=x", "nodo1 x", "", "1" * 12, "NODO1"])
def test_proxmox_un_destino_hostil_no_llega_a_ssh(guest):
    c = proxmox.ProxmoxSsh(TOPO)
    with unittest.mock.patch.object(base.subprocess, "run") as run:
        with pytest.raises(datos.ErrorDatos):
            c.script(guest, "x")
        run.assert_not_called()


def test_un_guest_desconocido_sin_nodo_por_defecto_no_se_supone():
    c = proxmox.ProxmoxSsh(datos.Topologia())
    with pytest.raises(datos.ErrorDatos, match="topologia"):
        c.script("118", "x")


def test_el_conector_corta_una_salida_enorme_y_avisa(monkeypatch):
    monkeypatch.setattr(base, "TOPE_SALIDA", 10)
    r = local.Local().orden("x", "printf '%s' 0123456789ABCDEF")
    assert r.salida == "0123456789" and "DEMASIADO GRANDE" in r.error and not r.ok


def test_el_conector_da_124_si_se_agota_el_tiempo():
    assert local.Local().orden("x", "sleep 5", timeout=1).rc == base.TIEMPO_AGOTADO


def test_la_topologia_lee_hosts(tmp_path):
    (tmp_path / "boveda.yaml").write_text("topologia:\n  nodo_por_defecto: nodo1\n  hosts: [copias]\n")
    t = datos.Datos.desde(tmp_path).topologia
    assert t.es_host("copias") and t.es_host("nodo1") and not t.es_host("118")
    (tmp_path / "boveda.yaml").write_text("topologia:\n  hosts: ['copias; id']\n")
    with pytest.raises(datos.ErrorDatos):
        datos.Datos.desde(tmp_path)


# ── la orden ─────────────────────────────────────────────────────────────────

def test_la_orden_pide_clave_para_yaml_y_php_y_valor_por_stdin(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(""))
    assert E.main(["--ct", "201", "--formato", "yaml", "--ruta", "/x"]) == 2
    assert E.main(["--ct", "201", "--formato", "fichero", "--ruta", "/x"]) == 2
    assert "stdin" in capsys.readouterr().out


# ── contrato: byte a byte con el escritor de las herramientas de antes ─────────────────────

def _viejo():
    raiz = pathlib.Path(os.environ["BOVEDA_MOTOR_REAL"])
    if "envoltorio.ejecutar(" in (raiz / "ops/escribir-destino.py").read_text():
        # Desde el corte (paso 4), ops/escribir-destino.py es un envoltorio que SUSTITUYE el proceso
        # con el módulo del paquete: cargarlo aquí mataría pytest. El escritor viejo ya no existe.
        pytest.skip("ops/escribir-destino.py es un envoltorio: el escritor viejo se retiró en el corte")
    sys.path.insert(0, str(raiz / "ops/lib"))
    spec = importlib.util.spec_from_file_location("escribir_destino_viejo", raiz / "ops/escribir-destino.py")
    mod = importlib.util.module_from_spec(spec)
    with unittest.mock.patch.object(sys, "argv", ["x"]):
        spec.loader.exec_module(mod)
    return mod


CASOS_CONTRATO = [
    ("fichero", "/opt/a/token", VALOR_RARO, {}),
    ("pem", "/opt/a/k.pem", "-----BEGIN K-----\nAB\n-----END K-----\n", {}),
    ("yaml", "/opt/a/c.yml", "N$u'e\"vo", {"clave": "password", "seccion": "nodo2"}),
    ("yaml_lista", "/opt/a/d.yml", "admin:$apr1$x", {"clave": "admin"}),
    ("env_ml", "/opt/a/.env", "-----BEGIN K-----\nAB\n-----END K-----", {"clave": "JWT"}),
    ("env_linea", "/opt/a/.env", "TOKEN=" + VALOR_RARO, {"clave": "TOKEN"}),
    ("php", "/var/www/config.php", "Nu3va", {"clave": "dbpass", "dentro": "nextcloud"}),
    ("postfix_sasl", "/etc/postfix/sasl_passwd", "x:y", {}),
    ("postgres_fila", "dashboard_v2", "tok", {"clave": "disp.bots.token:id=1"}),
]


@pytest.mark.contrato
@pytest.mark.parametrize("formato,ruta,valor,kw", CASOS_CONTRATO)
def test_contrato_el_guion_es_el_del_escritor_viejo(formato, ruta, valor, kw, monkeypatch):
    viejo = _viejo()
    import secrets
    monkeypatch.setattr(secrets, "token_hex", lambda n: "0123456789ab")
    capturado = {}

    def remoto(ct, script, entrada=""):
        capturado["script"] = script
        return subprocess.CompletedProcess([], 0, f"HUELLA:{viejo.h(valor.rstrip(chr(10)))}\n", "")

    monkeypatch.setattr(viejo, "remoto", remoto)
    viejo.escribir("201", formato, ruta, valor, kw.get("clave"), kw.get("dentro"), kw.get("seccion"))
    nuevo = REF.guion(formato, ruta, valor, kw.get("clave"), kw.get("dentro"), kw.get("seccion"),
                    delim="FIN_VALOR_0123456789ab")
    assert nuevo == capturado["script"]


@pytest.mark.contrato
@pytest.mark.parametrize("guest", ["118", "917", "nodo1", "copias", "nodo2"])
def test_contrato_el_argv_de_ssh_es_el_del_escritor_viejo(guest, tmp_path):
    viejo = _viejo()
    raiz = pathlib.Path(os.environ["BOVEDA_MOTOR_REAL"])
    datos_reales = datos.Datos.desde(raiz) if (raiz / "boveda.yaml").exists() else None
    topo = datos_reales.topologia if datos_reales else datos.Topologia(
        nodo_por_defecto="nodo1", nodos={"111": "nodo2", "138": "nodo2"}, vms=frozenset({"100", "111", "130"}),
        hosts=frozenset({"copias"}))
    with unittest.mock.patch.object(viejo.subprocess, "run") as run:
        viejo.remoto(guest, "x")
    assert _argv(proxmox.ProxmoxSsh(topo), "script", guest, "x")[0] == run.call_args.args[0]


def test_php_rechaza_la_comilla_simple_antes_de_escribir(tmp_path):
    """Una comilla simple en el valor rompería el PHP: se rechaza antes de tocar el fichero."""
    f = tmp_path / "config.php"
    original = "<?php\n'dbpass' => 'old',\n"
    f.write_text(original)
    r = _escribir("php", f, "Nu'3va", clave="dbpass")
    assert not r.ok and "comilla" in r.motivo
    assert f.read_text() == original


def test_la_escritura_confirma_el_dueno_pedido(tmp_path):
    """El destino confirma modo y dueño tras escribir: un dueño distinto del pedido no es un éxito."""
    salida = f"sha256 {_SHA} 600 otro:otro\n".encode()
    with pytest.raises(op_.ComprobacionFallida, match="dueño"):
        op_._escrito(salida, b"valor-largo-1234\n", "600", "root")
    assert op_._escrito(f"sha256 {_SHA} 600 root:root\n".encode(), b"valor-largo-1234\n", "600", "root")
