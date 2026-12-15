"""instalar_version y volver_version. Root NO lee el clon de descargas (N-C3): lee el `git bundle` que deja la web, y
el clon es de la web (uid boveda), hostil si hace falta. El paquete lo hace la función REAL de la web
(`versiones_web.preparar_bundle`). instalar.sh es un doble que registra lo que recibe (la verificación de firma la
prueba test_ayudante_instalar.py contra el instalador real)."""
import os
import pathlib

import pytest

from ayudante_dobles import Montaje, git, repo_con_etiqueta
from boveda import ayudante as A

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


def _paquete(clon: pathlib.Path, etiqueta: str = "v0.3.0") -> pathlib.Path:
    """El `git bundle` de la etiqueta, hecho con la función real de la web (la misma que corre al verificar)."""
    from boveda import versiones_web as V
    V.preparar_bundle(V.Ajustes(origen="", descargas=clon, firmantes=clon / "no-firmantes"), etiqueta)
    return clon.parent / "bundles" / f"{etiqueta}.bundle"


@pytest.fixture
def descargas(m, tmp_path):
    """El clon que prepara la web: un bare con la etiqueta v0.3.0, y su paquete (`bundles/v0.3.0.bundle`)."""
    fuente = repo_con_etiqueta(tmp_path / "fuente", "v0.3.0")
    clon = m.rutas.descargas
    clon.parent.mkdir(parents=True, exist_ok=True)
    git("clone", "--bare", "--quiet", str(fuente), str(clon))
    _paquete(clon)
    return clon


@pytest.fixture
def instalador(m):
    """El instalador de la versión ACTUAL (verificada): un doble que registra sus argumentos. Y las ruedas que
    bajó la web para la etiqueta (la descarga de ruedas es de la fase D; aquí basta con que existan)."""
    ruedas = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    ruedas.mkdir(parents=True)
    (ruedas / "pruebapaquete-0.1-py3-none-any.whl").write_bytes(b"rueda de juguete\n")
    version = m.rutas.versiones / "v0.2.1"
    (version / "fuente/empaquetado").mkdir(parents=True)
    (m.rutas.opt / "actual").symlink_to(version)
    guion = version / "fuente/empaquetado/instalar.sh"
    guion.write_text(f"""#!/bin/bash
echo "$@" > "{m.dir}/instalar.args"
origen=""; paq=""
while [ $# -gt 0 ]; do case "$1" in --origen) origen="$2"; shift 2;; --paquetes) paq="$2"; shift 2;; *) shift;; esac; done
[ -n "$paq" ] && rm -rf "{m.dir}/paquetes.visto" && cp -r "$paq" "{m.dir}/paquetes.visto"
echo "$origen" > "{m.dir}/origen.ruta"
git --git-dir "$origen" config --local --list > "{m.dir}/origen.config"
git --git-dir "$origen" rev-parse -q --verify refs/tags/v0.3.0 >/dev/null || {{ echo "instalar.sh: sin etiqueta" >&2; exit 1; }}
exit "$(cat "{m.dir}/instalar.rc" 2>/dev/null || echo 0)"
""")
    guion.chmod(0o755)
    return guion


def _args(m) -> str:
    return (m.dir / "instalar.args").read_text().strip()


def test_instalar_version_no_pasa_el_clon_al_instalador_sino_un_repo_nuevo(m, descargas, instalador):
    ayu = m.ayudante()
    assert ayu._instalar_version({"etiqueta": "v0.3.0"}) == {"instalada": "v0.3.0"}
    origen = pathlib.Path((m.dir / "origen.ruta").read_text().strip())
    assert _args(m).startswith(f"--version v0.3.0 --origen {origen} --paquetes ")
    assert origen != descargas and descargas not in origen.parents
    claves = {l.split("=", 1)[0] for l in (m.dir / "origen.config").read_text().splitlines()}
    assert not any(k.startswith(("uploadpack", "filter", "include", "remote", "alias")) for k in claves), claves
    assert not origen.exists(), "el repo temporal se borra al acabar"
    assert m.llamadas("systemctl") == []  # el reinicio va después de contestar
    assert ayu._reinicio_pendiente is True
    ayu._reiniciar_ahora()
    assert m.llamadas("systemctl") == ["restart boveda.service"]


