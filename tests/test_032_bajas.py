"""0.3.2, bajas de la cuarta ronda (revisión de la 0.3.1, ronda 4, §2): B1, B3, B5 y B6.

- B1 `rotar-firma`: solo cifra para claves de la instalación, audita, deja `firmas-retiradas/` en 0700, escribe la
  pública antes de sustituir la clave y archiva la vieja antes de sustituirla; no reutiliza un sello.
- B3 `raiz_valida` en el nodo: ninguna raíz dentro de /proc, /sys, /dev, /usr ni /run/udev.
- B5: ramas sin prueba (descargas como enlace, fetch.fsckObjects, sello repetido, firma del kit, componente escribible
  por el grupo).
- B6 `kit --salida`: sin terminal no se pide la frase, y un ErrorNodos sale con un mensaje limpio.

Claves y frases de prueba, inventadas. Todo en directorios temporales (tmp_path); ningún nodo ni máquina real.
"""
import io
import json
import os
import subprocess
import sys
import tarfile

import pyrage
import pytest

from ayudante_dobles import Montaje, git
from boveda import ayudante as A
from boveda import nodos_config as N
from boveda import pasos_recuperacion as PR
from boveda.conectores import orden_forzada as of
from test_031_consola import _claves, _miembros, base, cfg, salida  # noqa: F401  (fixtures de la bóveda de juguete)
from test_nodos_config import _con_clave_activa, _inst, estado, shm, ssh_clave  # noqa: F401  (fixtures y dobles)


def _clave_publica() -> str:
    return str(pyrage.x25519.Identity.generate().to_public())


def _auditoria(estado):
    fichero = estado / "auditoria.jsonl"
    return [json.loads(l) for l in fichero.read_text(encoding="utf-8").splitlines()] if fichero.exists() else []


# ── B3: raíces del nodo en los árboles del sistema ──────────────────────────────────────────────────────


@pytest.mark.parametrize("raiz", ["/proc/sys/kernel", "/sys/kernel", "/dev/shm", "/usr/sbin", "/usr/share/perl5",
                                  "/run/udev", "/run/udev/rules.d", "/run", "/run/lock/x"])
def test_el_nodo_no_admite_raices_en_los_arboles_del_sistema(raiz):
    assert not of.raiz_valida(raiz, True)


def test_una_raiz_del_nodo_que_resuelve_a_un_arbol_del_sistema_no_vale(tmp_path):
    enlace = tmp_path / "enlace"
    enlace.symlink_to("/usr/sbin")
    assert not of.raiz_valida(str(enlace), True)


def test_el_veto_de_arboles_del_sistema_no_cambia_las_raices_de_los_ct():
    assert of.raiz_valida("/usr/share/perl5", False)


# ── B1: rotar-firma ─────────────────────────────────────────────────────────────────────────────────────


def _datos(tmp_path, *claves):
    """Un repo de datos de juguete: los dos vaults con sus destinatarios age (solo metadatos, como los lee sops)."""
    d = tmp_path / "datos"
    (d / "vault" / "sops").mkdir(parents=True)
    lineas = "".join(f"sops_age__list_{i}__map_recipient={c}\n" for i, c in enumerate(claves))
    for rel in ("vault/sops/services.sops.env", "vault/sops/infrastructure.sops.yaml"):
        (d / rel).write_text(lineas, encoding="utf-8")
    return d


def _rotar_en_tmp(monkeypatch, shm):
    """La orden de consola usa /dev/shm por defecto; en la prueba la carpeta temporal va a tmp_path."""
    real = N.rotar_clave_firma
    monkeypatch.setattr(N, "rotar_clave_firma", lambda *a, **k: real(*a, base_tmp=str(shm), **k))


