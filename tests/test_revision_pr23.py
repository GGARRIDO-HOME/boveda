"""Pruebas de la revisión independiente del PR #23 (commit 1ce8a83). Una sección por hallazgo; cada prueba tiene
su mutante en tests/mutantes.py.

  M1  escribir no sigue enlaces, la retención no toca lo que no es suyo, y el directorio tiene que ser de root
  M2  postgres_fila no cambia nada si la condición no casa con una sola fila, y no lee la etiqueta de psql
  M3  yaml: el valor se escribe entrecomillado cuando hace falta, el comentario se conserva, y YAML lo relee igual
  B1  php: el valor actual con \\' no rompe el fichero
  B2  env_linea: otros separadores de línea (\\x0b, \\x85…) no parten las líneas
  B3  una coincidencia única: sin comentarios, y ambigua = rechazada (yaml, postfix_sasl, php)
  B4  la huella del contenido se anuncia y se comprueba antes de escribir
  B5  «-» (formato parcial) se acepta aunque la lista fije el modo
  B6  la configuración del envoltorio la fija el argumento de command=, no el entorno
  B7  la conexión compartida no usa /tmp y comprueba la clave del nodo
  B8  el estado de contenedores del destino se valida antes de usarse
  B9  las validaciones con ^…$ no aceptan un salto final
  B10 el cerrojo solo lo suelta quien lo tomó (o un huérfano de 0 bytes)
"""
import pathlib
import stat
import subprocess
import sys

import pytest
import yaml

from orden_fakes import Banco, ENVOLTORIO
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import datos as D
from boveda.motor import entrega as E
from boveda.motor import localizar as L
from boveda.conectores.local import Local
from boveda.motor.escritores import escribir_resultado, formatos as F


SHA = "7d3f5e2c" * 8                       # una huella cualquiera de 64 hex
SELLO = "20260101-010101"


@pytest.fixture
def banco(tmp_path):
    return Banco(tmp_path)


def _ruta(banco, rel="opt/app/.env"):
    return pathlib.Path(banco.p(rel))


# ── M1: escribir no sigue enlaces ───────────────────────────────────────────













# ── M2: postgres_fila ───────────────────────────────────────────────────────

def test_m2_la_sentencia_no_cambia_nada_si_la_condicion_no_casa_con_una_fila():
    sql = of.sentencia_postgres("/dev/shm/.boveda-x", "public.paneles", "valor", "id=7")
    assert "AND (SELECT count(*) FROM public.paneles WHERE id = 7) = 1" in sql


def test_m2_psql_va_en_silencio_para_que_la_etiqueta_no_se_lea_como_respuesta(banco):
    huella = of.hashlib.sha256(b"tok\n").hexdigest()
    rc, out, err = banco.orden(f"postgres_fila 201 dashboard_v2 public.paneles valor id=7 {huella}",
                               entrada=b"tok\n")
    assert rc == 0, err
    llamadas = [a for n, *a in banco.ejecutado() if n == "runuser"]
    assert llamadas and "-q" in llamadas[0], "psql se llama sin -q: imprimiría la etiqueta UPDATE 1"


def test_m2_con_la_etiqueta_del_psql_real_la_respuesta_es_ambigua():
    """Si psql imprime «UPDATE 1» tras la huella, la respuesta tiene dos palabras: se rechaza, no se da por buena."""
    contenido = b"tok"
    salida = of.hashlib.sha256(contenido).hexdigest().encode() + b"\nUPDATE 1\n"
    with pytest.raises(of.Parada) as e:
        of.traducir("postgres_fila", 0, salida, contenido)
    assert e.value.codigo == of.COMPROBACION


def test_m2_consulta_de_estado_devuelve_filas_y_longitud_sin_valor(banco):
    banco.fijar(pg_estado="2|9")
    rc, out, err = banco.orden("postgres_estado 201 dashboard_v2 public.paneles valor id=7")
    assert rc == 0, err
    assert out.strip() == b"2|9"


# ── B4: la huella del contenido ─────────────────────────────────────────────

def test_b4_un_contenido_que_no_es_el_anunciado_no_se_escribe(banco):
    ruta = _ruta(banco)
    rc, _, _ = banco.orden(f"escribir 201 {ruta} 0600 nuevo - {SELLO} {SHA}", entrada=b"A=1\n")
    assert rc == of.RECHAZO and not ruta.exists()


