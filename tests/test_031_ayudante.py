"""0.3.1, lado del ayudante y de la web (revisión de la 0.3.0, ronda 3):

- N-C1: la regla de la versión mínima se comprueba (tests/regla_version_minima.py).
- N-C3: la web deja un `git bundle` con la etiqueta verificada; root lo copia y trae la etiqueta de la copia. Las
  pruebas de root (sin upload-pack, sin el clon) están en test_ayudante_versiones.py; aquí, la parte de la web.
- N-C6: el rechazo de un suelo mal formado (ayudante) y la comparación de versión de las ruedas (web).

Valores de juguete. Ninguna máquina real.
"""
import os
import pathlib
import subprocess

import pytest

import regla_version_minima as RVM
from ayudante_dobles import git
from boveda import ayudante as A
from boveda import versiones_web as V
from test_ayudante_versiones import m  # noqa: F401,F811  (fixture del ayudante)
from test_fase_030_ayudante2 import pip_doble  # noqa: F401,F811  (fixture: pip falso, git real)
from test_fase_030_ayudante3 import _origen

RAIZ = pathlib.Path(__file__).resolve().parent.parent
NO_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


# ── N-C1: la regla de la versión mínima ──────────────────────────────────────────────────────────────

def _arbol(tmp_path, *, version="0.3.1", minima="v0.3.1", changelog=None, pyproject=None):
    """Un árbol de juguete con lo que mira la regla: pyproject, CHANGELOG y empaquetado/version-minima."""
    r = tmp_path / "arbol"
    (r / "empaquetado").mkdir(parents=True)
    (r / "pyproject.toml").write_text(pyproject or f'[project]\nname = "boveda"\nversion = "{version}"\n')
    if minima is not None:
        (r / "empaquetado" / "version-minima").write_text(minima + "\n")
    texto = changelog if changelog is not None else f"# Cambios\n\n## {version} (pendiente)\nSeguridad: no\n- algo\n\n## 0.2.1\n- antes\n"
    (r / "CHANGELOG.md").write_text(texto)
    return r


def test_el_repo_cumple_la_regla_de_la_version_minima():
    """N-C1 con el repo real: la mínima tiene forma vX.Y.Z, no es posterior al pyproject, y si la sección de la versión
    dice «Seguridad: sí», la mínima es esa versión."""
    assert RVM.problemas(RAIZ) == []


def test_sin_fichero_de_version_minima_la_regla_falla(tmp_path):
    r = _arbol(tmp_path, minima=None)
    assert RVM.problemas(r) == ["falta empaquetado/version-minima"]


@pytest.mark.parametrize("malo", ["0.3.1", "v0.3", "vX.Y.Z", "v0.3.1-rc1", "v0.3.1;x"])
def test_la_minima_con_otra_forma_no_cumple(tmp_path, malo):
    r = _arbol(tmp_path, minima=malo)
    assert len(RVM.problemas(r)) == 1 and "no tiene la forma" in RVM.problemas(r)[0]


def test_una_minima_posterior_a_la_version_no_cumple(tmp_path):
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.2")
    assert any("posterior" in p for p in RVM.problemas(r))


def test_con_seguridad_si_la_minima_es_la_propia_version(tmp_path):
    """La regla pedida: arregla algo de seguridad → la mínima es esa misma versión. Con la mínima anterior, falla."""
    cambios = "# Cambios\n\n## 0.3.1 (pendiente)\nSeguridad: sí\n- arregla N-C1\n\n## 0.3.0\n- antes\n"
    viejo = _arbol(tmp_path / "a", version="0.3.1", minima="v0.3.0", changelog=cambios)
    assert RVM.problemas(viejo) == ["0.3.1 arregla algo de seguridad (Seguridad: sí) y la mínima es v0.3.0: "
                                    "tiene que ser v0.3.1"]
    bien = _arbol(tmp_path / "b", version="0.3.1", minima="v0.3.1", changelog=cambios)
    assert RVM.problemas(bien) == []