def test_una_clave_ajena_no_recibe_la_firma_y_no_se_toca_nada(estado, tmp_path, shm):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    antes = (estado / N.CLAVE_AGE).read_bytes()
    with pytest.raises(N.ErrorNodos, match="no es una clave de la instalación"):
        N.rotar_clave_firma(estado, [publica, _clave_publica()], base_tmp=str(shm),
                            instalacion=_inst(publica, rescate), sello="ajena")
    assert (estado / N.CLAVE_AGE).read_bytes() == antes and not (estado / N.ARCHIVO).exists()


def test_la_instalacion_sale_de_los_metadatos_del_vault(tmp_path):
    humano, rescate = _clave_publica(), _clave_publica()
    datos = _datos(tmp_path, humano, rescate)
    assert N.claves_de_la_instalacion(datos) == frozenset({humano, rescate})


def test_sin_un_vault_no_se_sabe_quien_es_de_la_instalacion(tmp_path):
    datos = _datos(tmp_path, _clave_publica())
    (datos / "vault" / "sops" / "infrastructure.sops.yaml").unlink()
    with pytest.raises(N.ErrorNodos, match="falta"):
        N.claves_de_la_instalacion(datos)


def test_rotar_firma_por_consola_audita_el_exito_con_la_huella(estado, tmp_path, shm, monkeypatch, capsys):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    monkeypatch.setenv("BOVEDA_ESTADO", str(estado))
    _rotar_en_tmp(monkeypatch, shm)
    datos = _datos(tmp_path, publica, str(rescate.to_public()))
    assert N.main(["rotar-firma", "--datos", str(datos), "--destinatario", publica,
                   "--destinatario", str(rescate.to_public())]) == 0
    salida = capsys.readouterr().out
    nueva = (estado / N.CLAVE_PUB).read_text().strip()
    rotaciones = [l for l in _auditoria(estado) if l["accion"] == "rotar-firma"]
    assert len(rotaciones) == 1 and rotaciones[0]["quien"] == "consola"
    assert rotaciones[0]["huella"] == N.huella_de_publica(nueva)
    assert rotaciones[0]["huella"] in salida


def test_rotar_firma_por_consola_audita_el_rechazo_sin_guardar_la_clave(estado, tmp_path, shm, monkeypatch):
    _con_clave_activa(estado, tmp_path)
    monkeypatch.setenv("BOVEDA_ESTADO", str(estado))
    _rotar_en_tmp(monkeypatch, shm)
    datos = _datos(tmp_path, _clave_publica(), _clave_publica())
    ajena = _clave_publica()
    assert N.main(["rotar-firma", "--datos", str(datos), "--destinatario", ajena, "--destinatario", _clave_publica()]) == 1
    assert [l["accion"] for l in _auditoria(estado)] == ["rotar-firma-rechazada"]
    assert ajena not in (estado / "auditoria.jsonl").read_text(encoding="utf-8")


def test_firmas_retiradas_es_0700_aunque_el_umask_sea_0002(estado, tmp_path, shm):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    anterior = os.umask(0o002)
    try:
        N.rotar_clave_firma(estado, [publica, str(rescate.to_public())], base_tmp=str(shm),
                            instalacion=_inst(publica, rescate), sello="umask")
    finally:
        os.umask(anterior)
    assert oct((estado / N.ARCHIVO).stat().st_mode & 0o777) == "0o700"
    assert oct((estado / N.ARCHIVO / "umask").stat().st_mode & 0o777) == "0o700"


def test_la_publica_nueva_se_escribe_antes_de_sustituir_la_clave(estado, tmp_path, shm, monkeypatch):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    visto = {}
    real_replace = os.replace

    def espia(origen, destino):
        if os.path.basename(str(destino)) == N.CLAVE_AGE:
            visto["pub_al_sustituir"] = (estado / N.CLAVE_PUB).read_text().strip()
        return real_replace(origen, destino)
    monkeypatch.setattr(os, "replace", espia)
    nueva = N.rotar_clave_firma(estado, [publica, str(rescate.to_public())], base_tmp=str(shm),
                                instalacion=_inst(publica, rescate), sello="orden")
    assert visto["pub_al_sustituir"] == nueva