def test_b4_postgres_tampoco_escribe_si_el_contenido_no_es_el_anunciado(banco):
    rc, _, _ = banco.orden(f"postgres_fila 201 dashboard_v2 public.paneles valor id=7 {SHA}", entrada=b"tok\n")
    assert rc == of.RECHAZO and banco.ejecutado() == []


# ── B5: «-» acepta el modo de la lista (el de formatos parciales) ──────────

def test_b5_menos_se_acepta_aunque_la_lista_fije_0600(banco):
    ruta = _ruta(banco)
    rc, _, err = banco.orden(f"escribir 201 {ruta} - nuevo - {SELLO}", entrada=b"A=1\n")
    assert rc == 0, err


# ── B6: la configuración la fija el argumento, no el entorno ───────────────

def test_b6_el_entorno_no_cambia_la_configuracion(tmp_path):
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"version": 1}')
    cfg.chmod(0o644)
    env = {"SSH_ORIGINAL_COMMAND": "en_fallo 201", "BOVEDA_ORDEN_CONFIG": str(cfg)}
    r = subprocess.run([sys.executable, str(ENVOLTORIO)], env=env, capture_output=True)
    assert r.returncode == of.CONFIG_MALA, "BOVEDA_ORDEN_CONFIG del entorno no debe usarse"


# ── B7: la conexión compartida ──────────────────────────────────────────────

def test_b7_la_conexion_compartida_no_va_a_tmp_y_comprueba_la_clave():
    from boveda.conectores import proxmox
    opciones = " ".join(proxmox.OPCIONES_DESPLEGADOR)
    assert "/tmp" not in opciones
    assert "StrictHostKeyChecking=yes" in opciones and "accept-new" not in opciones


# ── B8: el estado de contenedores se valida ─────────────────────────────────

class _Bytes(op.Operaciones):
    """Un destino que responde lo que se le diga a `contenedores`."""

    def __init__(self, salida):
        self.salida = salida

    def lugar(self, ct):
        return op.Lugar("nodo1", str(ct))

    def _correr(self, lugar, opn, args, entrada, tope):
        return self.salida


@pytest.mark.parametrize("salida", [
    b"DOCKER\napp;x\tUp\n--REINICIOS--\n",                  # nombre con un carácter no permitido
    b"DOCKER\napp\tUp \x1b[31mred\n--REINICIOS--\n",        # un escape de terminal en el estado
    b"DOCKER\napp\tUp\n--REINICIOS--\n/ap p 1\n",           # nombre de reinicios no válido
], ids=["nombre", "escape", "reinicios"])
def test_b8_estado_de_contenedores_hostil_no_se_acepta(salida):
    with pytest.raises(op.ComprobacionFallida):
        _Bytes(salida).contenedores(op.Lugar("nodo1", "201"))


# ── B9: validaciones con ^…$ ────────────────────────────────────────────────

def test_b9_un_guest_con_salto_final_no_es_valido(tmp_path):
    with pytest.raises(D.ErrorDatos):
        D._guest("118\n", "destino")
    assert E.CT_OK.match("118\n") is None
    assert L.CT_OK.match("118\n") is None
    assert E.MODO_OK.match("0600\n") is None


# ── B10: cerrojo_soltar solo de quien lo tomó ───────────────────────────────

def test_b10_soltar_el_cerrojo_de_otro_se_rechaza_y_el_de_quien_lo_toma_se_suelta(banco):
    ruta = pathlib.Path(banco.p("run/cerrojo"))
    ruta.parent.mkdir(exist_ok=True)
    banco.cfg["cerrojo"] = str(ruta)
    banco.escribir_config()
    banco.orden("cerrojo_tomar nodo 1@x:1")
    rc, _, _ = banco.orden("cerrojo_soltar nodo 2@y:2")
    assert rc == of.OCUPADO and ruta.exists()
    rc, _, _ = banco.orden("cerrojo_soltar nodo 1@x:1")
    assert rc == 0 and not ruta.exists()


def test_b10_un_cerrojo_huerfano_de_cero_bytes_se_suelta(banco):
    ruta = pathlib.Path(banco.p("run/cerrojo"))
    ruta.parent.mkdir(exist_ok=True)
    banco.cfg["cerrojo"] = str(ruta)
    banco.escribir_config()
    ruta.write_bytes(b"")
    rc, _, _ = banco.orden("cerrojo_soltar nodo 9@z:9")
    assert rc == 0 and not ruta.exists()


