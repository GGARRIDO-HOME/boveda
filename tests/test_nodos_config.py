"""Fase E (0.3.0): el lado de la bóveda. Series, generación, firma y clave de firma cifrada.

Todo con claves de prueba (age y ssh-keygen reales) en directorios temporales. Ningún nodo real.
La prueba de punta a punta firma con boveda.nodos_config y acepta con el verbo del nodo (en proceso).
"""
import io
import json
import pathlib
import subprocess

import pyrage
import pytest

from boveda import nodos_config as N
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import datos as D
from test_operaciones import BOVEDA_YAML, MAPA


def ssh_clave(directorio: pathlib.Path, nombre: str) -> pathlib.Path:
    ruta = directorio / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(ruta)], check=True)
    return ruta


def _pendiente(estado: pathlib.Path, datos: bytes) -> None:
    """La clave pendiente como la deja el arranque: privada, 0600."""
    ruta = estado / N.CLAVE_PENDIENTE
    ruta.write_bytes(datos)
    ruta.chmod(0o600)


def identidades(directorio: pathlib.Path):
    """(identidad humana con su secreto en bytearray, su pública, la de rescate)."""
    humano = pyrage.x25519.Identity.generate()
    rescate = pyrage.x25519.Identity.generate()
    return bytearray((str(humano) + "\n").encode()), str(humano.to_public()), rescate


@pytest.fixture
def estado(tmp_path):
    e = tmp_path / "estado"
    e.mkdir()
    return e


@pytest.fixture
def datos(tmp_path):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(MAPA)
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    return D.Datos.desde(tmp_path)


# ── series ──────────────────────────────────────────────────────────────────────────────────────────

def test_la_serie_crece_aunque_el_reloj_vaya_hacia_atras(estado):
    a = N.serie_siguiente(estado, "nodo1", ahora_ms=1_000)
    b = N.serie_siguiente(estado, "nodo1", ahora_ms=500)        # el reloj retrocede
    c = N.serie_siguiente(estado, "nodo1", ahora_ms=2_000)
    assert a < b < c
    assert N.serie_siguiente(estado, "nodo2", ahora_ms=1_000) == 1_000, "cada nodo lleva su serie"


def test_solo_mostrar_no_avanza_la_serie(estado):
    N.serie_siguiente(estado, "nodo1", ahora_ms=10, guardar=False)
    assert not (estado / N.SERIES).exists()


# ── generación ──────────────────────────────────────────────────────────────────────────────────────

def test_la_configuracion_generada_lleva_serie_y_se_puede_cargar(datos):
    texto = N.generar(datos, "nodo1", 77)
    c = json.loads(texto)
    assert c["version"] == 1 and c["serie"] == 77
    of.validar_configuracion(c)
    assert set(c["cts"]) == {"118", "128"}, "la misma configuración que hoy, con la serie"


def test_generar_se_niega_si_hay_destinos_que_la_orden_no_cubre(datos, monkeypatch):
    monkeypatch.setattr(op, "configuracion_nodo",
                        lambda d, n: (_ for _ in ()).throw(op.NoCubierto("destino sin cubrir")))
    with pytest.raises(op.NoCubierto):
        N.generar(datos, "nodo1", 1)


# ── la clave de firma ───────────────────────────────────────────────────────────────────────────────

def test_firmar_sin_identidad_no_firma(estado, tmp_path):
    ssh_clave(tmp_path, "p")
    _pendiente(estado, (tmp_path / "p").read_bytes())
    humano, publica, rescate = identidades(tmp_path)
    N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    with pytest.raises(N.ErrorNodos, match="bloqueada"):
        N.firmar(b"{}", None, estado / N.CLAVE_AGE)


def test_firmar_con_identidad_que_no_abre_la_clave_falla(estado, tmp_path):
    ssh_clave(tmp_path, "p")
    _pendiente(estado, (tmp_path / "p").read_bytes())
    humano, publica, rescate = identidades(tmp_path)
    N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    ajena, _, _ = identidades(tmp_path)
    with pytest.raises(N.ErrorNodos, match="no se pudo abrir"):
        N.firmar(b"{}", ajena, estado / N.CLAVE_AGE)


