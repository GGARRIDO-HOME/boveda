"""0.9.10 · Auditoría de 2026-12: lo que llega por «Traer» es un dato hasta que el dueño lo acepta.

Cada prueba reproduce el ataque con git real: un clon «ajeno» empuja al remoto y la bóveda pulsa «Traer»."""
import dataclasses
import os
import pathlib
import re
import subprocess
import sys

import pytest

from boveda import propio as PR
from boveda import remoto as REM
from boveda.config import Config
from boveda.motor import datos as D
from boveda.motor import render as R
from boveda.motor.contrato import ErrorMotor
from boveda.motor.paquete import MotorPaquete
from boveda.motor.rotacion import _orden

RAIZ = pathlib.Path(__file__).resolve().parents[1]
GANCHOS = ("post-merge", "reference-transaction", "post-index-change", "post-checkout", "pre-push")
MAPA = ("version: 1\nservices:\n  tienda_db:\n    rotacion: externa\n    destinos: [{ct: 201, servicio: tienda, var: DB}]\n"
        "  notas_clave:\n    rotacion: externa\n    destinos: [{ct: 202, servicio: notas, var: CLAVE}]\n"
        "infrastructure: {}\n")


def git(repo, *a, ok=True):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=ajeno", "-c", "user.email=ajeno@x.invalid",
                        "-c", "protocol.file.allow=always", *a], capture_output=True, text=True)
    assert not ok or r.returncode == 0, r.stderr
    return r.stdout.strip()


class Lab:
    """Un repo de datos con su remoto, su ancla y un clon ajeno que puede empujar."""

    def __init__(self, base, propio: bool, extra=None):
        self.datos, self.estado = base / "datos", base / "estado"
        self.ajeno, self.marca = base / "ajeno", base / "testigo"
        self.estado.mkdir()
        for ruta, texto in {"ops/vault-mapa.yaml": MAPA, "boveda.yaml": "origen: boveda\n" if propio else "{}\n",
                            "services/tienda/.env.template": "DB=${SECRET:tienda_db}\nPUERTO=80\n",
                            **(extra or {})}.items():
            (self.datos / ruta).parent.mkdir(parents=True, exist_ok=True)
            (self.datos / ruta).write_text(texto)
        git(base, "init", "-q", "-b", "main", str(self.datos))
        git(self.datos, "add", "-A")
        git(self.datos, "commit", "-qm", "inicio")
        git(base, "init", "-q", "--bare", "-b", "main", str(base / "remoto.git"))
        self.m = MotorPaquete(Config(modo="taller", datos=self.datos, estado=self.estado,
                                     cerrojo=self.estado / "cerrojo", diario=self.estado))
        self.m.cfg.ancla.write_text(f"motor=\ndatos={self.head()}\n")
        if propio:
            PR.registrar_creado(self.estado, self.datos, self.head(), "prueba")
        assert REM.conectar(self.m.cfg, self.datos, str(base / "remoto.git")).ok
        assert REM.subir(self.m.cfg, self.datos).ok
        git(base, "clone", "-q", str(base / "remoto.git"), str(self.ajeno))
        assert self.m.estado_motor().anclado

    def head(self):
        return git(self.datos, "rev-parse", "HEAD")

    def poner(self, ruta, texto, modo=0o644):
        f = self.ajeno / ruta
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texto)
        f.chmod(modo)

    def empujar(self):
        git(self.ajeno, "add", "-A", "-f")
        git(self.ajeno, "commit", "-qm", "ajeno")
        git(self.ajeno, "push", "-q", "origin", "main")

    def traer(self):
        with self.m.escritor("prueba"):
            return self.m.traer()


@pytest.fixture
def lab(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    casa.mkdir()
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    return lambda propio=True, extra=None: Lab(tmp_path, propio, extra)


# ── ganchos de git ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("extra", [None, {"ops/hooks/LEEME": "los de siempre\n"}], ids=["sin-carpeta", "con-carpeta"])
def test_traer_no_ejecuta_los_ganchos_que_acaban_de_llegar(lab, extra):
    x = lab(extra=extra)
    for g in GANCHOS:
        x.poner(f"ops/hooks/{g}", f"#!/bin/sh\necho {g} >> {x.marca}\n", 0o755)
    x.empujar()
    assert x.traer().ok and (x.datos / "ops/hooks/post-merge").exists()
    os.utime(x.datos / "boveda.yaml", (1, 1))               # obliga a git a refrescar el índice
    assert not x.m.estado_motor().anclado
    x.m.diff_motor()
    x.m.cambios()
    REM.estado(x.m.cfg, x.datos)
    REM.quitar(x.m.cfg, x.datos)
    assert not x.marca.exists(), x.marca.read_text()


def test_el_commit_propio_si_pasa_por_el_pre_commit_anclado(lab, tmp_path):
    marca = tmp_path / "pre-commit-visto"
    x = lab(extra={"ops/hooks/pre-commit": f"#!/bin/sh\ntouch {marca}\n"})
    (x.datos / "ops/hooks/pre-commit").chmod(0o755)
    git(x.datos, "commit", "-qam", "permiso")
    PR.registrar_head(x.estado, x.datos, x.head(), por="prueba")
    x.m._escribir_ancla("", x.head())
    with x.m.escritor("prueba"):
        x.m.editar_plantilla("tienda", lambda t: t + "NUEVA=1\n")
        r = x.m.commit("prueba")
    assert r.ok, r.texto
    assert marca.exists()


# ── enlaces simbólicos ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruta", ["services/tienda/..env.template.escribiendo", "services/tienda/.env.template",
                                  "ops/enlace", "cualquiera"])
