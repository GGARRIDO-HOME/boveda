"""031-nodo: rotación desde la consola del nodo (N-C4 no; esto es la rotación (a) y (b) y el fallo de pmxcfs (N7)).

- (a) `--reemplazar-firmante` / `--anadir-firmante`: cambian el firmante fijado de forma explícita. No tocan los límites,
  la configuración ni su serie, ni authorized_keys. Dejan rastro en syslog con huellas, nunca con el contenido.
- (b) `--retirar-clave-ssh HUELLA`: quita de authorized_keys de root SOLO las líneas de esa clave.
- N7: escribir en /etc/pve/priv/authorized_keys (pmxcfs) puede fallar con OSError (sin quórum, p. ej.). El programa
  lo dice con un mensaje claro, sin traza, y deshace lo que había escrito en esa misma ejecución: no deja los límites
  ni el firmante a medias. Los dobles lanzan OSError; no hay pmxcfs real.

Las claves son desechables, generadas con ssh-keygen en el directorio de la prueba. Nada sale de ahí.
"""
import errno
import shutil
import subprocess

import pytest

from boveda.conectores import instalar_nodo as IN

NODO = "nodo1"
IP = "10.20.30.10"
SSH_KEYGEN = shutil.which("ssh-keygen")
pytestmark = pytest.mark.skipif(not SSH_KEYGEN, reason="sin ssh-keygen")


class Rastro:
    """Sustituye al módulo syslog de instalar_nodo: guarda lo que se registraría."""
    LOG_AUTH = 0
    LOG_NOTICE = 0

    def __init__(self):
        self.mensajes = []

    def openlog(self, *a, **k):
        pass

    def syslog(self, prioridad, mensaje):
        self.mensajes.append(mensaje)

    def registrar(self, mensaje):
        self.mensajes.append(mensaje)


@pytest.fixture
def rastro(monkeypatch):
    r = Rastro()
    monkeypatch.setattr(IN, "syslog", r)
    return r


@pytest.fixture
def claves(tmp_path):
    def nueva(nombre):
        f = tmp_path / "claves" / nombre
        f.parent.mkdir(exist_ok=True)
        subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(f)], check=True)
        return str(f) + ".pub"
    return {n: nueva(n) for n in ["nodos", "firma-a", "firma-b", "operador", "otra", "tercera"]}


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "raiz"
    (r / "root/.ssh").mkdir(parents=True)
    return r


def _blob(pub):
    return open(pub, encoding="ascii").read().split()[1]


def _huella_ssh_keygen(pub):
    """La huella de `ssh-keygen -lf`, para comparar con la que calcula el programa."""
    salida = subprocess.run([SSH_KEYGEN, "-lf", pub], capture_output=True, text=True, check=True).stdout
    return salida.split()[1]


def _instalar(raiz, claves, **kw):
    kw.setdefault("firmante_pub", claves["firma-a"])
    return IN.instalar(str(raiz), claves["nodos"], IP, ["118"], ["/opt"], nodo=NODO, **kw)


def _ak(raiz):
    return raiz / "root/.ssh/authorized_keys"


# ── (a) firmante ───────────────────────────────────────────────────────────────────────────────────────────────

def test_la_huella_del_programa_es_la_de_ssh_keygen(claves):
    assert IN._huella(_blob(claves["firma-a"])) == _huella_ssh_keygen(claves["firma-a"])


def test_reemplazar_firmante_deja_solo_la_nueva_y_no_toca_limites_ni_serie(raiz, claves, rastro):
    _instalar(raiz, claves)
    IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar)   # el solape
    limites = (raiz / "etc/boveda/orden-forzada-limites.json").read_bytes()
    cfg = (raiz / "etc/boveda/orden-forzada.json").read_bytes()
    assert IN.cambiar_firmante(str(raiz), claves["firma-b"], "reemplazar", registrar=rastro.registrar) == ["firmante"]
    firmante = (raiz / "etc/boveda/orden-forzada-firmante").read_text()
    assert firmante == f"boveda-nodos ssh-ed25519 {_blob(claves['firma-b'])}\n"
    assert (raiz / "etc/boveda/orden-forzada-limites.json").read_bytes() == limites
    assert (raiz / "etc/boveda/orden-forzada.json").read_bytes() == cfg