def test_firmar_solo_en_tmpfs(estado, tmp_path):
    """Si el directorio temporal no es tmpfs, no se firma: la clave no cae a disco."""
    ssh_clave(tmp_path, "p")
    _pendiente(estado, (tmp_path / "p").read_bytes())
    humano, publica, rescate = identidades(tmp_path)
    N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    with pytest.raises(N.ErrorNodos, match="no es tmpfs"):
        N.firmar(b"{}", humano, estado / N.CLAVE_AGE, base_tmp=str(tmp_path))


def test_la_pendiente_abierta_no_se_cifra(estado, tmp_path):
    ssh_clave(tmp_path, "p")
    (estado / N.CLAVE_PENDIENTE).write_bytes((tmp_path / "p").read_bytes())
    (estado / N.CLAVE_PENDIENTE).chmod(0o644)
    _, publica, rescate = identidades(tmp_path)
    with pytest.raises(N.ErrorNodos, match="0600"):
        N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])


def test_cifrar_exige_dos_destinatarios_distintos(estado, tmp_path):
    ssh_clave(tmp_path, "p")
    _pendiente(estado, (tmp_path / "p").read_bytes())
    _, publica, _ = identidades(tmp_path)
    with pytest.raises(N.ErrorNodos, match="dos destinatarios"):
        N.cifrar_clave_pendiente(estado, [publica, publica])
    assert (estado / N.CLAVE_PENDIENTE).exists(), "si no se puede cifrar, la pendiente se queda"


def test_cifrar_no_pisa_una_clave_ya_cifrada(estado, tmp_path):
    ssh_clave(tmp_path, "p")
    _pendiente(estado, (tmp_path / "p").read_bytes())
    _, publica, rescate = identidades(tmp_path)
    (estado / N.CLAVE_AGE).write_bytes(b"ya estaba")
    with pytest.raises(N.ErrorNodos, match="no se pisa"):
        N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    assert (estado / N.CLAVE_AGE).read_bytes() == b"ya estaba"


def test_la_clave_no_queda_en_claro_tras_cifrar(estado, tmp_path):
    clave = ssh_clave(tmp_path, "p")
    cuerpo = clave.read_text().splitlines()[1]          # la línea base64 de la clave privada
    _pendiente(estado, clave.read_bytes())
    _, publica, rescate = identidades(tmp_path)
    publica_ssh = N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    assert publica_ssh.startswith("ssh-ed25519 ")
    assert not (estado / N.CLAVE_PENDIENTE).exists(), "la pendiente se borra"
    for ruta in estado.rglob("*"):
        if ruta.is_file():
            assert cuerpo.encode() not in ruta.read_bytes(), f"la clave en claro aparece en {ruta.name}"
    assert (estado / N.CLAVE_PUB).read_text().strip() == publica_ssh


def test_la_clave_cifrada_abre_con_la_identidad_y_con_la_de_rescate(estado, tmp_path):
    clave = ssh_clave(tmp_path, "p")
    _pendiente(estado, clave.read_bytes())
    humano, publica, rescate = identidades(tmp_path)
    N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    cifrada = (estado / N.CLAVE_AGE).read_bytes()
    assert b"OPENSSH PRIVATE KEY" not in cifrada
    assert pyrage.decrypt(cifrada, [pyrage.x25519.Identity.from_str(bytes(humano).decode().strip())]) == clave.read_bytes()
    assert pyrage.decrypt(cifrada, [rescate]) == clave.read_bytes()


# ── punta a punta: la bóveda firma y el nodo acepta ─────────────────────────────────────────────────

