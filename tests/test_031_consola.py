"""0.3.1, consola con la bóveda instalada (docs/ROTACION.md §4 y §4.2):

- `kit --salida`: regenera el kit de recuperación con el estado de disco y lo VERIFICA con la identidad antes de escribir.
- `huellas regenerar`: regenera vault/huellas.json con la pimienta vigente y confirma ese fichero (solo ese) en el repo
  de datos, si es propio.

Identidades, pimienta y repo de juguete. El hijo que regenera las huellas (sops y el motor) se sustituye por uno que
escribe un fichero; lo que se prueba es lo que hace la orden alrededor. Ninguna clave real."""
import io
import json
import subprocess
import tarfile
from types import SimpleNamespace

import pyrage
import pytest

from boveda import instalacion as INS
from boveda import pasos_recuperacion as PR
from boveda import propio
from boveda import seguridad as S
from boveda.config import Config

FRASE = "frase de prueba, inventada"
PIMIENTA = "a" * 64            # inventada, 32 bytes o más


def _identidad_en_claro(ident) -> bytearray:
    return bytearray((str(ident) + "\n").encode("ascii"))


@pytest.fixture
def base(tmp_path):
    """Una bóveda instalada de juguete: identidad cifrada con frase, pimienta, claves públicas y estado."""
    b = tmp_path / "b"
    (b / "estado").mkdir(parents=True)
    humano = pyrage.x25519.Identity.generate()
    rescate = pyrage.x25519.Identity.generate()
    claro = _identidad_en_claro(humano)
    (b / "humano.age").write_bytes(S.cifrar_identidad(bytes(claro), FRASE))
    S.borrar(claro)
    (b / "pimienta-huellas").write_text(PIMIENTA + "\n")
    (b / "estado" / INS.CLAVES).write_text(json.dumps({"humana": str(humano.to_public()),
                                                       "rescate": str(rescate.to_public())}))
    return SimpleNamespace(raiz=b, humano=humano, rescate=rescate)


@pytest.fixture
def cfg(base):
    b = base.raiz
    return Config(modo="produccion", motor=b / "motor", estado=b / "estado", identidad=b / "humano.age",
                  datos=b / "datos", marca=b / "instalada", ayudante_socket=b / "ayu.sock",
                  cookie_segura=True, escucha="127.0.0.1", pimienta=b / "pimienta-huellas")


def _claves(base) -> bytearray:
    """La identidad en claro, como la da la orden (el paso por la frase se prueba aparte, con identidad_de_consola)."""
    return _identidad_en_claro(base.humano)


def _miembros(datos: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(datos)) as t:
        return {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t.getmembers()}


@pytest.fixture
def salida(base):
    d = base.raiz / "fuera"
    d.mkdir()
    return d


# ── kit --salida ────────────────────────────────────────────────────────────────────────────────────

def test_el_kit_de_consola_se_escribe_0600_y_abre_con_la_identidad(cfg, base, salida):
    destino = PR.kit_consola(cfg, _claves(base), salida)
    assert destino.parent == salida and oct(destino.stat().st_mode & 0o777) == "0o600"
    m = _miembros(destino.read_bytes())
    assert set(m) == {"humano.age", "pimienta-huellas.age", "LEEME.txt"}
    ids = [pyrage.x25519.Identity.from_str(l) for l in bytes(_claves(base)).decode().splitlines() if l.startswith("AGE-")]
    assert pyrage.decrypt(m["pimienta-huellas.age"], ids) == PIMIENTA.encode()
    assert pyrage.decrypt(m["pimienta-huellas.age"], [base.rescate]) == PIMIENTA.encode()
    assert m["humano.age"] == (base.raiz / "humano.age").read_bytes()


def test_el_kit_de_consola_no_es_comprimido_y_no_marca_el_del_asistente(cfg, base, salida):
    destino = PR.kit_consola(cfg, _claves(base), salida)
    assert destino.read_bytes()[257:262] == b"ustar"     # tar sin compresión (una gzip empieza por 1f 8b)
    assert not (cfg.estado / PR.KIT_ESTADO).exists()


def test_el_kit_con_firma_de_nodos_incluye_la_firma_de_disco(cfg, base, salida):
    (cfg.estado / "firma-nodos.age").write_bytes(b"cifrada de juguete")
    destino = PR.kit_consola(cfg, _claves(base), salida)
    assert _miembros(destino.read_bytes())["firma-nodos.age"] == b"cifrada de juguete"


