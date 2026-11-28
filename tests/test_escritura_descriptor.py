"""Escritura por descriptor (revisión final de seguridad sobre main b6dbda9). Cada punto de la revisión tiene aquí
su prueba y su mutante en tests/mutantes.py:

  N1  carrera del temporal: un enlace que sustituye el nombre del temporal no recibe datos (prueba de carrera real)
  N2  la retención no parte nombres por saltos de línea ni borra lo que no es suyo
  N3  un contenido cortado no se instala: la huella del descriptor se compara antes del renombrado
  N4  un destino en un host (ct no numérico) va por lugar_nodo, y un destino malo es un fallo, no una excepción
  N5  env_ml exige una sola coincidencia, como env_linea
  N6  el temporal no es legible mientras se escribe, no queda con el secreto si el guion muere, y los restos viejos se borran
  N7  yaml_lista: el valor empieza por la clave, y YAML lo relee como la misma cadena
  N8  el registro del nodo no guarda la huella completa
  B9  SELLO no admite un salto final
"""
import hashlib
import os
import pathlib
import signal
import subprocess
import threading
import time

import pytest
import yaml

from orden_fakes import Banco
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.conectores.local import Local
from boveda.motor import datos as D
from boveda.motor import desplegador as Dp
from boveda.motor.escritores import escribir_resultado

SELLO = "20260101-010101"


