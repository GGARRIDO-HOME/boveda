"""requirements.lock (paso 3d-iii del plan de la bóveda completa).

POR QUÉ: el instalador de la v1 hacía `pip install` con rangos de versiones y
sin hashes, así que la firma de la etiqueta no fijaba lo que se instalaba (lo
encontró la revisión adversarial del plan). Las dependencias van fijadas con sus
hashes en `requirements.lock`, dentro de la etiqueta firmada, y el instalador
del paso 8 las instalará con `pip install --require-hashes --no-deps`.

Regenerar (tras cambiar `dependencies` en pyproject.toml):

    uv pip compile pyproject.toml --generate-hashes --python-version 3.11 -o requirements.lock

Sin `--universal` (0.4): con él uv pone marcadores de entorno (`; python_version…`) que el lector estricto de
versiones_web.py rechaza. Sin él no hay marcadores y siguen todos los hashes de cada versión (Linux y macOS).
"""
import pathlib
import re
import tomllib

RAIZ = pathlib.Path(__file__).resolve().parent.parent
LOCK = RAIZ / "requirements.lock"


def _lock() -> dict:
    """{paquete: (versión, [hashes])}."""
    paquetes, actual = {}, None
    for linea in LOCK.read_text().splitlines():
        m = re.match(r"^([a-z0-9][a-z0-9._-]*)==([^ \\]+)", linea, re.I)
        if m:
            actual = m.group(1).lower().replace("_", "-")
            paquetes[actual] = (m.group(2), [])
        elif actual and "--hash=sha256:" in linea:
            paquetes[actual][1].append(linea.split("--hash=sha256:")[1].split()[0])
    return paquetes


def _directas() -> list[str]:
    datos = tomllib.loads((RAIZ / "pyproject.toml").read_text())
    return [re.split(r"[<>=!~ \[;]", d, maxsplit=1)[0].lower().replace("_", "-")
            for d in datos["project"]["dependencies"]]


def test_cada_dependencia_directa_esta_fijada():
    lock = _lock()
    for nombre in _directas():
        assert nombre in lock, f"{nombre} está en pyproject.toml y no en requirements.lock: regenéralo"


def test_cada_paquete_del_lock_lleva_hashes_de_64_hex():
    lock = _lock()
    assert lock, "requirements.lock vacío o ilegible"
    for nombre, (version, hashes) in lock.items():
        assert hashes, f"{nombre}=={version} sin --hash"
        assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes), nombre


def test_las_versiones_del_lock_estan_dentro_de_los_rangos_de_pyproject():
    datos = tomllib.loads((RAIZ / "pyproject.toml").read_text())
    lock = _lock()
    for dep in datos["project"]["dependencies"]:
        nombre = re.split(r"[<>=!~ \[;]", dep, maxsplit=1)[0].lower().replace("_", "-")
        version = tuple(int(x) for x in re.findall(r"\d+", lock[nombre][0])[:3])
        for op, limite in re.findall(r"(>=|<)\s*([0-9.]+)", dep):
            lim = tuple(int(x) for x in limite.split("."))
            if op == ">=":
                assert version[:len(lim)] >= lim, (dep, lock[nombre][0])
            else:
                assert version[:len(lim)] < lim, (dep, lock[nombre][0])


def test_la_version_del_paquete_es_la_de_la_etiqueta_que_se_firma():
    datos = tomllib.loads((RAIZ / "pyproject.toml").read_text())
    assert re.fullmatch(r"\d+\.\d+\.\d+(rc\d+)?", datos["project"]["version"])