# ── M3: yaml ────────────────────────────────────────────────────────────────

VALORES_YAML = [" #x", "@a", "a: b", "true", "123", "null", "it's", 'say "hi"', "x # y", "%p", "*a", "[1]",
                "{a}", "!tag", "- x", "2026-01-01", "a'b\"c"]


@pytest.mark.parametrize("valor", VALORES_YAML, ids=lambda v: repr(v)[:20])
def test_m3_yaml_el_valor_se_relee_como_se_escribio_y_el_comentario_se_conserva(tmp_path, valor):
    f = tmp_path / "conf.yaml"
    f.write_text("cfg:\n  clave: viejo   # comentario de la clave\n  otra: 1\n")
    r = escribir_resultado("201", "yaml", str(f), valor, "clave", conector=Local())
    assert r.ok, r.motivo
    leido = yaml.safe_load(f.read_text())
    assert leido["cfg"]["clave"] == valor, "YAML tiene que leer la misma cadena"
    assert "# comentario de la clave" in f.read_text(), "el comentario de la línea se conserva"


def test_m3_yaml_conserva_las_comillas_que_habia(tmp_path):
    f = tmp_path / "conf.yaml"
    f.write_text('k: "viejo"\n')
    assert escribir_resultado("201", "yaml", str(f), "nuevo x", "k", conector=Local()).ok
    assert f.read_text() == 'k: "nuevo x"\n'


def test_m3_yaml_con_comillas_simples_duplica_la_comilla(tmp_path):
    f = tmp_path / "conf.yaml"
    f.write_text("k: 'viejo'\n")
    assert escribir_resultado("201", "yaml", str(f), "it's", "k", conector=Local()).ok
    assert f.read_text() == "k: 'it''s'\n"


def test_m3_valor_que_yaml_no_puede_leer_igual_se_rechaza(tmp_path):
    f = tmp_path / "conf.yaml"
    original = "k: viejo\n"
    f.write_text(original)
    r = escribir_resultado("201", "yaml", str(f), "a\nb", "k", conector=Local())
    assert not r.ok and f.read_text() == original


# ── B1: php con \' en el valor actual ───────────────────────────────────────

def test_b1_php_con_comilla_escapada_en_el_valor_actual(tmp_path):
    f = tmp_path / "config.php"
    f.write_text("<?php\n'dbpass' => 'a\\'b',\n")
    assert escribir_resultado("201", "php", str(f), "Nu3va", "dbpass", conector=Local()).ok
    assert f.read_text() == "<?php\n'dbpass' => 'Nu3va',\n"


# ── B2: separadores de línea que no son salto ───────────────────────────────

def test_b2_env_linea_no_parte_las_lineas_por_otros_separadores(tmp_path):
    f = tmp_path / "app.env"
    original = "A=1\x0bX\u2028Y\x1cZ\x85W\nTOKEN=viejo\nB=2\n"          # separadores que splitlines trata como salto
    f.write_bytes(original.encode("utf-8"))
    assert escribir_resultado("201", "env_linea", str(f), "TOKEN=nuevo", "TOKEN", conector=Local()).ok
    assert f.read_bytes() == original.replace("TOKEN=viejo", "TOKEN=nuevo").encode("utf-8")


# ── B3: una coincidencia única y sin comentarios ────────────────────────────

def test_b3_yaml_sin_seccion_con_la_clave_repetida_se_niega(tmp_path):
    f = tmp_path / "pve.yml"
    original = "a:\n  token: 1\nb:\n  token: 2\n"
    f.write_text(original)
    r = escribir_resultado("201", "yaml", str(f), "x", "token", conector=Local())
    assert not r.ok and "aparece 2 veces" in r.motivo and f.read_text() == original


def test_b3_yaml_ignora_la_clave_comentada(tmp_path):
    f = tmp_path / "conf.yaml"
    f.write_text("# token: viejo\ntoken: real\n")
    assert escribir_resultado("201", "yaml", str(f), "nuevo", "token", conector=Local()).ok
    assert f.read_text() == "# token: viejo\ntoken: nuevo\n"