def test_reemplazar_firmante_deja_rastro_con_huellas_y_sin_la_clave(raiz, claves, rastro):
    _instalar(raiz, claves)
    IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar)
    rastro.mensajes.clear()
    IN.cambiar_firmante(str(raiz), claves["firma-b"], "reemplazar", registrar=rastro.registrar)
    assert len(rastro.mensajes) == 1
    msg = rastro.mensajes[0]
    assert _huella_ssh_keygen(claves["firma-b"]) in msg
    assert f"quitado {_huella_ssh_keygen(claves['firma-a'])}" in msg
    assert _blob(claves["firma-b"]) not in msg and _blob(claves["firma-a"]) not in msg


def test_anadir_firmante_suma_y_es_idempotente(raiz, claves, rastro):
    _instalar(raiz, claves)
    assert IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar) == ["firmante"]
    lineas = (raiz / "etc/boveda/orden-forzada-firmante").read_text().splitlines()
    assert lineas == [f"boveda-nodos ssh-ed25519 {_blob(claves['firma-a'])}",
                      f"boveda-nodos ssh-ed25519 {_blob(claves['firma-b'])}"]
    rastro.mensajes.clear()
    assert IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar) == []
    assert rastro.mensajes == []                                   # ya estaba: ni escribe ni deja rastro


def test_reemplazar_con_la_misma_clave_no_escribe(raiz, claves, rastro):
    _instalar(raiz, claves)
    assert IN.cambiar_firmante(str(raiz), claves["firma-a"], "reemplazar", registrar=rastro.registrar) == []
    assert rastro.mensajes == []


def test_firmante_con_una_linea_ajena_no_se_toca(raiz, claves, rastro):
    _instalar(raiz, claves)
    f = raiz / "etc/boveda/orden-forzada-firmante"
    f.write_text(f.read_text() + f"otro-principal ssh-ed25519 {_blob(claves['operador'])}\n")
    antes = f.read_bytes()
    with pytest.raises(IN.ErrorInstalacion, match="no reconozco"):
        IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar)
    assert f.read_bytes() == antes


def test_firmante_ajeno_y_clave_mal_formada_se_niegan(raiz, claves):
    with pytest.raises(IN.ErrorInstalacion, match="no puedo leer"):
        IN.cambiar_firmante(str(raiz), str(raiz / "no-existe.pub"), "reemplazar")
    malo = raiz / "malo.pub"
    malo.write_text("ssh-ed25519 !!!no-base64!!! x\n")
    with pytest.raises(IN.ErrorInstalacion):
        IN.cambiar_firmante(str(raiz), str(malo), "reemplazar")


def test_main_reemplazar_firmante(raiz, claves, rastro, capsys):
    _instalar(raiz, claves)
    IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar)
    rastro.mensajes.clear()
    assert IN.main(["--raiz", str(raiz), "--reemplazar-firmante", claves["firma-b"]]) == 0
    assert "firmante cambiado" in capsys.readouterr().out
    assert len(rastro.mensajes) == 1


def test_rotacion_no_se_combina_con_instalacion(raiz, claves, capsys):
    rc = IN.main(["--raiz", str(raiz), "--anadir-firmante", claves["firma-b"], "--nodo", NODO])
    assert rc == 2
    assert "no se combinan" in capsys.readouterr().err
    assert not (raiz / "etc/boveda").exists()


def test_rotaciones_de_una_en_una(raiz, claves, capsys):
    rc = IN.main(["--raiz", str(raiz), "--anadir-firmante", claves["firma-b"], "--retirar-clave-ssh",
                  _huella_ssh_keygen(claves["firma-a"])])
    assert rc == 2
    assert "de uno en uno" in capsys.readouterr().err