def test_una_configuracion_plantada_en_el_clon_no_se_ejecuta_como_root(m, descargas, instalador, tmp_path):
    """N-C3: la web (uid boveda) puede escribir en el clon. Aquí se planta de todo en su configuración y en su
    directorio DESPUÉS de hacer el paquete; el instalador tiene que ejecutarse igual y ninguna marca puede aparecer."""
    marca = tmp_path / "marca-clon"
    ejecuta = f"touch {marca}"
    git("--git-dir", str(descargas), "config", "core.fsmonitor", ejecuta)
    git("--git-dir", str(descargas), "config", "uploadpack.packObjectsHook", f"{ejecuta}; exec git pack-objects \"$@\"")
    git("--git-dir", str(descargas), "config", "core.sshCommand", ejecuta)
    git("--git-dir", str(descargas), "config", "alias.x", f"!{ejecuta}")
    git("--git-dir", str(descargas), "config", "filter.f.smudge", ejecuta)
    git("--git-dir", str(descargas), "config", "include.path", "/etc/passwd")
    (descargas / "objects/info").mkdir(parents=True, exist_ok=True)
    (descargas / "objects/info/alternates").write_text("/etc\n")
    m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert (m.dir / "instalar.args").exists(), "el instalador no llegó a correr"
    assert not marca.exists(), "una configuración del clon se ejecutó como root"
    origen = pathlib.Path((m.dir / "origen.ruta").read_text().strip())
    claves = {l.split("=", 1)[0] for l in (m.dir / "origen.config").read_text().splitlines()}
    assert not any(k.startswith(("core.fsmonitor", "core.sshcommand", "alias", "filter", "include", "uploadpack"))
                   for k in claves), claves
    assert not (origen / "objects/info/alternates").exists()


def test_root_no_lanza_upload_pack_ni_abre_el_clon(m, descargas, instalador, monkeypatch):
    """N-C3, la prueba que importa: ninguna orden de root menciona el clon de la web ni `upload-pack`. Root solo
    trae la etiqueta del paquete copiado a su carpeta temporal."""
    ayu = m.ayudante()
    ordenes = []
    original = ayu._ejecutar_crudo

    def espia(orden, **kw):
        ordenes.append(list(orden))
        return original(orden, **kw)

    monkeypatch.setattr(ayu, "_ejecutar_crudo", espia)
    ayu._instalar_version({"etiqueta": "v0.3.0"})
    texto = [" ".join(o) for o in ordenes]
    assert not any("upload-pack" in t for t in texto), texto
    assert not any(str(descargas) in t for t in texto), texto
    fetch = next(o for o in ordenes if "fetch" in o)
    assert fetch[-2].endswith("paquete.bundle") and fetch[-1] == "+refs/tags/v0.3.0:refs/tags/v0.3.0", fetch


def test_etiqueta_que_el_paquete_no_trae_no_instala(m, descargas, instalador):
    """Un paquete de otra etiqueta con nombre de esta: git no encuentra la etiqueta y no se instala nada."""
    dst = m.rutas.lib / "descargas" / "bundles" / "v0.9.9.bundle"
    dst.write_bytes((m.rutas.lib / "descargas" / "bundles" / "v0.3.0.bundle").read_bytes())
    with pytest.raises(A.ErrorVerbo, match="no trae la etiqueta v0.9.9"):
        m.ayudante()._instalar_version({"etiqueta": "v0.9.9"})
    assert not (m.dir / "instalar.args").exists()


def test_sin_paquete_no_hay_nada_que_instalar(m, instalador):
    with pytest.raises(A.ErrorVerbo, match="no hay paquete de v0.3.0"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})


def test_paquete_con_enlace_no_se_usa(m, descargas, instalador):
    bundle = m.rutas.lib / "descargas" / "bundles" / "v0.3.0.bundle"
    real = bundle.with_name("real.bundle")
    bundle.rename(real)
    bundle.symlink_to(real)
    with pytest.raises(A.ErrorVerbo, match="no hay paquete"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert not (m.dir / "instalar.args").exists()


def test_carpeta_de_paquetes_con_enlace_no_se_sigue(m, descargas, instalador, tmp_path):
    """La web (uid boveda) puede poner un enlace en `bundles/`: root no lo sigue a otro sitio."""
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "v0.3.0.bundle").write_bytes((m.rutas.lib / "descargas" / "bundles" / "v0.3.0.bundle").read_bytes())
    carpeta = m.rutas.lib / "descargas" / "bundles"
    for f in carpeta.iterdir():
        f.unlink()
    carpeta.rmdir()
    carpeta.symlink_to(fuera)
    with pytest.raises(A.ErrorVerbo, match="no hay paquete"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})


def test_paquete_que_es_una_tuberia_no_cuelga_la_copia(m, descargas, instalador):
    """O_NONBLOCK: una tubería puesta en lugar del paquete no bloquea a root; se rechaza por no ser regular."""
    bundle = m.rutas.lib / "descargas" / "bundles" / "v0.3.0.bundle"
    bundle.unlink()
    os.mkfifo(bundle)
    with pytest.raises(A.ErrorVerbo, match="no es un fichero regular"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})


def test_paquete_demasiado_grande_no_se_copia(m, descargas, instalador, monkeypatch):
    monkeypatch.setattr(A, "MAX_BUNDLE", 16)
    with pytest.raises(A.ErrorVerbo, match="demasiado grande"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})