def test_punta_a_punta_la_boveda_firma_y_el_nodo_acepta(estado, tmp_path, datos):
    """Lo que hace la fase B (la clave pendiente), el instalador del nodo con su pública, y `firmar_y_enviar`
    hasta el verbo del nodo: la firma de la bóveda es la que el nodo acepta, y una configuración fuera de límites
    no pasa aunque la firme la bóveda."""
    clave = ssh_clave(tmp_path, "firma")
    _pendiente(estado, clave.read_bytes())
    humano, publica_humano, rescate = identidades(tmp_path)
    publica_firma = N.cifrar_clave_pendiente(estado, [publica_humano, str(rescate.to_public())])

    raiz = tmp_path / "nodo"
    raiz.mkdir()
    (tmp_path / "r").mkdir()
    pub_boveda = ssh_clave(tmp_path, "boveda")
    pub_firma_fichero = tmp_path / "firma.pub"
    pub_firma_fichero.write_text(publica_firma + "\n")
    assert IN.main(["--raiz", str(raiz), "--clave-pub", str(pub_boveda.with_suffix(".pub")),
                    "--firmante-pub", str(pub_firma_fichero), "--ip-boveda", "192.0.2.10", "--ct", "201",
                    "--raices", str(tmp_path / "r"), "--raices-nodo", str(tmp_path / "r"), "--nodo", "nodo-a"]) == 0
    cfg = raiz / "etc/boveda/orden-forzada.json"
    cfg.write_text(json.dumps({"version": 1, "serie": 0, "nodo": "nodo-a", "registro": str(tmp_path / "r" / "reg.log"),
                               "cts": {}, "nodo_ficheros": {}}))

    def contenido(ct: str):
        return (json.dumps({"version": 1, "serie": 5, "nodo": "nodo-a", "registro": str(tmp_path / "r" / "reg.log"),
                            "cts": {ct: {"ficheros": {str(tmp_path / "r" / "app" / ".env"): "0600"},
                                         "directorios_compose": [], "unidades": [], "contenedores": {},
                                         "postgres": {}}}, "nodo_ficheros": {}}, sort_keys=True) + "\n").encode()

    def enviar(texto: bytes):
        firma = N.firmar(texto, humano, estado / N.CLAVE_AGE, base_tmp="/dev/shm")
        out, err = io.BytesIO(), io.StringIO()
        rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": "configurar nodo"},
                     stdin=io.BytesIO(N.envolver(texto, firma)), stdout=out, stderr=err, argv=[str(cfg)])
        return rc, out.getvalue().decode(), err.getvalue()

    rc, salida, err = enviar(contenido("201"))
    assert rc == of.OK, err
    assert salida.startswith("serie 5 huella ")
    assert json.loads(cfg.read_text())["serie"] == 5

    rc, _, err = enviar(contenido("999"))
    assert rc == of.CONFIG_MALA, "la firma es buena, pero el CT no cabe en los límites"
    assert json.loads(cfg.read_text())["serie"] == 5