def test_un_fallo_al_archivar_no_sustituye_la_clave_activa(estado, tmp_path, shm, monkeypatch):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    antes = (estado / N.CLAVE_AGE).read_bytes()
    pub_antes = (estado / N.CLAVE_PUB).read_text()
    real_escribir = N._escribir

    def roto(ruta, datos, modo):
        if ruta.name == N.CLAVE_AGE and N.ARCHIVO in ruta.parts:
            raise OSError("fallo a propósito al archivar")
        return real_escribir(ruta, datos, modo)
    monkeypatch.setattr(N, "_escribir", roto)
    with pytest.raises(OSError, match="archivar"):
        N.rotar_clave_firma(estado, [publica, str(rescate.to_public())], base_tmp=str(shm),
                            instalacion=_inst(publica, rescate), sello="fallo")
    assert (estado / N.CLAVE_AGE).read_bytes() == antes
    assert (estado / N.CLAVE_PUB).read_text() == pub_antes


def test_un_sello_repetido_no_pisa_la_vieja_ya_archivada(estado, tmp_path, shm):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    destinos = [publica, str(rescate.to_public())]
    N.rotar_clave_firma(estado, destinos, base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="repetido")
    archivada = (estado / N.ARCHIVO / "repetido" / N.CLAVE_AGE).read_bytes()
    with pytest.raises(FileExistsError):
        N.rotar_clave_firma(estado, destinos, base_tmp=str(shm), instalacion=_inst(publica, rescate),
                            sello="repetido")
    assert (estado / N.ARCHIVO / "repetido" / N.CLAVE_AGE).read_bytes() == archivada


# ── B5: firma del kit, descargas como enlace, componente escribible por el grupo ───────────────────────


def _con_clave_en_el_kit(monkeypatch, cfg, contenido: bytes):
    """Sustituye la firma que va en el kit por `contenido`, como si el kit fuera de otra firma."""
    real = PR._kit

    def con_otra(c):
        nombre, datos = real(c)
        salida = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(datos)) as entrada, tarfile.open(fileobj=salida, mode="w") as o:
            for m in entrada.getmembers():
                if not m.isfile():
                    continue
                cuerpo = contenido if m.name.endswith("/firma-nodos.age") else entrada.extractfile(m).read()
                info = tarfile.TarInfo(m.name)
                info.size = len(cuerpo)
                o.addfile(info, io.BytesIO(cuerpo))
        return nombre, salida.getvalue()
    monkeypatch.setattr(PR, "_kit", con_otra)


def test_el_kit_con_una_firma_de_nodos_distinta_de_la_de_disco_no_se_escribe(cfg, base, salida, monkeypatch):
    (cfg.estado / "firma-nodos.age").write_bytes(b"cifrada de juguete")
    _con_clave_en_el_kit(monkeypatch, cfg, b"otra cifrada de juguete")
    with pytest.raises(PR.ErrorRecuperacion, match="firma-nodos.age no es el de disco"):
        PR.kit_consola(cfg, _claves(base), salida)
    assert not any(salida.iterdir())


def test_el_kit_con_la_firma_de_disco_si_se_escribe(cfg, base, salida):
    (cfg.estado / "firma-nodos.age").write_bytes(b"cifrada de juguete")
    destino = PR.kit_consola(cfg, _claves(base), salida)
    assert _miembros(destino.read_bytes())["firma-nodos.age"] == b"cifrada de juguete"


def test_descargas_como_enlace_no_se_sigue_para_copiar_el_paquete(m, tmp_path):
    ayudante = m.ayudante()
    lejos = tmp_path / "lejos"
    (lejos / "bundles").mkdir(parents=True)
    (lejos / "bundles" / "v0.3.0.bundle").write_bytes(b"un paquete que no es el de la web")
    m.rutas.lib.mkdir(parents=True, exist_ok=True)
    (m.rutas.lib / "descargas").symlink_to(lejos)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    with pytest.raises(A.ErrorVerbo, match="no hay paquete"):
        ayudante._copiar_bundle("v0.3.0", tmp)
    assert not (tmp / "paquete.bundle").exists()


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