def test_anadir_firmante_no_cambia_si_el_fichero_es_de_otro_nodo(raiz, claves, rastro):
    # Un firmante con otro principal que no es boveda-nodos: se niega, igual que al leer una línea extraña.
    f = raiz / "etc/boveda"
    f.mkdir(parents=True)
    (f / "orden-forzada-firmante").write_text(f"otro ssh-ed25519 {_blob(claves['firma-a'])}\n")
    with pytest.raises(IN.ErrorInstalacion):
        IN.cambiar_firmante(str(raiz), claves["firma-b"], "anadir", registrar=rastro.registrar)


def test_la_instalacion_deja_rastro_del_firmante_que_fija(raiz, claves, rastro):
    _instalar(raiz, claves, registrar=rastro.registrar)
    assert any("fijado en la instalación" in m and _huella_ssh_keygen(claves["firma-a"]) in m for m in rastro.mensajes)


# ── (b) retirar una clave SSH por su huella ────────────────────────────────────────────────────────────────────

def _linea(pub, opciones=""):
    partes = open(pub, encoding="ascii").read().split()
    return f"{opciones}{partes[0]} {partes[1]} {partes[2]}\n"


def _linea_boveda(pub):
    """La línea que instala la bóveda (la orden forzada), con la clave de `pub`."""
    partes = open(pub, encoding="ascii").read().split()
    return f'command="{IN.CMD_REAL}",restrict,from="{IP}" {partes[0]} {partes[1]} boveda\n'


def test_retirar_quita_solo_la_linea_de_esa_clave(raiz, claves, rastro):
    _instalar(raiz, claves)
    ak = _ak(raiz)
    propia = ak.read_text()
    ak.write_text(propia + _linea_boveda(claves["operador"])                 # la orden forzada, con esa clave
                  + "# " + _linea(claves["operador"]).strip() + "\n"          # comentario con la misma clave
                  + _linea(claves["otra"]))                                  # clave ajena, sin la orden: no se toca
    assert IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["operador"]), registrar=rastro.registrar) == 1
    assert ak.read_text() == propia + "# " + _linea(claves["operador"]).strip() + "\n" + _linea(claves["otra"])


def test_una_clave_igual_sin_la_orden_forzada_no_se_quita(raiz, claves, rastro):
    _instalar(raiz, claves)
    ak = _ak(raiz)
    ak.write_text(ak.read_text() + _linea(claves["operador"]))              # misma clave, sin command=
    with pytest.raises(IN.ErrorInstalacion, match="no se toca nada"):
        IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["operador"]), registrar=rastro.registrar)
    assert ak.read_text().endswith(_linea(claves["operador"]))


def test_una_clave_citada_en_el_comentario_de_la_orden_no_se_quita(raiz, claves, rastro):
    # La línea de la orden tiene como PRIMERA clave la del operador y cita la de «nodos» en el comentario: al retirar
    # «nodos» se quita la línea que la bóveda instaló para «nodos» y no esta, que sí tiene otra primera clave.
    _instalar(raiz, claves)
    ak = _ak(raiz)
    linea = (f'command="{IN.CMD_REAL}",restrict,from="{IP}" ssh-ed25519 {_blob(claves["operador"])} boveda '
             f'{_linea(claves["nodos"]).strip()}\n')
    ak.write_text(ak.read_text() + linea)
    assert IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["nodos"]), registrar=rastro.registrar) == 1
    assert ak.read_text() == linea


def test_una_clave_con_otra_orden_forzada_no_se_quita(raiz, claves, rastro):
    _instalar(raiz, claves)
    ak = _ak(raiz)
    ajena = f'command="/usr/bin/otra-cosa",restrict ssh-ed25519 {_blob(claves["operador"])} boveda\n'
    ak.write_text(ak.read_text() + ajena)
    with pytest.raises(IN.ErrorInstalacion, match="no se toca nada"):
        IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["operador"]), registrar=rastro.registrar)
    assert ak.read_text().endswith(ajena)