def H(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _atacante(directorio, objetivo, parar, prefijos):
    """Hilo que sustituye por un enlace a `objetivo` cualquier temporal que aparezca EN CUANTO aparece: inotify
    (como el ataque del revisor), no un sondeo del directorio, que llega tarde a la ventana de microsegundos."""
    import ctypes
    import select
    import struct
    IN_CREATE = 0x100
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = libc.inotify_init()
    libc.inotify_add_watch(fd, directorio.encode(), IN_CREATE)
    try:
        while not parar.is_set():
            listos, _, _ = select.select([fd], [], [], 0.02)
            if not listos:
                continue
            buf = os.read(fd, 4096)
            i = 0
            while i < len(buf):
                _, _, _, ln = struct.unpack_from("iIII", buf, i)
                nombre = buf[i + 16:i + 16 + ln].rstrip(b"\0").decode()
                i += 16 + ln
                if nombre.startswith(prefijos):
                    p = os.path.join(directorio, nombre)
                    try:
                        os.unlink(p)
                        os.symlink(objetivo, p)
                    except OSError:
                        pass
    finally:
        os.close(fd)


# ── N1: la carrera ──────────────────────────────────────────────────────────

def test_n1_carrera_del_temporal_nunca_escribe_fuera(tmp_path):
    """Prueba de carrera de verdad: en cada escritura, un hilo sustituye los temporales por un enlace al fichero
    de fuera. El fichero de fuera no cambia nunca; el resultado es fallo, o éxito con el contenido en el destino."""
    d = tmp_path / "app"
    d.mkdir()
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    victima = fuera / "authorized_keys"
    ruta = d / "config.env"
    conector = Local()
    lugar = conector.lugar("1")
    for k in range(400):
        victima.write_bytes(b"INTACTO\n")
        for x in os.listdir(d):
            os.unlink(d / x)
        viejo = b"CLAVE=vieja\n"
        ruta.write_bytes(viejo)
        ruta.chmod(0o664)
        nuevo = b"CLAVE=nueva-%d\n" % k
        parar = threading.Event()
        # Las iteraciones pares atacan el temporal de la copia previa y las impares el de la escritura: si solo
        # se atacara la copia, el guion fallaría antes de llegar al temporal de escritura y ese camino no se probaría.
        prefijo = (".boveda-copia.",) if k % 2 == 0 else (".boveda-escritura.",)
        hilo = threading.Thread(target=_atacante, args=(str(d), str(victima), parar, prefijo), daemon=True)
        hilo.start()
        try:
            conector.escribir(lugar, str(ruta), nuevo, "-", H(viejo), SELLO)
            resultado = "ok"
        except op.OrdenRechazada:
            raise                                  # una ruta rechazada no prueba nada de la carrera
        except op.ErrorOrden:
            resultado = "fallo"
        finally:
            parar.set()
            hilo.join()
        assert victima.read_bytes() == b"INTACTO\n", f"iteración {k}: se escribió fuera del directorio"
        if resultado == "ok":
            assert ruta.is_file() and not ruta.is_symlink(), "el destino tiene que ser el fichero escrito"
            assert ruta.read_bytes() == nuevo


def _region_del_descriptor(guion, nombre, fd):
    """Las líneas entre la creación exclusiva del temporal (`exec N> "$nombre"`) y su `mv -T`, sin el propio mv."""
    lineas = guion.splitlines()
    i = next(k for k, l in enumerate(lineas) if l.strip().startswith(f'exec {fd}> "${nombre}"'))
    j = next(k for k in range(i + 1, len(lineas)) if lineas[k].strip().startswith(f'mv -T -- "${nombre}"'))
    return lineas[i + 1:j]


@pytest.mark.parametrize("nombre,fd", [("tmp", 3), ("tmpc", 4)])
def test_n1_estructura_el_temporal_solo_se_toca_por_descriptor(nombre, fd):
    """Prueba determinista de la carrera N1: entre la creación exclusiva del temporal y su renombrado, el nombre
    no aparece en ninguna orden salvo en la limpieza `rm -f -- "$nombre"` de los caminos de error. Todo lo demás
    (cat, chmod, chown, stat, sha256sum) va por /proc/$$/fd/N. Mata el mutante de escritura por nombre siempre,
    sin depender de que el atacante gane la carrera."""
    for l in _region_del_descriptor(of.GUION_ESCRIBIR, nombre, fd):
        resto = l.replace(f'rm -f -- "${nombre}"', "")
        assert f'"${nombre}"' not in resto and f"${nombre}" not in resto, \
            f"el temporal ${nombre} aparece por nombre en: {l.strip()}"


# ── N9 y N10: lo que se lee de $ruta sale del descriptor 5 ──────────────────

def test_n9_la_retencion_no_usa_shred():
    """shred sigue enlaces: entre la comprobación de que una copia no es enlace y el borrado, el dueño del
    directorio podría cambiarla por un enlace y root destruiría el fichero apuntado. El borrado es rm (no sigue
    enlaces) y la orden forzada no invoca shred en ningún guion (el temporal de postgres también se borra con rm)."""
    fuente = pathlib.Path(of.__file__).read_text()
    assert "shred" not in fuente


def test_n10_ruta_solo_se_usa_para_el_mv_y_la_comprobacion_de_inodo():
    """Tras `exec 5< "$ruta"`, el nombre $ruta solo aparece en: el renombrado final (mv -T), la comprobación de
    inodo (lectura sin seguir enlaces frente al descriptor) y los nombres de la copia (.bak-<sello>, que son
    nombres de directorio, no lecturas del secreto). La comprobación de inodo va justo después de abrir."""
    import re
    lineas = of.GUION_ESCRIBIR.splitlines()
    i = next(k for k, l in enumerate(lineas) if l.strip() == 'exec 5< "$ruta" || exit 7')
    cerca = "\n".join(lineas[i + 1:i + 3])
    assert "stat -L -c %d:%i /proc/$$/fd/5" in cerca and 'stat -c %d:%i -- "$ruta"' in cerca, \
        "tras abrir el descriptor, el inodo del nombre se compara con el del descriptor"
    permitidos = ['"$ruta".bak-', '$ruta.bak-', 'mv -T -- "$tmp" "$ruta"', '[ ! -L "$ruta" ]',
                  'stat -c %d:%i -- "$ruta"']
    for l in lineas[i + 1:]:
        resto = l
        for p in permitidos:
            resto = resto.replace(p, "")
        assert not re.search(r"\$\{?ruta\b", resto), f"$ruta se lee por nombre tras abrir fd 5: {l.strip()}"
    assert 'cat /proc/$$/fd/5 >&4' in of.GUION_ESCRIBIR
    assert 'orig=$(stat -L -c \'%a %u %g\' /proc/$$/fd/5)' in of.GUION_ESCRIBIR
    assert '[ "$(sha256sum /proc/$$/fd/5 | cut -c1-64)" = "$previo" ]' in of.GUION_ESCRIBIR


def test_n10_ruta_enlace_a_fichero_con_la_misma_huella_no_escribe(tmp_path):
    """Si $ruta es un enlace a un fichero cuya huella coincide con la previa, la escritura se rechaza y el fichero
    apuntado no cambia: el guion no sigue el enlace para leer la huella ni para escribir."""
    d = tmp_path / "app"
    d.mkdir()
    fuera = tmp_path / "fuera.env"
    fuera.write_bytes(b"CLAVE=vieja\n")
    ruta = d / "config.env"
    ruta.symlink_to(fuera)
    nuevo = b"CLAVE=nueva\n"
    r = subprocess.run(["sh", "-c", of.GUION_ESCRIBIR, "_", str(ruta), "-", H(b"CLAVE=vieja\n"), "-", SELLO,
                        H(nuevo)], input=nuevo, capture_output=True)
    assert r.returncode == 7, r.stderr
    assert fuera.read_bytes() == b"CLAVE=vieja\n"
    assert ruta.is_symlink()


# ── N3: la huella del descriptor antes del renombrado ───────────────────────

def test_n3_contenido_cortado_no_se_instala(tmp_path):
    ruta = tmp_path / "config.env"
    ruta.write_bytes(b"A=1\n")
    previo = H(b"A=1\n")
    huella_mala = H(b"otro contenido completo\n")          # el guion tiene que comparar con lo que escribió
    r = subprocess.run(["sh", "-c", of.GUION_ESCRIBIR, "_", str(ruta), "-", previo, "-", SELLO, huella_mala],
                       input=b"A=2\n", capture_output=True)
    assert r.returncode == of.COMPROBACION
    assert ruta.read_bytes() == b"A=1\n", "un contenido que no es el anunciado no se instala"


# ── N4: destino en un host ──────────────────────────────────────────────────

class _Host(Local):
    """Un conector cuyo lugar() de guest rechaza un nombre que no es un número, como el de producción."""

    def lugar(self, ct):
        if not str(ct).isdigit():
            raise D.ErrorDatos(f"guest inválido {ct!r}")
        return super().lugar(ct)


def test_n4_destino_en_un_host_va_por_lugar_nodo(tmp_path):
    f = tmp_path / "bot_token"
    f.write_text("viejo\n")
    r = escribir_resultado("nodo1", "fichero", str(f), "nuevo", conector=_Host())
    assert r.ok, r.motivo
    assert f.read_text() == "nuevo\n"


def test_n4_un_destino_invalido_es_un_fallo_no_una_excepcion(tmp_path):
    class _Roto(Local):
        def lugar(self, ct):
            raise D.ErrorDatos("sin topología")
    r = escribir_resultado("201", "fichero", str(tmp_path / "x"), "v", conector=_Roto())
    assert not r.ok and "destino no válido" in r.motivo


# ── N5: env_ml exige una sola coincidencia ──────────────────────────────────

def test_n5_env_ml_con_la_clave_repetida_se_niega(tmp_path):
    f = tmp_path / "jwt.env"
    original = 'CERT="viejo"\nOTRA=1\nCERT="viejo"\n'
    f.write_text(original)
    r = escribir_resultado("201", "env_ml", str(f), "nuevo", "CERT", conector=Local())
    assert not r.ok and "aparece 2 veces" in r.motivo
    assert f.read_text() == original


# ── N7: yaml_lista ──────────────────────────────────────────────────────────

def test_n7_yaml_lista_el_valor_tiene_que_empezar_por_la_clave(tmp_path):
    f = tmp_path / "lista.yml"
    original = "users:\n  - admin:viejo\n"
    f.write_text(original)
    r = escribir_resultado("201", "yaml_lista", str(f), "otro:valor", "admin", conector=Local())
    assert not r.ok and "empezar por admin:" in r.motivo
    assert f.read_text() == original


@pytest.mark.parametrize("valor", ["admin:pa ss #x", "admin:a\\b", "admin:@x", "admin:'comilla'"])
def test_n7_yaml_lista_yaml_relee_el_mismo_valor(tmp_path, valor):
    f = tmp_path / "lista.yml"
    f.write_text("users:\n  - admin:viejo\n")
    assert escribir_resultado("201", "yaml_lista", str(f), valor, "admin", conector=Local()).ok
    assert yaml.safe_load(f.read_text())["users"] == [valor]


# ── N8: el registro del nodo ────────────────────────────────────────────────

def test_n8_el_registro_del_nodo_no_guarda_la_huella_completa(tmp_path):
    banco = Banco(tmp_path)
    ruta = banco.p("opt/app/.env")
    huella = H(b"A=1\n")
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - {SELLO} {huella}", entrada=b"A=1\n")
    assert rc == 0, err
    registro = banco.registro_texto()
    assert huella not in registro, "la huella completa no va al registro"
    assert huella[:8] in registro, "se guardan los primeros caracteres"


# ── B9: el sello ────────────────────────────────────────────────────────────

def test_b9_el_sello_no_admite_un_salto_final():
    assert Dp.SELLO.match("20260101-010101")
    assert not Dp.SELLO.match("20260101-010101\n")


# ── N6: temporal legible, restos viejos y muerte del guion ─────────────────

def _temporales(d):
    return [x for x in os.listdir(d) if x.startswith((".boveda-escritura.", ".boveda-copia."))]


def test_n6_los_restos_viejos_de_temporales_se_borran(tmp_path):
    d = tmp_path / "app"
    d.mkdir()
    ruta = d / "config.env"
    ruta.write_bytes(b"A=1\n")
    (d / ".boveda-escritura.ABCDEFGH").write_bytes(b"SECRETO VIEJO\n")
    previo = H(b"A=1\n")
    r = subprocess.run(["sh", "-c", of.GUION_ESCRIBIR, "_", str(ruta), "-", previo, "-", SELLO,
                        H(b"A=2\n")], input=b"A=2\n", capture_output=True)
    assert r.returncode == 0, r.stderr
    assert not (d / ".boveda-escritura.ABCDEFGH").exists()
    assert _temporales(d) == [], "tras una escritura correcta no queda ningún temporal"


def test_n6_si_el_guion_muere_el_temporal_se_borra(tmp_path):
    d = tmp_path / "app"
    d.mkdir()
    ruta = d / "config.env"
    ruta.write_bytes(b"A=1\n")
    p = subprocess.Popen(["sh", "-c", of.GUION_ESCRIBIR, "_", str(ruta), "-", H(b"A=1\n"), "-", SELLO,
                          H(b"A=2\n")], stdin=subprocess.PIPE)
    try:
        espera = time.time() + 5
        while not any(x.startswith(".boveda-escritura.") for x in _temporales(d)) and time.time() < espera:
            time.sleep(0.01)
        assert any(x.startswith(".boveda-escritura.") for x in _temporales(d)), "el guion llegó a crear el temporal"
        p.send_signal(signal.SIGTERM)
        # La shell aplaza el trap hasta que termina el `cat` que está leyendo: se cierra la entrada, como
        # hace el cliente al terminar, y entonces el guion sale por el trap y borra el temporal.
        p.stdin.close()
        p.wait(timeout=5)
    finally:
        if p.poll() is None:
            p.kill()
    assert _temporales(d) == [], "el trap quita el temporal si el guion muere"
    assert ruta.read_bytes() == b"A=1\n"


def test_n6_el_temporal_es_0600_mientras_se_escribe(tmp_path):
    d = tmp_path / "app"
    d.mkdir()
    ruta = d / "config.env"
    ruta.write_bytes(b"A=1\n")
    ruta.chmod(0o644)
    p = subprocess.Popen(["sh", "-c", of.GUION_ESCRIBIR, "_", str(ruta), "0640", H(b"A=1\n"), "-", SELLO,
                          H(b"A=2\n")], stdin=subprocess.PIPE)
    try:
        espera = time.time() + 5
        while not any(x.startswith(".boveda-escritura.") for x in _temporales(d)) and time.time() < espera:
            time.sleep(0.01)
        temporal = [d / x for x in _temporales(d) if x.startswith(".boveda-escritura.")]
        assert temporal and oct(temporal[0].stat().st_mode & 0o777) == "0o600", \
            "el temporal no es legible por otros mientras se escribe"
        p.stdin.write(b"A=2\n")
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
    assert ruta.read_bytes() == b"A=2\n" and oct(ruta.stat().st_mode & 0o777) == "0o640"   # el modo pedido


# ── N2: la retención ────────────────────────────────────────────────────────

def test_n2_la_retencion_no_borra_nombres_con_salto_de_linea(tmp_path):
    """Un nombre con salto de línea que casa con el patrón del sello no se trata como dos nombres."""
    d = tmp_path / "app"
    d.mkdir()
    ruta = d / "config.env"
    ruta.write_bytes(b"K=1\n")
    extra = d / "config.env.bak-00000000-XX\nbin"  # ordenado el primero: el borrado por antigüedad lo alcanzaría
    extra.write_bytes(b"ajeno\n")
    contenido = b"K=1\n"
    conector = Local()
    lugar = conector.lugar("1")
    for i in range(4):
        nuevo = b"K=%d\n" % (i + 2)
        conector.escribir(lugar, str(ruta), nuevo, "-", H(contenido), f"2026010{i + 1}-000000")
        contenido = nuevo
    assert extra.read_bytes() == b"ajeno\n", "un nombre ajeno no se borra"


def test_b9_el_registro_no_admite_salto_final_ni_metacaracteres():
    from boveda.motor import registro as R
    assert R.VAR_OK.match("TOKEN") and R.RUTA_DESTINO_OK.match("/opt/app/.env")
    assert R.VAR_OK.match("TOKEN\n") is None and R.RUTA_DESTINO_OK.match("/opt/app/.env\n") is None
    assert R.VAR_OK.match("TOKEN'x") is None, "las comillas no son parte de una variable"
    assert R.RUTA_DESTINO_OK.match("/opt/$x") is None, "un $ no es parte de una ruta de destino"