def test_la_lista_de_desarme_del_fetch_lleva_el_hook_del_servidor(m, monkeypatch):
    """uploadpack.packObjectsHook es un programa que la CONFIGURACIÓN DEL CLON puede traer. El -c de desarme es
    la defensa; esta prueba fija que cada orden de git que lanza el ayudante lo lleva. (Medido con git 2.53: en un
    fetch file:// el hook no llega a ejecutarse, así que el comportamiento no se puede vigilar por ahí.)"""
    assert "uploadpack.packObjectsHook=/bin/false" in A.GIT_NEUTRO
    ayu = m.ayudante()
    capturadas = []
    original = ayu._ejecutar_crudo

    def espia(orden, **kw):
        capturadas.append(list(orden))
        return original(orden, **kw)

    monkeypatch.setattr(ayu, "_ejecutar_crudo", espia)
    ayu._git(["--version"])
    orden = capturadas[-1]
    par = orden.index("uploadpack.packObjectsHook=/bin/false")
    assert orden[par - 1] == "-c" and orden[0] == "git" and orden[-1] == "--version"


def test_si_el_instalador_falla_no_se_reinicia_nada(m, descargas, instalador):
    (m.dir / "instalar.rc").write_text("1")
    with pytest.raises(A.ErrorVerbo, match="no instaló v0.3.0"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert m.llamadas("systemctl") == []


def test_instalar_version_no_acepta_etiquetas_con_forma_rara(m):
    from boveda import ayudante_protocolo as P
    for mala in ("main", "v0.3.0;x", "--upload-pack=x", "v0.3.0\n"):
        with pytest.raises(P.ErrorProtocolo):
            P.codificar_peticion("instalar_version", {"etiqueta": mala})


# ── volver_version ───────────────────────────────────────────────────────────

def _version(m, nombre, verificada=True, instalada=True, incompleta=False, etiqueta_en_verificado=None):
    d = m.rutas.versiones / nombre
    d.mkdir(parents=True, exist_ok=True)
    if instalada:
        (d / ".instalada").write_text("")
    if verificada:
        (d / "VERIFICADO").write_text(f"etiqueta={etiqueta_en_verificado or nombre}\ncommit=abc\n")
    if incompleta:
        (d / ".instalando").write_text("")
    return d


def test_volver_version_solo_a_una_version_verificada(m):
    _version(m, "v0.2.0")
    _version(m, "v0.1.0", verificada=False)
    _version(m, "v0.1.5", incompleta=True)
    _version(m, "v0.1.7", etiqueta_en_verificado="v0.1.6")
    ayu = m.ayudante()
    for mala in ("v0.1.0", "v0.1.5", "v0.1.7", "v0.9.9"):
        with pytest.raises(A.ErrorVerbo):
            ayu._volver_version({"etiqueta": mala})
    assert m.llamadas("systemctl") == []


def test_volver_version_cambia_actual_y_reinicia(m, instalador):
    _version(m, "v0.2.0")
    ayu = m.ayudante()
    assert ayu._volver_version({"etiqueta": "v0.2.0"}) == {"actual": "v0.2.0"}
    assert os.readlink(m.rutas.actual) == str(m.rutas.versiones / "v0.2.0")
    assert m.llamadas("systemctl") == []  # el reinicio va después de contestar
    ayu._reiniciar_ahora()
    assert m.llamadas("systemctl") == ["restart boveda.service"]


def test_volver_version_no_sigue_un_enlace_a_otro_sitio(m):
    _version(m, "v0.2.0")
    (m.rutas.versiones / "v0.3.0").symlink_to(m.rutas.versiones / "v0.2.0")
    with pytest.raises(A.ErrorVerbo):
        m.ayudante()._volver_version({"etiqueta": "v0.3.0"})


def test_instalar_version_pasa_una_copia_de_las_ruedas_no_el_original(m, descargas, instalador):
    m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    pasado = pathlib.Path(_args(m).split("--paquetes ")[1])
    original = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    assert pasado != original and original not in pasado.parents
    # El instalador (doble) vio una copia con el mismo contenido, y esa copia ya no existe al acabar.
    assert (m.dir / "paquetes.visto" / "pruebapaquete-0.1-py3-none-any.whl").read_bytes() == b"rueda de juguete\n"
    assert not pasado.exists()


def test_sin_ruedas_de_la_etiqueta_no_instala(m, descargas, instalador):
    import shutil as sh
    sh.rmtree(m.rutas.lib / "descargas" / "paquetes" / "v0.3.0")
    with pytest.raises(A.ErrorVerbo, match="faltan las dependencias de v0.3.0"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert not (m.dir / "instalar.args").exists()


def test_ruedas_con_enlaces_no_se_usan(m, descargas, instalador):
    ruedas = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    (ruedas / "enlace.whl").symlink_to(ruedas / "pruebapaquete-0.1-py3-none-any.whl")
    with pytest.raises(A.ErrorVerbo, match="enlaces"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
