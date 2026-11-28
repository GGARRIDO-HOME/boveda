"""Lectura y cerrojo por descriptor, y temporal de postgres por descriptor (revisión de la confirmación final,
0.2.1). Cada punto tiene aquí su prueba y su mutante en tests/mutantes.py:

  N-B  GUION_POSTGRES crea el temporal con `set -C`, lo escribe por el descriptor 3 y lo ajusta por /proc/$$/fd/3;
       un enlace o fichero plantado en ese nombre no recibe el valor y no se borra
  N-C  GUION_LEER y los guiones del cerrojo abren el nombre UNA vez, sin seguir enlaces, comprueban que el inodo
       sigue siendo el del nombre y leen del descriptor

La carrera (el nombre cambia entre la comprobación y la apertura) se simula con un `stat` de prueba que sustituye
el nombre por un enlace justo antes de la comprobación de inodo: determinista, sin depender del planificador.
"""
import json
import os
import pathlib
import shutil
import stat as stat_mod
import subprocess
import sys
import textwrap

import pytest

from boveda.conectores import orden_forzada as of

STAT_REAL = shutil.which("stat") or "/usr/bin/stat"

# `stat` de prueba: la primera vez que se le pide el NOMBRE, lo cambia por un enlace al fichero ajeno (la carrera).
SHIM_STAT = textwrap.dedent(f"""\
    #!/bin/sh
    last=""
    for a in "$@"; do last="$a"; done
    if [ -n "$CAMBIAR_A" ] && [ "$last" = "$CAMBIAR_NOMBRE" ]; then
      rm -f -- "$last"
      ln -s -- "$CAMBIAR_A" "$last"
      unset CAMBIAR_A
    fi
    exec {STAT_REAL} "$@"
""")

# `runuser` de prueba: anota lo que recibe y, si el SQL lee un fichero con pg_read_file, copia su contenido y modo.
SHIM_RUNUSER = textwrap.dedent("""\
    #!{python}
    import json, os, re, sys
    args = sys.argv[1:]
    info = {{"argv": args}}
    m = re.search(r"pg_read_file\\('([^']+)'\\)", args[-1])
    if m and os.path.exists(m.group(1)):
        p = m.group(1)
        info["contenido"] = open(p, "rb").read().decode()
        info["modo"] = oct(os.stat(p).st_mode & 0o777)
    open(os.environ["RECOGIDO"], "w").write(json.dumps(info))
    sys.exit(int(os.environ.get("RC_PSQL", "0")))
""")


def _shim(tmp_path, nombre, texto):
    d = tmp_path / ("shim-" + nombre)
    d.mkdir(exist_ok=True)
    f = d / nombre
    f.write_text(texto)
    f.chmod(0o755)
    return d


def _entorno(extra=None):
    return {**os.environ, **(extra or {})}


def _sh(guion, *args, entrada=b"", env=None):
    return subprocess.run(["sh", "-c", guion, "_", *map(str, args)], input=entrada, capture_output=True,
                          env=env or _entorno())


def _con_carrera(tmp_path, nombre, victima):
    """Un entorno donde el nombre `nombre` se cambia por un enlace a `victima` en cuanto el guion compara inodos."""
    shim = _shim(tmp_path, "stat", SHIM_STAT)
    return _entorno({"PATH": f"{shim}:{os.environ['PATH']}", "CAMBIAR_A": str(victima),
                     "CAMBIAR_NOMBRE": str(nombre)})


# ── N-C: lectura ─────────────────────────────────────────────────────────────

def test_leer_devuelve_el_contenido_por_el_descriptor(tmp_path):
    f = tmp_path / "config.env"
    f.write_bytes(b"A=1\nB=dos\n")
    r = _sh(of.GUION_LEER, f)
    assert r.returncode == 0 and r.stdout == b"A=1\nB=dos\n"


def test_leer_no_sigue_un_enlace(tmp_path):
    victima = tmp_path / "fuera.env"
    victima.write_bytes(b"CLAVE=ajena\n")
    enlace = tmp_path / "config.env"
    enlace.symlink_to(victima)
    r = _sh(of.GUION_LEER, enlace)
    assert r.returncode == 6 and b"ajena" not in r.stdout