def test_reemplazar_sin_solape_se_niega(raiz, claves, rastro):
    # B2: la clave nueva tiene que estar ya en el firmante (--anadir-firmante antes). Si no, no se reemplaza nada.
    _instalar(raiz, claves)
    antes = (raiz / "etc/boveda/orden-forzada-firmante").read_bytes()
    with pytest.raises(IN.ErrorInstalacion, match="no está en el firmante fijado"):
        IN.cambiar_firmante(str(raiz), claves["firma-b"], "reemplazar", registrar=rastro.registrar)
    assert (raiz / "etc/boveda/orden-forzada-firmante").read_bytes() == antes
    assert rastro.mensajes == []


def test_main_reemplazar_sin_solape_sale_con_2(raiz, claves, rastro, capsys):
    _instalar(raiz, claves)
    assert IN.main(["--raiz", str(raiz), "--reemplazar-firmante", claves["firma-b"]]) == 2
    assert "--anadir-firmante" in capsys.readouterr().err


def test_retirar_no_deja_authorized_keys_sin_claves(raiz, claves, rastro):
    _instalar(raiz, claves)                     # el único contenido es la orden de la bóveda para «nodos»
    antes = _ak(raiz).read_bytes()
    with pytest.raises(IN.ErrorInstalacion, match="sin ninguna clave"):
        IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["nodos"]), registrar=rastro.registrar)
    assert _ak(raiz).read_bytes() == antes


def test_retirar_la_clave_de_la_boveda_solo_por_su_huella(raiz, claves, rastro):
    # La línea de la bóveda es una clave más: se retira si y solo si se pide por su huella, y la línea del operador
    # que hubiera antes queda como estaba.
    _instalar(raiz, claves)
    _ak(raiz).write_text(_ak(raiz).read_text() + _linea(claves["operador"]))
    assert IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["nodos"]), registrar=rastro.registrar) == 1
    assert _ak(raiz).read_text() == _linea(claves["operador"])
    assert "retirada" in rastro.mensajes[-1]


def test_retirar_huella_que_no_existe_no_escribe(raiz, claves, rastro):
    _instalar(raiz, claves)
    antes = _ak(raiz).read_bytes()
    with pytest.raises(IN.ErrorInstalacion, match="no se toca nada"):
        IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["tercera"]), registrar=rastro.registrar)
    assert _ak(raiz).read_bytes() == antes
    assert rastro.mensajes == []


@pytest.mark.parametrize("huella", ["SHA256:corta", "MD5:" + "a" * 47, "", "SHA256:" + "a" * 43 + " y"])
def test_retirar_huella_con_forma_ajena_se_niega(raiz, claves, huella):
    _instalar(raiz, claves)
    with pytest.raises(IN.ErrorInstalacion, match="huella SHA256"):
        IN.retirar_clave_ssh(str(raiz), huella)


def test_retirar_con_enlace_al_destino_de_pmxcfs(raiz, claves, rastro):
    destino = raiz / "etc/pve/priv"
    destino.mkdir(parents=True)
    (destino / "authorized_keys").write_text(_linea_boveda(claves["operador"]) + _linea_boveda(claves["otra"]))
    _ak(raiz).symlink_to("/etc/pve/priv/authorized_keys")
    assert IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["otra"]), registrar=rastro.registrar) == 1
    assert (destino / "authorized_keys").read_text() == _linea_boveda(claves["operador"])
    assert _ak(raiz).is_symlink()


def test_retirar_con_enlace_a_otro_sitio_se_niega(raiz, claves):
    (raiz / "root/.ssh/otro").write_text(_linea(claves["operador"]))
    _ak(raiz).symlink_to("/root/.ssh/otro")
    with pytest.raises(IN.ErrorInstalacion, match="no es un destino conocido"):
        IN.retirar_clave_ssh(str(raiz), _huella_ssh_keygen(claves["operador"]))


def test_main_retirar_clave(raiz, claves, rastro, capsys):
    _instalar(raiz, claves)
    _ak(raiz).write_text(_ak(raiz).read_text() + _linea(claves["operador"]))   # queda una clave: se puede retirar
    rc = IN.main(["--raiz", str(raiz), "--retirar-clave-ssh", _huella_ssh_keygen(claves["nodos"])])
    assert rc == 0
    assert "retiradas 1 línea(s)" in capsys.readouterr().out