def test_el_transporte_ssh_manda_el_verbo_y_lee_la_confirmacion(estado, tmp_path, datos):
    """`Orden.configurar_nodo` por un `ssh` falso que ejecuta el programa del nodo en local con la orden
    original: comprueba la forma de la orden, el envío por stdin y la lectura de la confirmación."""
    clave = ssh_clave(tmp_path, "firma")
    _pendiente(estado, clave.read_bytes())
    humano, publica_humano, rescate = identidades(tmp_path)
    publica_firma = N.cifrar_clave_pendiente(estado, [publica_humano, str(rescate.to_public())])
    raiz = tmp_path / "nodo"
    (tmp_path / "r").mkdir()
    pub_boveda = ssh_clave(tmp_path, "boveda")
    (tmp_path / "firma.pub").write_text(publica_firma + "\n")
    assert IN.main(["--raiz", str(raiz), "--clave-pub", str(pub_boveda.with_suffix(".pub")),
                    "--firmante-pub", str(tmp_path / "firma.pub"), "--ip-boveda", "192.0.2.10", "--ct", "201",
                    "--raices", str(tmp_path / "r"), "--raices-nodo", str(tmp_path / "r"), "--nodo", "nodo-a"]) == 0
    cfg = raiz / "etc/boveda/orden-forzada.json"
    cfg.write_text(json.dumps({"version": 1, "serie": 0, "nodo": "nodo-a", "registro": str(tmp_path / "r" / "reg.log"),
                               "cts": {}, "nodo_ficheros": {}}))
    falso = tmp_path / "ssh-falso"
    falso.write_text(f'#!/bin/sh\nfor ultimo; do :; done\n'
                     f'SSH_ORIGINAL_COMMAND="$ultimo" exec "{__import__("sys").executable}" -I "{of.__file__}" "{cfg}"\n')
    falso.chmod(0o755)
    contenido = (json.dumps({"version": 1, "serie": 6, "nodo": "nodo-a", "registro": str(tmp_path / "r" / "reg.log"),
                             "cts": {"201": {"ficheros": {str(tmp_path / "r" / "app" / ".env"): "0600"},
                                             "directorios_compose": [], "unidades": [], "contenedores": {},
                                             "postgres": {}}}, "nodo_ficheros": {}}, sort_keys=True) + "\n").encode()
    conexion = op.Conexion(host="nodo-de-prueba", clave=tmp_path / "no-se-usa",
                           known_hosts=tmp_path / "no-se-usa", ssh=str(falso))
    confirmacion = N.firmar_y_enviar(estado, "n", contenido, humano, conexion)
    assert confirmacion == f"serie 6 huella {of.hashlib.sha256(contenido).hexdigest()[:16]}"
    assert json.loads(cfg.read_text())["serie"] == 6


def test_una_confirmacion_que_no_es_la_del_nodo_se_rechaza(tmp_path):
    """Un nodo (o un ssh) que contesta cualquier cosa no es una confirmación: el cliente no la da por buena."""
    falso = tmp_path / "ssh-basura"
    falso.write_text("#!/bin/sh\necho 'todo bien, no sé qué pasa'\n")
    falso.chmod(0o755)
    conexion = op.Conexion(host="x", clave=tmp_path / "k", known_hosts=tmp_path / "kh", ssh=str(falso))
    with pytest.raises(op.ComprobacionFallida):
        op.Orden({"n": conexion}, topologia=None).configurar_nodo("n", b'{"contenido": "{}", "firma": "x"}')


# ── rotación de la clave de firma (ROTACION §2.2, pasos 1 a 3 y 7 en una orden: `boveda nodos rotar-firma`) ──────

def _con_clave_activa(estado, tmp_path):
    """Una clave de firma cifrada como la deja el asistente. -> (identidad humana, pública, rescate, pública ssh)."""
    ssh_clave(tmp_path, "vieja")
    _pendiente(estado, (tmp_path / "vieja").read_bytes())
    humano, publica, rescate = identidades(tmp_path)
    publica_ssh = N.cifrar_clave_pendiente(estado, [publica, str(rescate.to_public())])
    return humano, publica, rescate, publica_ssh


def _destinos(humano, publica, rescate):
    return [publica, str(rescate.to_public())]


def _inst(publica, rescate):
    """Las claves age de la instalación (identidad y rescate), como las da `claves_de_la_instalacion`."""
    return frozenset({publica, str(rescate.to_public())})


@pytest.fixture
def shm(tmp_path, monkeypatch):
    """Un «tmpfs» de juguete: el directorio de la prueba, aceptado como tmpfs por la comprobación."""
    d = tmp_path / "shm"
    d.mkdir()
    monkeypatch.setattr(N, "_en_tmpfs", lambda base: True)
    return d