def test_b3_postfix_sasl_ignora_una_linea_comentada(tmp_path):
    f = tmp_path / "sasl_passwd"
    f.write_text("# relay:x y\n[smtp.ejemplo]:587 usuario:vieja\n")
    texto = F.aplicar("postfix_sasl", f.read_text(), None, None, "nueva")
    assert texto == "# relay:x y\n[smtp.ejemplo]:587 usuario:nueva\n"


def test_b3_php_ignora_la_asignacion_comentada_y_exige_una(tmp_path):
    texto = "<?php\n// 'dbpass' => 'x',\n'dbpass' => 'real',\n"
    nuevo = F.aplicar("php", texto, "dbpass", None, "Nu3va")
    assert nuevo == "<?php\n// 'dbpass' => 'x',\n'dbpass' => 'Nu3va',\n"
    with pytest.raises(F.Rechazado):
        F.aplicar("php", "'dbpass' => 'a',\n'dbpass' => 'b',\n", "dbpass", None, "Nu3va")


# ── B10 en el desplegador: no suelta el cerrojo de otro ─────────────────────

def test_b10_el_desplegador_no_suelta_el_cerrojo_de_otro(monkeypatch):
    from boveda.motor import desplegador as Dp
    from dobles import Destino
    d = Dp.Desplegador.__new__(Dp.Desplegador)
    d.c = Destino()
    d.c.cerrojo = "1@otro:1"
    d.nodo = "nodo1"
    d.quien = "2@yo:2"
    d.soltar_lock()
    assert d.c.cerrojo == "1@otro:1"


# ── permisos de los ficheros que escribe (un fichero no salta a root) ───────





_TOPO = D.Topologia(nodo_por_defecto="nodo1", nodos={}, vms=frozenset(), hosts=frozenset())






def test_b10_el_desplegador_suelta_su_propio_cerrojo():
    """Positivo: el cerrojo de quien lo tomó se suelta con su propio «quien» (una prueba que solo mira que
    el de otro no se toca no ve un soltar que no hace nada)."""
    from boveda.motor import desplegador as Dp
    from dobles import Destino
    d = Dp.Desplegador.__new__(Dp.Desplegador)
    d.c = Destino()
    d.c.cerrojo = "2@yo:2"
    d.nodo = "nodo1"
    d.quien = "2@yo:2"
    d.soltar_lock()
    assert d.c.cerrojo is None

# ── M1: escritura por renombrado (sin seguir enlaces, sin depender de que el directorio sea de root) ──

def _anunciar(contenido: bytes) -> str:
    return of.hashlib.sha256(contenido).hexdigest()


def test_m1_enlace_plantado_en_el_destino_no_recibe_la_escritura(banco):
    """El destino es un enlace a un fichero ajeno: se rechaza (el inodo del nombre no es el leído por el
    descriptor). El fichero ajeno no cambia y el enlace queda como estaba."""
    ruta = _ruta(banco)
    victima = pathlib.Path(banco.p("root/secrets/victima"))
    victima.write_bytes(b"NO TOCAR\n")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.symlink_to(victima)
    previo = _anunciar(b"NO TOCAR\n")                      # lo que se leyó al otro lado del enlace
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {previo} - {SELLO} {_anunciar(b'A=1' + bytes([10]))}",
                             entrada=b"A=1\n")
    assert rc == 7, err
    assert victima.read_bytes() == b"NO TOCAR\n", "la escritura no pasa por el enlace"
    assert ruta.is_symlink()


def test_m1_enlace_plantado_con_el_nombre_de_la_copia_se_sustituye(banco):
    ruta = _ruta(banco)
    ruta.write_bytes(b"V0\n")
    victima = pathlib.Path(banco.p("root/secrets/victima"))
    victima.write_bytes(b"NO TOCAR\n")
    pathlib.Path(f"{ruta}.bak-{SELLO}").symlink_to(victima)
    previo = _anunciar(b"V0\n")
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {previo} - {SELLO} {_anunciar(b'V1' + bytes([10]))}",
                             entrada=b"V1\n")
    assert rc == 0, err
    assert victima.read_bytes() == b"NO TOCAR\n"
    copia = pathlib.Path(f"{ruta}.bak-{SELLO}")
    assert not copia.is_symlink() and copia.read_bytes() == b"V0\n"