# ── N7: pmxcfs y el fallo al escribir ──────────────────────────────────────────────────────────────────────────

def _fallar_al_escribir(monkeypatch, sufijo):
    # instalar_nodo importa su propia copia de orden_forzada (`import orden_forzada` tras poner su carpeta en el
    # path), así que el doble va sobre IN.of, no sobre boveda.conectores.orden_forzada.
    original = IN.of._escribir_atomico

    def falla(ruta, datos, modo):
        if str(ruta).endswith(sufijo):
            raise OSError(errno.EROFS, "Read-only file system")
        return original(ruta, datos, modo)
    monkeypatch.setattr(IN.of, "_escribir_atomico", falla)


def test_pmxcfs_que_no_escribe_da_error_claro_y_deshace_lo_escrito(raiz, claves, monkeypatch, capsys):
    # Instalación previa correcta. Después, la segunda cambia límites (raíz nueva) y authorized_keys va a /etc/pve
    # (enlace literal, como en Proxmox). pmxcfs falla: los límites tienen que quedar como estaban.
    _instalar(raiz, claves)
    pve = raiz / "etc/pve/priv"
    pve.mkdir(parents=True)
    _ak(raiz).unlink()
    _ak(raiz).symlink_to("/etc/pve/priv/authorized_keys")
    limites = (raiz / "etc/boveda/orden-forzada-limites.json").read_bytes()
    _fallar_al_escribir(monkeypatch, "authorized_keys")
    with pytest.raises(IN.ErrorInstalacion) as e:
        IN.instalar(str(raiz), claves["otra"], IP, ["118"], ["/opt", "/srv"], nodo=NODO, firmante_pub=None)
    msg = str(e.value)
    assert "no se pudo escribir" in msg and "pmxcfs" in msg and "quórum" in msg
    assert "Traceback" not in msg
    assert (raiz / "etc/boveda/orden-forzada-limites.json").read_bytes() == limites


def test_pmxcfs_por_consola_sale_con_2_y_sin_traza(raiz, claves, monkeypatch, capsys):
    _instalar(raiz, claves)
    (raiz / "etc/pve/priv").mkdir(parents=True)
    _ak(raiz).unlink()
    _ak(raiz).symlink_to("/etc/pve/priv/authorized_keys")
    _fallar_al_escribir(monkeypatch, "authorized_keys")
    rc = IN.main(["--raiz", str(raiz), "--nodo", NODO, "--clave-pub", claves["otra"], "--ip-boveda", IP,
                  "--ct", "118", "--raices", "/opt"])
    err = capsys.readouterr().err
    assert rc == 2
    assert err.startswith("instalar_nodo: no se pudo escribir")
    assert "Traceback" not in err


def test_fallo_en_el_firmante_no_deja_limites_ni_orden_a_medias(raiz, claves, monkeypatch):
    # Primera instalación: se escribe la orden, el firmante, los límites y la configuración. Si el firmante falla,
    # nada de lo escrito en esa ejecución queda: no hay límites sin firmante.
    _fallar_al_escribir(monkeypatch, "orden-forzada-firmante")
    with pytest.raises(IN.ErrorInstalacion, match="no se pudo escribir"):
        _instalar(raiz, claves)
    assert not (raiz / "etc/boveda/orden-forzada-limites.json").exists()
    assert not (raiz / "etc/boveda/orden-forzada.json").exists()
    assert not (raiz / "usr/local/lib/boveda/orden_forzada.py").exists()
    assert not _ak(raiz).exists()


def test_sin_fallo_la_instalacion_escribe_todo(raiz, claves):
    cambios = _instalar(raiz, claves)
    # 0.7.4: también el instalador, junto al receptor (lo usa «Darle acceso directo»).
    assert cambios == ["orden_forzada.py", "instalar_nodo.py", "firmante", "límites", "configuración inicial (serie 0)",
                       "authorized_keys"]
    assert IN.LINEA_AK.search(_ak(raiz).read_text())