def test_rotar_deja_una_clave_nueva_que_abre_con_identidad_y_rescate(estado, tmp_path, shm):
    humano, publica, rescate, publica_vieja = _con_clave_activa(estado, tmp_path)
    cifrada_vieja = (estado / N.CLAVE_AGE).read_bytes()
    nueva = N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="prueba")
    assert nueva.startswith("ssh-ed25519 ") and nueva != publica_vieja
    cifrada = (estado / N.CLAVE_AGE).read_bytes()
    assert cifrada != cifrada_vieja
    clave_nueva = pyrage.decrypt(cifrada, [pyrage.x25519.Identity.from_str(bytes(humano).decode().strip())])
    assert pyrage.decrypt(cifrada, [rescate]) == clave_nueva
    pub = subprocess.run(["ssh-keygen", "-y", "-f", "/dev/stdin"], input=clave_nueva, capture_output=True,
                         check=True).stdout.decode().strip()
    assert pub == nueva, "la pública que imprime la orden es la de la clave nueva"
    assert (estado / N.CLAVE_PUB).read_text().strip() == nueva


def test_la_vieja_queda_archivada_cifrada_y_sin_cambios(estado, tmp_path, shm):
    humano, publica, rescate, publica_vieja = _con_clave_activa(estado, tmp_path)
    cifrada_vieja = (estado / N.CLAVE_AGE).read_bytes()
    N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="prueba")
    archivo = estado / N.ARCHIVO / "prueba"
    assert (archivo / N.CLAVE_AGE).read_bytes() == cifrada_vieja, "la vieja se archiva byte a byte, cifrada"
    assert (archivo / N.CLAVE_PUB).read_text().strip() == publica_vieja
    assert oct((archivo / N.CLAVE_AGE).stat().st_mode & 0o777) == "0o600"
    # la vieja sigue abriendo con la identidad: no se ha perdido nada, solo se ha dejado de usar
    assert pyrage.decrypt(cifrada_vieja, [pyrage.x25519.Identity.from_str(bytes(humano).decode().strip())])


def test_rotar_no_deja_la_clave_en_claro_en_el_estado_ni_en_el_tmpfs(estado, tmp_path, shm):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    cuerpo = (tmp_path / "vieja").read_text().splitlines()[1]
    N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="prueba")
    for raiz in (estado, shm):
        for ruta in raiz.rglob("*"):
            if ruta.is_file():
                assert cuerpo.encode() not in ruta.read_bytes(), f"clave en claro en {ruta}"
    assert not list(shm.iterdir()), "la carpeta temporal de la clave nueva se borra"
    assert not (estado / N.CLAVE_PENDIENTE).exists() and not (estado / (N.CLAVE_AGE + ".nueva")).exists()


def test_rotar_exige_una_clave_activa_y_dos_destinatarios(estado, tmp_path, shm):
    ssh_clave(tmp_path, "p")
    humano, publica, rescate = identidades(tmp_path)
    with pytest.raises(N.ErrorNodos, match="no hay clave de firma que rotar"):
        N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate))
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    antes = (estado / N.CLAVE_AGE).read_bytes()
    with pytest.raises(N.ErrorNodos, match="dos destinatarios"):
        N.rotar_clave_firma(estado, [publica, publica], base_tmp=str(shm), instalacion=_inst(publica, rescate))
    assert (estado / N.CLAVE_AGE).read_bytes() == antes and not (estado / N.ARCHIVO).exists()


def test_rotar_sin_tmpfs_no_genera_nada(estado, tmp_path, monkeypatch):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    monkeypatch.setattr(N, "_en_tmpfs", lambda base: False)
    antes = (estado / N.CLAVE_AGE).read_bytes()
    with pytest.raises(N.ErrorNodos, match="no es tmpfs"):
        N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(tmp_path), instalacion=_inst(publica, rescate))
    assert (estado / N.CLAVE_AGE).read_bytes() == antes and not (estado / N.ARCHIVO).exists()


def test_un_fallo_al_cifrar_deja_la_clave_activa_intacta(estado, tmp_path, shm, monkeypatch):
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    antes = (estado / N.CLAVE_AGE).read_bytes()

    def roto(*_a, **_k):
        raise RuntimeError("fallo a propósito")
    monkeypatch.setattr(N.pyrage, "encrypt", roto)
    with pytest.raises(RuntimeError):
        N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="x")
    assert (estado / N.CLAVE_AGE).read_bytes() == antes
    assert not list(shm.iterdir()), "el fallo también borra la clave del tmpfs"