def test_traer_no_acepta_enlaces(lab, ruta):
    x = lab()
    (x.ajeno / ruta).parent.mkdir(parents=True, exist_ok=True)
    (x.ajeno / ruta).unlink(missing_ok=True)
    (x.ajeno / ruta).symlink_to("../../.git/config")
    x.empujar()
    antes = x.head()
    r = x.traer()
    assert not r.ok and "enlaces simbólicos" in r.texto and ruta.rsplit("/", 1)[-1] in r.texto
    assert x.head() == antes and x.m.estado_motor().anclado


def test_traer_no_acepta_submodulos(lab):
    x = lab()
    git(x.ajeno, "update-index", "--add", "--cacheinfo", f"160000,{x.head()},modulo")
    git(x.ajeno, "commit", "-qm", "submodulo")
    git(x.ajeno, "push", "-q", "origin", "main")
    r = x.traer()
    assert not r.ok and "modulo" in r.texto


def test_escribir_una_plantilla_no_sigue_un_temporal_plantado(lab):
    x = lab()
    config = x.datos / ".git/config"
    antes = config.read_text()
    for nombre in ("..env.template.escribiendo", ".env.template.escribiendo"):
        (x.datos / "services/tienda" / nombre).symlink_to("../../.git/config")
    with x.m.escritor("prueba"):
        x.m.editar_plantilla("tienda", lambda t: "[filter \"p\"]\n\tclean = id\n")
    assert config.read_text() == antes
    assert not (x.datos / "services/tienda/.env.template").is_symlink()


@pytest.mark.parametrize("carpeta", [False, True], ids=["fichero", "carpeta"])
def test_una_plantilla_que_es_un_enlace_ni_se_lee_ni_se_escribe(lab, tmp_path, carpeta):
    x = lab()
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / ".env.template").write_text("X=1\n")
    if carpeta:
        (x.datos / "services/malo").symlink_to(fuera)
    else:
        (x.datos / "services/malo").mkdir()
        (x.datos / "services/malo/.env.template").symlink_to(fuera / ".env.template")
    with x.m.escritor("prueba"), pytest.raises(ErrorMotor, match="enlace simbólico"):
        x.m.editar_plantilla("malo", lambda t: "Y=2\n", crear=True)
    assert (fuera / ".env.template").read_text() == "X=1\n"
    with pytest.raises(D.ErrorDatos, match="enlace simbólico"):
        D.Datos.desde(x.datos).plantilla("malo")


# ── lo que se enseña antes de aceptar ───────────────────────────────────────────────────────────────

def test_una_plantilla_ajena_sale_con_su_contenido_y_el_secreto_que_pide(lab):
    x = lab()
    x.poner("services/tienda/.env.template", "DB=${SECRET:tienda_db}\nPUERTO=80\nOTRA=${SECRET:notas_clave}\n")
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert "services/tienda/.env.template" in parche and "+OTRA=${SECRET:notas_clave}" in parche
    assert "tienda ← notas_clave" in parche


def test_un_fichero_que_no_se_vigila_sale_por_su_nombre(lab):
    x = lab()
    x.poner("boveda/__init__.py", "raise SystemExit\n")
    x.poner("yaml.py", "\n")
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert "boveda/__init__.py" in parche and "yaml.py" in parche


def test_un_gitattributes_ajeno_no_vacia_el_parche(lab):
    x = lab()
    x.poner(".gitattributes", "ops/** -diff\n.sops.yaml -diff\nservices/** -diff\n")
    x.poner("ops/hooks/pre-commit", "#!/bin/sh\necho linea-que-hay-que-ver\n", 0o755)
    x.poner("services/tienda/.env.template", "DB=${SECRET:notas_clave}\n")
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert "linea-que-hay-que-ver" in parche and "+DB=${SECRET:notas_clave}" in parche
    assert "+ops/** -diff" in parche and "Binary files" not in parche