def test_no_se_escribe_un_kit_dentro_del_repo_ni_del_estado(cfg, base):
    (base.raiz / "datos").mkdir()
    with pytest.raises(PR.ErrorRecuperacion, match="dentro del repo de datos"):
        PR.kit_consola(cfg, _claves(base), base.raiz / "datos")
    with pytest.raises(PR.ErrorRecuperacion, match="dentro del repo de datos"):
        PR.kit_consola(cfg, _claves(base), cfg.estado)


def test_una_identidad_ajena_no_produce_kit(cfg, base, salida):
    ajena = _identidad_en_claro(pyrage.x25519.Identity.generate())
    with pytest.raises(PR.ErrorRecuperacion, match="no es la de esta bóveda"):
        PR.kit_consola(cfg, ajena, salida)
    assert not any(salida.iterdir())


def test_un_kit_que_no_verifica_no_se_escribe(cfg, base, salida, monkeypatch):
    """La verificación va ANTES de escribir: si la pimienta del kit no es la de disco, no sale ningún fichero."""
    monkeypatch.setattr(PR, "_kit", lambda c: ("boveda-kit-recuperacion-x.tar", _kit_con_pimienta_ajena(base)))
    with pytest.raises(PR.ErrorRecuperacion, match="pimienta del kit no es la de disco"):
        PR.kit_consola(cfg, _claves(base), salida)
    assert not any(salida.iterdir()), "ni el temporal se queda"


def _kit_con_pimienta_ajena(base) -> bytes:
    ajena = pyrage.encrypt(b"b" * 64, [base.humano.to_public(), base.rescate.to_public()])
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for nombre, datos in (("r/humano.age", (base.raiz / "humano.age").read_bytes()),
                              ("r/pimienta-huellas.age", ajena), ("r/LEEME.txt", b"x")):
            info = tarfile.TarInfo(name=nombre)
            info.size = len(datos)
            t.addfile(info, io.BytesIO(datos))
    return buf.getvalue()


def test_no_sobrescribe_un_kit_del_mismo_dia(cfg, base, salida):
    PR.kit_consola(cfg, _claves(base), salida)
    with pytest.raises(PR.ErrorRecuperacion, match="ya hay un kit"):
        PR.kit_consola(cfg, _claves(base), salida)


def test_la_auditoria_registra_el_hecho_sin_contenido(cfg, base, salida):
    PR.kit_consola(cfg, _claves(base), salida)
    linea = (cfg.estado / "auditoria.jsonl").read_text()
    assert "kit-regenerado" in linea and "consola" in linea
    assert PIMIENTA not in linea and FRASE not in linea and "AGE-SECRET" not in linea


def test_la_frase_mala_no_da_identidad(base, cfg, monkeypatch):
    monkeypatch.setattr(PR, "_hay_terminal", lambda: True)     # sin terminal no se pide la frase (0.3.2, B6)
    monkeypatch.setattr(PR.getpass, "getpass", lambda *_: "otra frase")
    monkeypatch.delenv("SOPS_AGE_KEY_FILE", raising=False)
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    with pytest.raises(PR.ErrorRecuperacion, match="frase incorrecta"):
        PR.identidad_de_consola(cfg)


def test_la_identidad_del_entorno_sirve_sin_frase(base, cfg, monkeypatch):
    fichero = base.raiz / "identidad.txt"
    fichero.write_bytes(bytes(_claves(base)))
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(fichero))
    monkeypatch.setattr(PR.getpass, "getpass", lambda *_: pytest.fail("no debía pedir la frase"))
    claves = PR.identidad_de_consola(cfg)
    assert bytes(claves).startswith(b"AGE-SECRET-KEY-")


def test_main_kit_sin_argumentos_correctos_no_hace_nada(capsys):
    assert PR.main(["kit"]) == 2
    assert "kit --salida" in capsys.readouterr().err


# ── huellas regenerar ──────────────────────────────────────────────────────────────────────────────────

def _repo_de_datos(base, propio_):
    repo = base.raiz / "datos"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "vault").mkdir()
    (repo / "vault" / "huellas.json").write_text('{"agujas": {}, "version": 1}\n')
    (repo / "secretos.txt").write_text("texto del repo, sin tocar\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido", "commit", "-q", "-m", "inicial")
    if propio_:
        head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        propio.registrar_creado(base.raiz / "estado", repo, head, "prueba")
    return repo


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)