def test_leer_falla_si_el_nombre_cambia_entre_la_comprobacion_y_la_lectura(tmp_path):
    f = tmp_path / "config.env"
    f.write_bytes(b"CLAVE=propia\n")
    victima = tmp_path / "fuera.env"
    victima.write_bytes(b"CLAVE=ajena\n")
    r = _sh(of.GUION_LEER, f, env=_con_carrera(tmp_path, f, victima))
    assert r.returncode == 6, r.stderr
    assert b"ajena" not in r.stdout and b"propia" not in r.stdout


def test_la_lectura_va_por_el_descriptor_no_por_el_nombre():
    lineas = of.GUION_LEER.splitlines()
    i = next(k for k, l in enumerate(lineas) if l.strip() == 'exec 3< "$1" || exit 6')
    assert '[ "$(stat -c %d:%i -- "$1")" = "$(stat -L -c %d:%i /proc/$$/fd/3)" ]' in lineas[i + 1]
    assert lineas[-1].strip() == "exec cat <&3", "el contenido sale del descriptor, no del nombre"
    assert 'cat -- "$1"' not in of.GUION_LEER


# ── N-C: cerrojo ─────────────────────────────────────────────────────────────

def test_cerrojo_leer_da_tamano_y_contenido_por_el_descriptor(tmp_path):
    lock = tmp_path / "repo-de-datos-secrets.lock"
    lock.write_bytes(b"12345-host:99\n")
    r = _sh(of.GUION_CERROJO_LEER, lock)
    assert r.returncode == 0
    assert r.stdout.split(b"\n", 1) == [b"14", b"12345-host:99\n"]


def test_cerrojo_leer_no_sigue_un_enlace(tmp_path):
    victima = tmp_path / "fuera"
    victima.write_bytes(b"ajena\n")
    lock = tmp_path / "lock"
    lock.symlink_to(victima)
    r = _sh(of.GUION_CERROJO_LEER, lock)
    assert r.returncode == 6 and b"ajena" not in r.stdout


def test_cerrojo_leer_falla_si_el_nombre_cambia_tras_la_comprobacion(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"propio\n")
    victima = tmp_path / "fuera"
    victima.write_bytes(b"ajena\n")
    r = _sh(of.GUION_CERROJO_LEER, lock, env=_con_carrera(tmp_path, lock, victima))
    assert r.returncode == 6
    assert b"ajena" not in r.stdout and b"propio" not in r.stdout


def test_cerrojo_soltar_con_el_quien_correcto_lo_quita(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"yo@host:1\n")
    r = _sh(of.GUION_CERROJO_SOLTAR, lock, "yo@host:1")
    assert r.returncode == 0 and not lock.exists()


def test_cerrojo_soltar_de_otro_no_lo_quita(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"otro@host:2\n")
    r = _sh(of.GUION_CERROJO_SOLTAR, lock, "yo@host:1")
    assert r.returncode == 9 and lock.read_bytes() == b"otro@host:2\n"


def test_cerrojo_soltar_sin_fichero_es_correcto(tmp_path):
    assert _sh(of.GUION_CERROJO_SOLTAR, tmp_path / "no-existe", "yo").returncode == 0


def test_cerrojo_soltar_no_sigue_un_enlace_ni_borra_la_victima(tmp_path):
    victima = tmp_path / "fuera"
    victima.write_bytes(b"ajena\n")
    lock = tmp_path / "lock"
    lock.symlink_to(victima)
    r = _sh(of.GUION_CERROJO_SOLTAR, lock, "ajena")
    assert r.returncode == 6 and victima.read_bytes() == b"ajena\n" and lock.is_symlink()


def test_cerrojo_soltar_falla_cerrado_si_el_nombre_cambia_tras_leerlo(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"yo@host:1\n")
    victima = tmp_path / "fuera"
    victima.write_bytes(b"ajena\n")
    r = _sh(of.GUION_CERROJO_SOLTAR, lock, "yo@host:1", env=_con_carrera(tmp_path, lock, victima))
    assert r.returncode == 6
    assert victima.read_bytes() == b"ajena\n" and lock.is_symlink()


# ── N-B: el temporal de postgres ─────────────────────────────────────────────