def test_la_firma_nueva_la_acepta_el_nodo_con_su_firmante_nuevo(estado, tmp_path, shm):
    """Punta a punta del lado de la bóveda: firma con la clave rotada y la verifica el ssh-keygen con la pública nueva."""
    humano, publica, rescate, _ = _con_clave_activa(estado, tmp_path)
    nueva = N.rotar_clave_firma(estado, _destinos(humano, publica, rescate), base_tmp=str(shm), instalacion=_inst(publica, rescate), sello="prueba")
    contenido = b'{"serie": 1}\n'
    firma = N.firmar(contenido, humano, estado / N.CLAVE_AGE)
    firmantes = tmp_path / "firmantes"
    firmantes.write_text(f'{of.PRINCIPAL_FIRMA} {nueva}\n')
    mensaje = tmp_path / "m"
    mensaje.write_bytes(contenido)
    (tmp_path / "m.sig").write_bytes(firma)
    r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(firmantes), "-I", of.PRINCIPAL_FIRMA,
                        "-n", of.ESPACIO_FIRMA, "-s", str(tmp_path / "m.sig")], stdin=open(mensaje, "rb"),
                       capture_output=True)
    assert r.returncode == 0, r.stderr


def test_una_boveda_recien_creada_da_una_configuracion_sin_destinos(tmp_path):
    """La 0.4.9 en nodo5: «Conectar» falló con «el mapa no tiene sección `despliegues`». Un repo nuevo no la tiene hasta
    el primer programa (boveda/nuevo.py, MAPA_VACIO): sin programas, el nodo recibe una configuración sin CT."""
    from boveda import nuevo
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(nuevo.MAPA_VACIO)
    c = json.loads(N.generar(D.Datos.desde(tmp_path), "nodo5", 1))
    of.validar_configuracion(c)
    assert c["nodo"] == "nodo5" and c["serie"] == 1 and not c.get("cts")


def test_una_seccion_despliegues_mala_sigue_fallando(tmp_path):
    from boveda.motor import registro
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text("esquema: 1\nservices: {}\ndespliegues: 7\n")
    with pytest.raises(registro.ErrorRegistro):
        N.generar(D.Datos.desde(tmp_path), "nodo5", 1)


def test_tras_retirar_el_ultimo_programa_la_configuracion_sale_sin_destinos(tmp_path):
    """0.4.13: retirar el último programa deja `despliegues: {}`; eso es un registro sin programas, no uno roto."""
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text("esquema: 1\nservices: {}\ndespliegues: {}\n")
    c = json.loads(N.generar(D.Datos.desde(tmp_path), "nodo5", 1))
    of.validar_configuracion(c)
    assert not c.get("cts")


@pytest.mark.parametrize("topologia", ["nodo_por_defecto: nodo5\n  maquinas: {web1: local}\n",
                                       "nodo_por_defecto: nodo5\n  hosts: [copias]\n"])
def test_un_programa_en_una_maquina_con_nombre_no_entra_en_la_configuracion_del_nodo(tmp_path, topologia):
    """0.4.15: el registro admite `ct: web1`; la configuración del nodo es solo de sus guest y no se rompía al ordenar."""
    destino = "web1" if "web1" in topologia else "copias"
    (tmp_path / "ops").mkdir()
    (tmp_path / "boveda.yaml").write_text("topologia:\n  " + topologia)
    (tmp_path / "ops" / "vault-mapa.yaml").write_text(
        "esquema: 1\nservices: {}\ndespliegues:\n"
        f"  web: {{ct: {destino}, env: /srv/web/.env}}\n  app: {{ct: 201, env: /opt/app/.env}}\n")
    c = json.loads(N.generar(D.Datos.desde(tmp_path), "nodo5", 1))
    of.validar_configuracion(c)
    assert list(c["cts"]) == ["201"]