def test_con_seguridad_no_la_minima_puede_ser_anterior(tmp_path):
    cambios = "# Cambios\n\n## 0.3.1\nSeguridad: no\n- una función nueva\n\n## 0.3.0\n- antes\n"
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.0", changelog=cambios)
    assert RVM.problemas(r) == []


def test_con_seguridad_no_la_minima_no_baja_de_la_ultima_que_arreglo_seguridad(tmp_path):
    cambios = ("# Cambios\n\n## 0.3.3\nSeguridad: no\n- c\n\n## 0.3.2\nSeguridad: sí\n- b\n\n"
               "## 0.3.1\nSeguridad: no\n- a\n")
    baja = _arbol(tmp_path / "baja", version="0.3.3", minima="v0.3.1", changelog=cambios)
    assert RVM.problemas(baja) == ["la mínima (v0.3.1) es anterior a 0.3.2, que arregla algo de seguridad: "
                                   "tiene que ser v0.3.2 o posterior"]
    assert RVM.problemas(_arbol(tmp_path / "justa", version="0.3.3", minima="v0.3.2", changelog=cambios)) == []
    assert RVM.problemas(_arbol(tmp_path / "igual", version="0.3.3", minima="v0.3.3", changelog=cambios)) == []


def test_sin_linea_de_seguridad_una_version_posterior_a_la_0_3_0_no_cumple(tmp_path):
    # M3 (revisión de la 0.3.1, ronda 4): desde la 0.3.0 en adelante la línea es obligatoria.
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.0", changelog="# Cambios\n\n## 0.3.1\n- algo\n")
    assert RVM.problemas(r) == ["0.3.1 es posterior a la 0.3.0 y no lleva «Seguridad: sí» ni «Seguridad: no»"]


def test_dos_lineas_de_seguridad_en_una_seccion_no_cumplen(tmp_path):
    cambios = "## 0.3.1\nSeguridad: sí\nSeguridad: no\n"
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.1", changelog=cambios)
    assert any("líneas «Seguridad:»" in p for p in RVM.problemas(r))


def test_la_seccion_de_la_version_debe_existir(tmp_path):
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.1", changelog="## 0.3.0\n- antes\n")
    assert RVM.problemas(r) == ["CHANGELOG.md no tiene sección para 0.3.1"]


def test_la_seccion_no_confunde_0_3_1_con_0_3_10(tmp_path):
    cambios = "## 0.3.10\nSeguridad: sí\n\n## 0.3.1\nSeguridad: no\n- nada\n"
    r = _arbol(tmp_path, version="0.3.1", minima="v0.3.1", changelog=cambios)
    assert RVM.problemas(r) == []


# ── N-C3, lado web: el paquete que copia el ayudante es el de la etiqueta verificada ────────────────────

def test_la_web_deja_un_git_bundle_con_solo_la_etiqueta_verificada(tmp_path, pip_doble):
    ajustes = _origen(tmp_path)          # ya trae el clon (con la etiqueta firmada) y verifica en la descarga
    V.descargar_paquetes(ajustes, "v0.3.0")
    paquete = V.bundles_de(ajustes) / "v0.3.0.bundle"
    assert paquete.is_file() and not paquete.is_symlink()
    cabeceras = subprocess.run(["git", "bundle", "list-heads", str(paquete)], capture_output=True, text=True,
                               check=True).stdout
    refs = [l.split()[1] for l in cabeceras.splitlines() if l.strip()]
    assert refs == ["refs/tags/v0.3.0"], refs
    assert oct(V.bundles_de(ajustes).stat().st_mode & 0o777) == "0o700"


@pytest.mark.parametrize("tag", ["ligera", "sin_firma", "otro_firmante", "movida"])
def test_una_etiqueta_que_no_verifica_no_deja_paquete(tmp_path, pip_doble, tag):
    ajustes = _origen(tmp_path, tag=tag)
    with pytest.raises(V.ErrorVersiones):
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert not (V.bundles_de(ajustes) / "v0.3.0.bundle").exists()