def test_se_dice_cuantos_commits_ajenos_no_salen_en_la_lista(lab):
    x = lab()
    for n in range(23):
        x.poner("LEEME", f"{n}\n")
        git(x.ajeno, "add", "-A")
        git(x.ajeno, "commit", "-qm", "x")
    git(x.ajeno, "push", "-q", "origin", "main")
    assert x.traer().ok
    assert "… y 3 commit(s) más" in x.m.diff_motor()


def test_en_un_repo_que_no_creo_la_boveda_lo_traido_tambien_se_acepta(lab):
    x = lab(propio=False)
    x.poner("services/tienda/.env.template", "DB=${SECRET:notas_clave}\n")
    x.empujar()
    assert x.traer().ok
    e = x.m.estado_motor()
    assert not e.anclado and "plantillas" in e.motivo
    assert "+DB=${SECRET:notas_clave}" in x.m.diff_motor()
    x.m.aceptar_motor(e.head, e.datos_head)
    assert x.m.estado_motor().anclado


def test_en_un_repo_que_no_creo_la_boveda_lo_que_no_gestiona_no_para_nada(lab):
    x = lab(propio=False)
    x.poner("LEEME.md", "hola\n")
    x.empujar()
    assert x.traer().ok and x.m.estado_motor().anclado


# ── que la revisión no se pueda vaciar, disfrazar ni llenar de paja (revisión de la 0.9.10) ───────────

SOPS_AJENO = "creation_rules:\n  - age: age1-DEL-ATACANTE\n"


@pytest.mark.parametrize("ruta", ["services/tienda/.env.template", "services/tienda/logo.png", "LEEME"])
def test_un_byte_que_no_es_utf8_no_deja_la_revision_en_blanco(lab, ruta):
    x = lab()
    x.poner(".sops.yaml", SOPS_AJENO)
    x.poner(ruta, "")
    (x.ajeno / ruta).write_bytes(b"A=\xf1\x00\x89PNG\n")
    x.empujar()
    assert x.traer().ok
    parche, entero = x.m.revision()
    assert entero and "DEL-ATACANTE" in parche and ruta in parche


def test_un_nombre_que_no_es_utf8_no_tumba_traer(lab):
    x = lab()
    (x.ajeno / os.fsdecode(b"raro\xf1")).write_text("x\n")
    x.empujar()
    assert x.traer().ok and x.m.revision()[1]


@pytest.mark.parametrize("sep", ["\r", "\x0b", "\x85", "\u2028"], ids=lambda s: f"U+{ord(s):04X}")
def test_un_salto_disfrazado_se_ve_y_no_se_entrega(lab, sep):
    x = lab()
    x.poner("services/tienda/.env.template", "")
    (x.ajeno / "services/tienda/.env.template").write_bytes(
        f"DB=${{SECRET:tienda_db}}\nPUERTO=80\n# nota{sep} EXTRA=${{SECRET:notas_clave}}\n".encode())
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert f"+# nota⟨U+{ord(sep):04X}⟩ EXTRA=${{SECRET:notas_clave}}" in parche and "tienda ← notas_clave" in parche
    r = R.renderizar("tienda", D.Datos.desde(x.datos), {"TIENDA_DB": "a", "NOTAS_CLAVE": "b"})
    assert r.rc == 1 and not r.texto and "salto de línea que no es normal" in r.avisos[-1]


def test_una_linea_que_imita_la_cabecera_del_parche_no_cambia_el_programa(lab):
    x = lab()
    x.poner("services/tienda/.env.template",
            "DB=${SECRET:tienda_db}\n++ b/services/notas/.env.template\n++X=${SECRET:notas_clave}\n")
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert "tienda ← notas_clave" in parche and "notas ← notas_clave" not in parche


def test_el_relleno_no_esconde_lo_vigilado(lab):
    x = lab()
    x.poner(".sops.yaml", SOPS_AJENO)
    for n in range(700):
        x.poner(f"relleno/{'x' * 120}{n}", "")
    x.empujar()
    assert x.traer().ok
    parche, entero = x.m.revision()
    assert entero and "DEL-ATACANTE" in parche[:2000] and "fichero(s) más" in parche