def test_m1_enlace_plantado_entre_las_copias_viejas_no_se_sigue(banco):
    ruta = _ruta(banco)
    ruta.write_bytes(b"V0\n")
    victima = pathlib.Path(banco.p("root/secrets/victima"))
    victima.write_bytes(b"NO TOCAR\n")
    viejo = pathlib.Path(f"{ruta}.bak-20250101-000000")
    viejo.symlink_to(victima)
    contenido = b"V0\n"
    for i in range(4):
        nuevo = f"V{i + 1}\n".encode()
        rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {_anunciar(contenido)} - 2026010{i + 1}-000000 "
                                 f"{_anunciar(nuevo)}", entrada=nuevo)
        assert rc == 0, err
        contenido = nuevo
    assert victima.read_bytes() == b"NO TOCAR\n", "la retención no pone a cero el destino de un enlace"
    assert not viejo.is_symlink(), "un enlace de la retención se quita, no se sigue"


def test_m1_directorio_con_escritura_de_grupo_tambien_funciona(banco):
    """Un directorio 775 (escribible por el grupo) ya no se niega: el renombrado no depende de quién es."""
    ruta = _ruta(banco)
    ruta.parent.chmod(0o775)
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - {SELLO} {_anunciar(b'A=1' + bytes([10]))}",
                             entrada=b"A=1\n")
    assert rc == 0, err
    assert ruta.read_bytes() == b"A=1\n" and stat.S_IMODE(ruta.stat().st_mode) == 0o600


def test_m1_el_inodo_cambia_y_queda_declarado(banco):
    """El renombrado cambia el inodo: un fichero montado suelto en un contenedor ve el viejo hasta recrear."""
    ruta = _ruta(banco)
    ruta.write_bytes(b"V0\n")
    antes = ruta.stat().st_ino
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {_anunciar(b'V0' + bytes([10]))} - {SELLO} "
                             f"{_anunciar(b'V1' + bytes([10]))}", entrada=b"V1\n")
    assert rc == 0, err
    assert ruta.stat().st_ino != antes, "el renombrado da un inodo nuevo (declarado en ORDEN-FORZADA.md)"


def test_m1_contenido_y_modo_quedan_como_se_pidieron(banco):
    ruta = pathlib.Path(banco.p("opt/app/cert.pem"))           # en la lista con modo 0640
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0640 nuevo - {SELLO} {_anunciar(b'K=v' + bytes([10]))}",
                             entrada=b"K=v\n")
    assert rc == 0, err
    assert ruta.read_bytes() == b"K=v\n" and stat.S_IMODE(ruta.stat().st_mode) == 0o640


def test_m1_el_envoltorio_no_lee_la_variable_del_taller():
    """Estructural: el código que se instala en los nodos no menciona ningún interruptor del taller."""
    assert "BOVEDA_TALLER" not in ENVOLTORIO.read_text()


def test_m1_temporal_predecible_plantado_no_recibe_la_escritura(banco):
    """Directorio escribible por otros (775): un enlace plantado en el nombre del temporal, si fuera predecible,
    haría que el `cat` escribiera fuera. El temporal es de mktemp (nombre aleatorio y exclusivo)."""
    ruta = _ruta(banco)
    ruta.parent.chmod(0o775)
    victima = pathlib.Path(banco.p("root/secrets/victima"))
    victima.write_bytes(b"NO TOCAR\n")
    (ruta.parent / ".boveda-escritura").symlink_to(victima)
    rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - {SELLO} {_anunciar(b'A=1' + bytes([10]))}",
                             entrada=b"A=1\n")
    assert rc == 0, err
    assert victima.read_bytes() == b"NO TOCAR\n"
    assert ruta.read_bytes() == b"A=1\n"


def test_m1_la_retencion_no_borra_copias_que_no_son_del_sello(banco):
    ruta = _ruta(banco)
    ruta.write_bytes(b"V0\n")
    manual = pathlib.Path(f"{ruta}.bak-0manual")  # ordenado el primero: el borrado por antigüedad lo alcanzaría
    manual.write_bytes(b"copia del operador\n")
    contenido = b"V0\n"
    for i in range(4):
        nuevo = f"V{i + 1}\n".encode()
        rc, _, err = banco.orden(f"escribir 201 {ruta} 0600 {_anunciar(contenido)} - 2026010{i + 1}-000000 "
                                 f"{_anunciar(nuevo)}", entrada=nuevo)
        assert rc == 0, err
        contenido = nuevo
    assert manual.read_bytes() == b"copia del operador\n"