def test_un_componente_escribible_por_el_grupo_no_vale(tmp_path):
    r = tmp_path / "raiz"
    (r / "real").mkdir(parents=True)
    fichero = r / "real" / "x"
    fichero.write_bytes(b"contenido\n")
    for d in (r, r / "real"):
        os.chmod(d, 0o755)
    os.chmod(fichero, 0o644)
    os.chmod(r / "real", 0o770)                       # el grupo puede escribir en el directorio
    with pytest.raises(of.Parada) as e:
        of.comprobar_fichero_nodo(str(fichero), [str(r)])
    assert str(r / "real") in str(e.value)
    os.chmod(r / "real", 0o750)
    try:
        of.comprobar_fichero_nodo(str(fichero), [str(r)])
    except of.Parada as e2:                           # otro componente de la ruta puede fallar; este no
        assert str(r / "real") not in str(e2)


def test_el_fetch_del_ayudante_rechaza_un_objeto_mal_formado(tmp_path):
    origen = tmp_path / "origen.git"
    git("init", "--bare", "--quiet", str(origen))

    def git_en(entrada: bytes, *args) -> bytes:
        return subprocess.run(["git", "--git-dir", str(origen), *args], input=entrada, capture_output=True,
                              check=True).stdout.strip()
    blob = git_en(b"x\n", "hash-object", "-w", "--stdin")
    arbol = git_en(b"100644 .git\x00" + bytes.fromhex(blob.decode()), "hash-object", "-t", "tree", "-w",
                   "--literally", "--stdin")
    commit = git_en(f"tree {arbol.decode()}\nauthor a <a@x> 0 +0000\ncommitter a <a@x> 0 +0000\n\nmalo\n".encode(),
                    "hash-object", "-t", "commit", "-w", "--literally", "--stdin")
    git_en(b"", "update-ref", "refs/heads/main", commit.decode())

    def traer(config: list, destino) -> int:
        git("init", "--bare", "--quiet", str(destino))
        return subprocess.run(["git", *config, "--git-dir", str(destino), "fetch", "--quiet", str(origen),
                               "+refs/heads/main:refs/heads/main"], capture_output=True).returncode
    i = A.GIT_NEUTRO.index("fetch.fsckObjects=true")
    sin_fsck = A.GIT_NEUTRO[:i - 1] + A.GIT_NEUTRO[i + 1:]         # el par «-c valor», sin el fsck
    assert traer(sin_fsck, tmp_path / "control.git") == 0, "el control sin fsck tiene que traer el objeto"
    assert traer(list(A.GIT_NEUTRO), tmp_path / "ayudante.git") != 0


# ── B6: kit --salida sin terminal y con ErrorNodos ────────────────────────────────────────────────────


def test_sin_terminal_no_se_pide_la_frase(cfg, base, monkeypatch):
    monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO("frase de prueba, inventada\n"))
    monkeypatch.setattr(PR.getpass, "getpass", lambda *a, **k: pytest.fail("pidió la frase sin terminal"))
    with pytest.raises(PR.ErrorRecuperacion, match="sin terminal"):
        PR.identidad_de_consola(cfg)


def test_kit_con_identidad_en_un_fichero_que_no_existe_sale_limpio(cfg, base, salida, monkeypatch, capsys):
    monkeypatch.setenv("BOVEDA_ESTADO", str(cfg.estado))
    monkeypatch.setenv("BOVEDA_IDENTIDAD", str(cfg.identidad))
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(salida / "no-existe"))
    assert PR.main(["kit", "--salida", str(salida)]) == 1
    err = capsys.readouterr().err
    assert "no puedo leer la identidad de SOPS_AGE_KEY_FILE" in err
    assert "Traceback" not in err and not any(salida.iterdir())