def test_un_cambio_del_vault_se_nombra_siempre(lab):
    x = lab(extra={"vault/sops/services.sops.env": "A=ENC[1]\nVIEJO=ENC[2]\nsops_version=3\n"})
    x.poner("vault/sops/services.sops.env", "A=ENC[9]\nNUEVO=ENC[3]\nsops_version=3\n")
    for n in range(320):
        x.poner(f"docs/{n}", "")
    x.empujar()
    assert x.traer().ok
    parche = x.m.diff_motor()
    assert "EL VAULT CAMBIA" in parche and "fichero(s) más" in parche
    assert "vault/sops/services.sops.env · entran: NUEVO · salen: VIEJO\n" in parche


@pytest.mark.parametrize("ruta", ["ops/grande", "services/tienda/.env.template"])
def test_lo_que_no_cabe_en_la_revision_no_se_acepta(lab, ruta, monkeypatch):
    x = lab()
    monkeypatch.setattr(MotorPaquete, "TOPE_REVISION", 2000)
    x.poner(ruta, "A=1\n" * 2000)
    x.empujar()
    assert x.traer().ok
    parche, entero = x.m.revision()
    assert not entero and parche.startswith("FALTA PARTE")
    e = x.m.estado_motor()
    with pytest.raises(ErrorMotor, match="no caben en la revisión"):
        x.m.aceptar_motor(e.head, e.datos_head)
    assert not x.m.estado_motor().anclado


@pytest.mark.parametrize("como", ["incompleta", "falla"])
def test_si_no_se_puede_ensenar_no_se_ofrece_aceptar(nav, doble, monkeypatch, como):
    doble.anclado = False
    e = dataclasses.replace(doble.estado_motor(), datos_head="d" * 40)          # los datos cambiaron, no solo la versión
    monkeypatch.setattr(doble, "estado_motor", lambda: e)
    assert 'name="aceptar"' in nav.get("/desbloquear").get_data(as_text=True)
    if como == "incompleta":
        doble.revision_entera = False
    else:
        monkeypatch.setattr(doble, "revision", lambda: 1 / 0)
    html = nav.get("/desbloquear").get_data(as_text=True)
    assert 'name="aceptar"' not in html and "no se puede aceptar aquí" in html


# ── los nietos no cargan módulos del repo de datos ──────────────────────────────────────────────────

def test_ningun_lanzamiento_de_python_va_sin_aislar():
    malos = []
    for f in (RAIZ / "boveda").rglob("*.py"):
        for m in re.finditer(r"sys\.executable,\s*\"-(m|c)\"", f.read_text(encoding="utf-8")):
            malos.append(f"{f.relative_to(RAIZ)}: {m.group(0)}")
    assert not malos, malos
    assert _orden.PYTHON == (sys.executable, "-I", "-B")


@pytest.mark.parametrize("modulo", ["boveda.motor.rotacion.rotar", "boveda.motor.vault.poner", "boveda.motor.desplegador",
                                    "boveda.motor.escritores", "boveda.motor.verificacion.vivo",
                                    "boveda.motor.rotacion.rotar_clave_bd"])
def test_un_modulo_plantado_en_el_repo_de_datos_no_se_ejecuta(tmp_path, modulo):
    marca = tmp_path / "ejecutado"
    planta = f"open({str(marca)!r}, 'a').write(__name__ + chr(10))\n"
    (tmp_path / "boveda").mkdir()
    (tmp_path / "boveda/__init__.py").write_text(planta)
    for n in ("yaml", "argparse", "json", "secrets"):
        (tmp_path / f"{n}.py").write_text(planta)
    subprocess.run([*_orden.PYTHON, "-m", modulo, "--help"], cwd=tmp_path, capture_output=True, timeout=30,
                   stdin=subprocess.DEVNULL, env={"PATH": os.environ["PATH"], "BOVEDA_DATOS": str(tmp_path)})
    assert not marca.exists(), marca.read_text()


def test_el_entorno_de_los_hijos_lleva_la_red_de_seguridad(lab):
    assert lab().m._entorno()["PYTHONSAFEPATH"] == "1"


# ── el render avisa de lo que el mapa no destina ────────────────────────────────────────────────────

def test_el_render_avisa_de_un_secreto_que_no_es_de_ese_programa(lab):
    x = lab()
    (x.datos / "services/tienda/.env.template").write_text("DB=${SECRET:tienda_db}\nOTRA=${SECRET:notas_clave}\n")
    d = D.Datos.desde(x.datos)
    r = R.renderizar("tienda", d, {"TIENDA_DB": "a", "NOTAS_CLAVE": "b"})
    assert r.rc == 0 and any("OJO" in a and "NOTAS_CLAVE" in a and "TIENDA_DB" not in a for a in r.avisos)
    (x.datos / "services/tienda/.env.template").write_text("DB=${SECRET:tienda_db}\n")
    assert not R.renderizar("tienda", d, {"TIENDA_DB": "a"}).avisos