def _postgres(tmp_path, valor=b"clave-nueva\n", extra=None):
    recogido = tmp_path / "recogido.json"
    shim = _shim(tmp_path, "runuser", SHIM_RUNUSER.format(python=sys.executable))
    env = _entorno({"PATH": f"{shim}:{os.environ['PATH']}", "RECOGIDO": str(recogido), **(extra or {})})
    tmp = tmp_path / ".boveda-prueba"
    sql = f"UPDATE t SET c = pg_read_file('{tmp}') WHERE id = 1"
    r = _sh(of.GUION_POSTGRES, tmp, "base", sql, entrada=valor, env=env)
    return r, tmp, recogido


def test_postgres_escribe_el_temporal_por_descriptor_y_queda_en_modo_400(tmp_path):
    r, tmp, recogido = _postgres(tmp_path, b"clave-nueva\n")
    assert r.returncode == 0, r.stderr
    info = json.loads(recogido.read_text())
    assert info["contenido"] == "clave-nueva\n"
    assert info["modo"] == "0o400", "el temporal se ajusta por el descriptor antes de que lo lea postgres"
    assert not tmp.exists(), "el temporal se borra al acabar"


def test_postgres_no_escribe_en_un_enlace_plantado_en_el_nombre_del_temporal(tmp_path):
    victima = tmp_path / "fuera"
    victima.write_bytes(b"AJENO\n")
    tmp = tmp_path / ".boveda-prueba"
    tmp.symlink_to(victima)
    recogido = tmp_path / "recogido.json"
    shim = _shim(tmp_path, "runuser", SHIM_RUNUSER.format(python=sys.executable))
    env = _entorno({"PATH": f"{shim}:{os.environ['PATH']}", "RECOGIDO": str(recogido)})
    r = _sh(of.GUION_POSTGRES, tmp, "base", "SELECT 1", entrada=b"CLAVE-NUEVA\n", env=env)
    # `exec N> fichero` que falla es fatal para un sh no interactivo: sale con 2, no con 6. Lo que importa es que sea
    # distinto de 0 y que no llegue nada al fichero de fuera.
    assert r.returncode != 0
    assert victima.read_bytes() == b"AJENO\n", "el valor no llega al fichero de fuera"
    assert tmp.is_symlink(), "el enlace plantado no se borra: el trap solo se arma tras crear el temporal"
    assert not recogido.exists(), "postgres no llega a ejecutarse"


def test_postgres_no_sobrescribe_un_fichero_que_ya_estaba(tmp_path):
    tmp = tmp_path / ".boveda-prueba"
    tmp.write_bytes(b"AJENO\n")
    recogido = tmp_path / "recogido.json"
    shim = _shim(tmp_path, "runuser", SHIM_RUNUSER.format(python=sys.executable))
    env = _entorno({"PATH": f"{shim}:{os.environ['PATH']}", "RECOGIDO": str(recogido)})
    r = _sh(of.GUION_POSTGRES, tmp, "base", "SELECT 1", entrada=b"CLAVE-NUEVA\n", env=env)
    assert r.returncode != 0
    assert tmp.read_bytes() == b"AJENO\n"


def test_postgres_el_temporal_se_crea_con_set_C_y_se_retiene_por_descriptor():
    lineas = of.GUION_POSTGRES.splitlines()
    i = next(k for k, l in enumerate(lineas) if l.strip() == 'exec 3> "$tmp" || exit 6')
    assert lineas[i - 1].strip() == "set -C" and lineas[i + 1].strip() == "set +C"
    resto = "\n".join(lineas[i + 1:])
    assert "chown postgres /proc/$$/fd/3" in resto and "chmod 400 /proc/$$/fd/3" in resto
    assert 'chown postgres "$tmp"' not in of.GUION_POSTGRES and 'chmod 400 "$tmp"' not in of.GUION_POSTGRES
    assert "cat > \"$tmp\"" not in of.GUION_POSTGRES
    assert "rm -f -- \"$tmp\"" in of.GUION_POSTGRES


def test_el_temporal_de_postgres_no_se_nombra_por_el_nombre_tras_crearlo():
    lineas = of.GUION_POSTGRES.splitlines()
    i = next(k for k, l in enumerate(lineas) if l.strip() == 'exec 3> "$tmp" || exit 6')
    for l in lineas[i + 1:]:
        resto = l.replace('rm -f -- "$tmp"', "").replace("rm -f -- \"$tmp\" 2>/dev/null", "")
        assert "$tmp" not in resto, f"el nombre del temporal aparece tras crearlo: {l.strip()}"