def _hijo_de_prueba(monkeypatch, contenido: dict):
    """Sustituye el hijo que regenera (sops + motor) por uno que escribe `vault/huellas.json` con `contenido`."""
    def regenera(cfg, claves):
        (cfg.datos / "vault" / "huellas.json").write_text(json.dumps(contenido) + "\n")
    monkeypatch.setattr(PR, "_regenerar_huellas", regenera)


def test_huellas_regenerar_confirma_solo_ese_fichero_y_lo_registra(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    (repo / "suelto.txt").write_text("sin confirmar, de otro\n")
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}, "version": 2})
    cfg = _con_datos(cfg, repo)
    texto = PR.regenerar_huellas_consola(cfg, _claves(base))
    assert "commit" in texto
    ultimo = _git(repo, "show", "--stat", "--format=%s", "HEAD").stdout
    assert "vault/huellas.json" in ultimo and "suelto.txt" not in ultimo and "secretos.txt" not in ultimo
    assert (repo / "suelto.txt").exists() and "suelto.txt" in _git(repo, "status", "--porcelain").stdout
    assert propio.ultimo_head(cfg.diario, repo) == _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_huellas_al_dia_no_hacen_commit(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    antes = _git(repo, "rev-parse", "HEAD").stdout
    _hijo_de_prueba(monkeypatch, {"agujas": {}, "version": 1})   # el mismo contenido que ya hay
    cfg = _con_datos(cfg, repo)
    assert "nada que confirmar" in PR.regenerar_huellas_consola(cfg, _claves(base))
    assert _git(repo, "rev-parse", "HEAD").stdout == antes


def test_huellas_de_un_repo_conectado_no_se_tocan(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=False)
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}})
    cfg = _con_datos(cfg, repo)
    antes = (repo / "vault" / "huellas.json").read_text()
    with pytest.raises(PR.ErrorRecuperacion, match="no es propio"):
        PR.regenerar_huellas_consola(cfg, _claves(base))
    assert (repo / "vault" / "huellas.json").read_text() == antes


def test_huellas_sin_pimienta_no_arranca(cfg, base, monkeypatch):
    repo = _repo_de_datos(base, propio_=True)
    (base.raiz / "pimienta-huellas").write_text("corta\n")
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}})
    cfg = _con_datos(cfg, repo)
    with pytest.raises(PR.ErrorRecuperacion, match="falta la pimienta"):
        PR.regenerar_huellas_consola(cfg, _claves(base))


def test_huellas_la_salida_no_trae_valores(cfg, base, monkeypatch, capsys):
    repo = _repo_de_datos(base, propio_=True)
    _hijo_de_prueba(monkeypatch, {"agujas": {"x": 1}, "version": 3})
    cfg = _con_datos(cfg, repo)
    texto = PR.regenerar_huellas_consola(cfg, _claves(base))
    assert PIMIENTA not in texto and "AGE-SECRET" not in texto


def _con_datos(cfg, repo):
    return Config(modo=cfg.modo, motor=cfg.motor, estado=cfg.estado, identidad=cfg.identidad, datos=repo,
                  marca=cfg.marca, ayudante_socket=cfg.ayudante_socket, cookie_segura=cfg.cookie_segura,
                  escucha=cfg.escucha, pimienta=cfg.pimienta)


def test_un_humano_age_que_no_es_el_de_disco_no_produce_kit(cfg, base, salida, monkeypatch):
    """La comprobación del humano.age: si el kit trae otro fichero de identidad, no se escribe nada."""
    otro = pyrage.x25519.Identity.generate()
    monkeypatch.setattr(PR, "_kit", lambda c: ("boveda-kit-recuperacion-x.tar", _kit_con_humano_ajeno(base, otro)))
    with pytest.raises(PR.ErrorRecuperacion, match="humano.age no es el de disco"):
        PR.kit_consola(cfg, _claves(base), salida)
    assert not any(salida.iterdir())


def _kit_con_humano_ajeno(base, otro) -> bytes:
    pim = pyrage.encrypt(PIMIENTA.encode(), [base.humano.to_public(), base.rescate.to_public()])
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for nombre, datos in (("r/humano.age", b"otra identidad de juguete"), ("r/pimienta-huellas.age", pim),
                              ("r/LEEME.txt", b"x")):
            info = tarfile.TarInfo(name=nombre)
            info.size = len(datos)
            t.addfile(info, io.BytesIO(datos))
    return buf.getvalue()