def test_el_paquete_se_rehace_de_la_etiqueta_actual(tmp_path, pip_doble):
    ajustes = _origen(tmp_path)
    V.descargar_paquetes(ajustes, "v0.3.0")
    paquete = V.bundles_de(ajustes) / "v0.3.0.bundle"
    paquete.write_bytes(b"basura que no es un paquete")          # un paquete viejo o alterado
    V.preparar_bundle(ajustes, "v0.3.0")
    # `git bundle verify` necesita un repositorio: el de la prueba (ajustes.descargas), no el directorio desde el que
    # corre pytest (fuera de un repo, la prueba fallaba).
    assert subprocess.run(["git", "--git-dir", str(ajustes.descargas), "bundle", "verify", str(paquete)],
                          capture_output=True).returncode == 0


def test_el_paquete_no_guarda_nada_del_clon_que_no_sea_la_etiqueta(tmp_path, pip_doble):
    ajustes = _origen(tmp_path)
    commit = git("--git-dir", str(ajustes.descargas), "rev-parse", "refs/tags/v0.3.0^{commit}").stdout.strip()
    git("--git-dir", str(ajustes.descargas), "update-ref", "refs/heads/ajeno", commit)
    V.preparar_bundle(ajustes, "v0.3.0")
    cabeceras = subprocess.run(["git", "bundle", "list-heads", str(V.bundles_de(ajustes) / "v0.3.0.bundle")],
                               capture_output=True, text=True, check=True).stdout
    assert "refs/heads/ajeno" not in cabeceras


# ── N-C6: el suelo mal formado se rechaza, y la comparación de las ruedas tiene prueba ──────────────────

@pytest.mark.parametrize("malo", ["v0.3", "0.3.0", "v0.3.0;x", "main", "v0.3.0-rc1", "--upload-pack=x"])
def test_suelo_mal_formado_no_se_usa(m, malo):  # noqa: F811
    m.rutas.etc.mkdir(parents=True, exist_ok=True)
    m.rutas.suelo.write_text(malo + "\n")
    with pytest.raises(A.ErrorVerbo, match="no es una etiqueta"):
        m.ayudante()._comprobar_suelo("v0.3.0")


def test_suelo_con_bytes_no_ascii_no_se_lee(m):  # noqa: F811
    m.rutas.etc.mkdir(parents=True, exist_ok=True)
    m.rutas.suelo.write_bytes("v0.3.0é\n".encode("utf-8"))
    with pytest.raises(A.ErrorVerbo, match="no se puede leer la versión mínima"):
        m.ayudante()._comprobar_suelo("v0.3.0")


def test_suelo_valido_deja_pasar_lo_igual_o_superior_y_no_lo_inferior(m):  # noqa: F811
    m.rutas.etc.mkdir(parents=True, exist_ok=True)
    m.rutas.suelo.write_text("v0.3.0\n")
    ayu = m.ayudante()
    ayu._comprobar_suelo("v0.3.0")
    ayu._comprobar_suelo("v0.10.0")  # 0.10 > 0.3 numéricamente, no como texto
    with pytest.raises(A.ErrorVerbo, match="anterior a la versión mínima"):
        ayu._comprobar_suelo("v0.2.9")


def test_ruedas_con_otra_version_en_el_nombre_no_cuadran_aunque_el_hash_si(tmp_path):
    """La comparación de versión de `_ruedas_cuadran`: una rueda `pkg-2.0` con el contenido admitido para `pkg==1.0`
    NO cuadra con el lock. Sin la comparación, el hash bastaría y pasaría."""
    contenido = b"rueda de juguete\n"
    digest = __import__("hashlib").sha256(contenido).hexdigest()
    lock = f"pkg==1.0 --hash=sha256:{digest}\n".encode("ascii")
    carpeta = tmp_path / "ruedas"
    carpeta.mkdir()
    (carpeta / "pkg-2.0-py3-none-any.whl").write_bytes(contenido)
    assert V._ruedas_cuadran(carpeta, lock) is False
    (carpeta / "pkg-2.0-py3-none-any.whl").rename(carpeta / "pkg-1.0-py3-none-any.whl")
    assert V._ruedas_cuadran(carpeta, lock) is True
