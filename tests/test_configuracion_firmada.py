"""Fase E (0.3.0): la configuración de los nodos firmada por la bóveda, lado nodo.

Ejecuta el verbo `configurar` de la orden forzada (main, en proceso) sobre un directorio temporal que hace
de /etc/boveda, con claves SSH de prueba (ssh-keygen real) y el instalador del nodo en ese mismo directorio.
Ningún nodo real. Los valores son inventados.
"""
import io
import os
import json
import pathlib
import subprocess

import pytest

from boveda.conectores import instalar_nodo as IN
from boveda.conectores import orden_forzada as of

IP = "192.0.2.10"
NODO = "nodo-a"


def keygen(directorio: pathlib.Path, nombre: str) -> pathlib.Path:
    ruta = directorio / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(ruta)], check=True)
    return ruta


def firmar(clave: pathlib.Path, contenido: bytes, directorio: pathlib.Path, ns: str = of.ESPACIO_FIRMA) -> bytes:
    """Firma como lo haría la bóveda: `ssh-keygen -Y sign` sobre un fichero con el contenido exacto."""
    msg = directorio / f"msg-{len(list(directorio.glob('msg-*')))}.json"
    msg.write_bytes(contenido)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(clave), "-n", ns, str(msg)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return (directorio / (msg.name + ".sig")).read_bytes()


def envoltorio(contenido: bytes, firma: bytes) -> bytes:
    return json.dumps({"contenido": contenido.decode("utf-8"), "firma": firma.decode("utf-8")}).encode()


def texto(c: dict) -> bytes:
    return (json.dumps(c, indent=2, sort_keys=True) + "\n").encode("utf-8")


@pytest.fixture
def nodo(tmp_path):
    """Un nodo de prueba instalado con el instalador: firmante propio, límites CT 201 y raíz `r`."""
    raiz = tmp_path / "nodo"
    raiz.mkdir()
    (tmp_path / "r" / "app").mkdir(parents=True)
    (tmp_path / "fuera").mkdir()
    clave_boveda = keygen(tmp_path, "boveda")
    firma = keygen(tmp_path, "firma")
    keygen(tmp_path, "otra")
    pub_firma = tmp_path / "firma.pub"
    pub_firma.write_bytes(firma.with_suffix(".pub").read_bytes())
    pub_boveda = tmp_path / "boveda.pub"
    pub_boveda.write_bytes(clave_boveda.with_suffix(".pub").read_bytes())
    # El registro va DENTRO de los límites: un registro fuera de ellos sería un «añadir a cualquier fichero» como root.
    registro = tmp_path / "r" / "registro.log"
    assert IN.main(["--raiz", str(raiz), "--nodo", NODO, "--clave-pub", str(pub_boveda),
                    "--firmante-pub", str(pub_firma), "--ip-boveda", IP, "--ct", "201",
                    "--raices", str(tmp_path / "r"), "--raices-nodo", str(tmp_path / "r")]) == 0
    cfg = raiz / "etc/boveda/orden-forzada.json"
    # El registro va en la configuración para que las pruebas lo lean (en un nodo real, lo dice la configuración).
    cfg.write_bytes(texto({"version": 1, "serie": 0, "nodo": NODO, "registro": str(registro), "cts": {},
                           "nodo_ficheros": {}}))
    return {"tmp": tmp_path, "cfg": cfg, "firma": firma, "otra": tmp_path / "otra", "registro": registro,
            "pub_firma": pub_firma, "pub_boveda": pub_boveda, "raiz": raiz}


def correr(n, contenido: bytes = b"", firma: bytes = None, linea="configurar nodo", bruto: bytes = None):
    entrada = bruto if bruto is not None else envoltorio(contenido, firma)
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": linea}, stdin=io.BytesIO(entrada), stdout=out,
                 stderr=err, argv=[str(n["cfg"])])
    return rc, out.getvalue().decode(), err.getvalue()


def cfg_nueva(n, serie: int, ct="201", ruta=None):
    ruta = ruta or str(n["tmp"] / "r/app/.env")
    return texto({"version": 1, "serie": serie, "nodo": NODO, "registro": str(n["registro"]),
                  "cts": {ct: {"ficheros": {ruta: "0600"}, "directorios_compose": [], "unidades": [],
                               "contenedores": {}, "postgres": {}}}, "nodo_ficheros": {}})


def enviar(n, contenido: bytes, firmante=None, ns=of.ESPACIO_FIRMA):
    firma = firmar(firmante or n["firma"], contenido, n["tmp"], ns=ns)
    return correr(n, contenido, firma)


def argumentos_instalador(n, ip=IP, ct="201", raices=None, nodo=NODO):
    return ["--raiz", str(n["raiz"]), "--nodo", nodo, "--clave-pub", str(n["pub_boveda"]),
            "--firmante-pub", str(n["pub_firma"]), "--ip-boveda", ip, "--ct", ct,
            "--raices", raices or str(n["tmp"] / "r"), "--raices-nodo", str(n["tmp"] / "r")]


# ── la firma ────────────────────────────────────────────────────────────────────────────────────────

def test_configuracion_firmada_buena_se_acepta_y_deja_la_anterior(nodo):
    anterior = nodo["cfg"].read_bytes()
    contenido = cfg_nueva(nodo, 5)
    rc, salida, err = enviar(nodo, contenido)
    assert rc == of.OK, err
    assert salida == f"serie 5 huella {of.hashlib.sha256(contenido).hexdigest()[:16]}\n"
    assert nodo["cfg"].read_bytes() == contenido, "se escribe el contenido firmado, exacto"
    assert (nodo["cfg"].parent / "orden-forzada.json.previo").read_bytes() == anterior
    assert oct(nodo["cfg"].stat().st_mode & 0o777) == "0o644"
    of.cargar_configuracion(str(nodo["cfg"]))


def test_firma_de_otra_clave_se_rechaza_y_no_toca_nada(nodo):
    anterior = nodo["cfg"].read_bytes()
    rc, _, err = enviar(nodo, cfg_nueva(nodo, 5), firmante=nodo["otra"])
    assert rc == of.RECHAZO
    assert "firma no válida" in err
    assert nodo["cfg"].read_bytes() == anterior


def test_firma_con_otro_espacio_de_nombres_se_rechaza(nodo):
    anterior = nodo["cfg"].read_bytes()
    rc, _, _ = enviar(nodo, cfg_nueva(nodo, 5), ns="otro-espacio")
    assert rc == of.RECHAZO
    assert nodo["cfg"].read_bytes() == anterior


def test_contenido_cambiado_tras_firmar_se_rechaza(nodo):
    anterior = nodo["cfg"].read_bytes()
    firmado = cfg_nueva(nodo, 5)
    firma = firmar(nodo["firma"], firmado, nodo["tmp"])
    rc, _, _ = correr(nodo, firmado.replace(b'"0600"', b'"0644"'), firma)
    assert rc == of.RECHAZO
    assert nodo["cfg"].read_bytes() == anterior


def test_firma_que_no_es_firma_se_rechaza(nodo):
    rc, _, _ = correr(nodo, cfg_nueva(nodo, 5), b"-----BEGIN SSH SIGNATURE-----\nbasura\n-----END SSH SIGNATURE-----\n")
    assert rc == of.RECHAZO


# ── los límites duros ───────────────────────────────────────────────────────────────────────────────

def test_ct_fuera_de_los_limites_se_rechaza(nodo):
    rc, _, err = enviar(nodo, cfg_nueva(nodo, 5, ct="999"))
    assert rc == of.CONFIG_MALA
    assert "CT 999" in err


def test_ruta_de_hermano_con_prefijo_parecido_se_rechaza(nodo):
    # `r2` empieza igual que la raíz `r`, pero no está dentro de ella.
    rc, _, err = enviar(nodo, cfg_nueva(nodo, 5, ruta=str(nodo["tmp"] / "r2" / "app" / ".env")))
    assert rc == of.CONFIG_MALA
    assert "fuera de los límites" in err


def cfg_compose(n, serie: int, directorio: str, ficheros=None):
    c = json.loads(cfg_nueva(n, serie))
    c["cts"]["201"]["directorios_compose"] = [directorio]
    if ficheros is not None:
        c["cts"]["201"]["ficheros"] = ficheros
    return texto(c)


def test_compose_que_es_la_propia_raiz_se_acepta(nodo):
    """0.5.6: `/root/n8n-docker` es raíz (`/root` no puede serlo) y a la vez la carpeta del compose."""
    rc, _, err = enviar(nodo, cfg_compose(nodo, 5, str(nodo["tmp"] / "r")))
    assert rc == of.OK, err


def test_compose_de_un_hermano_de_la_raiz_se_rechaza(nodo):
    rc, _, err = enviar(nodo, cfg_compose(nodo, 5, str(nodo["tmp"] / "r2")))
    assert rc == of.CONFIG_MALA
    assert "fuera de los límites" in err


def test_compose_padre_de_la_raiz_se_rechaza(nodo):
    rc, _, err = enviar(nodo, cfg_compose(nodo, 5, str(nodo["tmp"])))
    assert rc == of.CONFIG_MALA
    assert "fuera de los límites" in err


def test_un_fichero_que_es_la_propia_raiz_se_rechaza(nodo):
    """Lo de «igual a la raíz» vale solo para el compose: un fichero tiene que colgar de ella."""
    rc, _, err = enviar(nodo, cfg_compose(nodo, 5, str(nodo["tmp"] / "r/app"), {str(nodo["tmp"] / "r"): "0600"}))
    assert rc == of.CONFIG_MALA
    assert "fuera de los límites" in err


def test_registro_fuera_de_los_limites_se_rechaza(nodo):
    """Un registro fuera de la raíz sería «añadir a cualquier fichero» como root: no se admite."""
    c = json.loads(cfg_nueva(nodo, 5))
    c["registro"] = "/root/.ssh/authorized_keys"
    rc, _, err = enviar(nodo, texto(c))
    assert rc == of.CONFIG_MALA
    assert "registro" in err


@pytest.mark.parametrize("sufijo", ["/../../etc/shadow", "/x/../../../etc/passwd", "//doble"])
def test_ruta_con_dotdot_o_barras_dobles_se_rechaza(nodo, sufijo):
    rc, _, _ = enviar(nodo, cfg_nueva(nodo, 5, ruta=str(nodo["tmp"] / "r") + sufijo))
    assert rc == of.CONFIG_MALA


@pytest.mark.parametrize("ruta", ["r/app/.env", "relativa/.env", "./r/app/.env"])
def test_ruta_relativa_se_rechaza(nodo, ruta):
    rc, _, _ = enviar(nodo, cfg_nueva(nodo, 5, ruta=ruta))
    assert rc == of.CONFIG_MALA


def test_enlace_que_sale_de_los_limites_se_rechaza(nodo):
    enlace = nodo["tmp"] / "r" / "enlace"
    enlace.symlink_to(nodo["tmp"] / "fuera" / "x")
    c = json.loads(cfg_nueva(nodo, 5))
    c["nodo_ficheros"] = {str(enlace): "0600"}
    rc, _, err = enviar(nodo, texto(c))
    assert rc == of.CONFIG_MALA
    assert "enlace" in err


def test_binarios_de_fuera_del_sistema_se_rechazan(nodo):
    c = json.loads(cfg_nueva(nodo, 5))
    c["ruta_binarios"] = "/home/alguien/bin"
    rc, _, _ = enviar(nodo, texto(c))
    assert rc == of.CONFIG_MALA


# ── serie, repetición y tamaño ──────────────────────────────────────────────────────────────────────

def test_serie_igual_o_menor_se_rechaza(nodo):
    assert enviar(nodo, cfg_nueva(nodo, 5))[0] == of.OK
    for serie in (5, 4):
        rc, _, err = enviar(nodo, cfg_nueva(nodo, serie))
        assert rc == of.RECHAZO, serie
        assert "más nueva" in err


def test_reenviar_una_configuracion_ya_superada_se_rechaza(nodo):
    viejo = cfg_nueva(nodo, 5)
    firma_vieja = firmar(nodo["firma"], viejo, nodo["tmp"])
    assert correr(nodo, viejo, firma_vieja)[0] == of.OK
    assert enviar(nodo, cfg_nueva(nodo, 6))[0] == of.OK
    rc, _, _ = correr(nodo, viejo, firma_vieja)
    assert rc == of.RECHAZO, "la firma de una versión ya superada no vuelve a valer"


def test_contenido_mayor_que_el_tope_se_rechaza(nodo):
    relleno = "x" * (of.TOPE_NUEVA_CONFIG + 10)
    contenido = (json.dumps({"version": 1, "serie": 9, "cts": {}, "nodo_ficheros": {}, "relleno": relleno},
                            sort_keys=True) + "\n").encode()
    rc, _, _ = enviar(nodo, contenido)
    assert rc == of.RECHAZO


def test_envoltorio_mayor_que_el_tope_se_corta(nodo):
    rc, _, err = correr(nodo, bruto=b"{" + b" " * (of.TOPE_ENVOLTORIO + 10))
    assert rc == of.RECHAZO
    assert "demasiado grande" in err, "se corta por tamaño, antes de leer ni verificar nada"


@pytest.mark.parametrize("bruto", [b"no es json", b'{"contenido": "x"}', b'{"contenido": 1, "firma": "x"}',
                                    b"[]", b'{"contenido": "{}", "firma": "x", "extra": 1}'])
def test_envoltorio_mal_formado_se_rechaza(nodo, bruto):
    rc, _, _ = correr(nodo, bruto=bruto)
    assert rc == of.RECHAZO


def test_configuracion_firmada_sin_serie_se_rechaza(nodo):
    c = json.loads(cfg_nueva(nodo, 5))
    del c["serie"]
    rc, _, err = enviar(nodo, texto(c))
    assert rc == of.CONFIG_MALA
    assert "serie" in err


# ── nodo sin límites ni firmante ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("quitar", [of.LIMITES_NOMBRE, of.FIRMANTE_NOMBRE])
def test_nodo_sin_limites_o_firmante_se_niega(nodo, quitar):
    (nodo["cfg"].parent / quitar).unlink()
    anterior = nodo["cfg"].read_bytes()
    rc, _, err = enviar(nodo, cfg_nueva(nodo, 5))
    assert rc == of.CONFIG_MALA
    assert "no tiene límites ni firmante" in err
    assert nodo["cfg"].read_bytes() == anterior


def test_configuracion_de_hoy_sin_serie_ni_limites_sigue_cargando(nodo):
    """Un nodo que no pasó por el instalador (la configuración fija de hoy) sigue igual."""
    hoy = nodo["tmp"] / "hoy" / "orden-forzada.json"
    hoy.parent.mkdir()
    hoy.parent.chmod(0o755)          # el umask puede dejarlo escribible por grupo: la prueba quiere 0755
    hoy.write_bytes(texto({"version": 1, "cts": {"201": {"ficheros": {}, "directorios_compose": [],
                                                           "unidades": [], "contenedores": {}, "postgres": {}}}}))
    hoy.chmod(0o644)
    assert of.cargar_configuracion(str(hoy))["cts"]["201"]["ficheros"] == {}


# ── rastro y temporales ─────────────────────────────────────────────────────────────────────────────

def test_el_registro_deja_serie_y_huella_sin_contenido(nodo):
    assert enviar(nodo, cfg_nueva(nodo, 5))[0] == of.OK
    linea = nodo["registro"].read_text().strip().splitlines()[-1]
    assert "op=configurar" in linea and "resultado=ok serie 5 huella" in linea
    assert str(nodo["tmp"] / "r" / "app" / ".env") not in linea
    assert "BEGIN" not in linea


def test_no_quedan_temporales_tras_aceptar(nodo):
    assert enviar(nodo, cfg_nueva(nodo, 5))[0] == of.OK
    assert not [p for p in nodo["cfg"].parent.iterdir() if p.name.startswith(".tmp-orden-")]


# ── el instalador del nodo ──────────────────────────────────────────────────────────────────────────

def test_instalar_es_idempotente_y_no_toca_otras_lineas(nodo):
    ak = nodo["raiz"] / "root/.ssh/authorized_keys"
    otra = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDeOperadorXXXXXXXXXXXXXXXXXXX op@casa"
    ak.write_text("# comentario\n" + otra + "\n")
    assert IN.main(argumentos_instalador(nodo)) == 0
    primera = ak.read_text()
    assert IN.main(argumentos_instalador(nodo)) == 0
    assert ak.read_text() == primera, "la segunda pasada no cambia nada"
    lineas = primera.splitlines()
    assert lineas[:2] == ["# comentario", otra], "las demás líneas, tal cual y en su sitio"
    nuestras = [l for l in lineas if l.startswith('command="python3 -I /usr/local/lib/boveda/orden_forzada.py')]
    assert len(nuestras) == 1
    assert nuestras[0].endswith(" boveda") and 'restrict,from="192.0.2.10"' in nuestras[0]


def test_instalar_cambia_solo_nuestra_linea_si_cambia_la_ip(nodo):
    ak = nodo["raiz"] / "root/.ssh/authorized_keys"
    otra = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDeOperadorXXXXXXXXXXXXXXXXXXX op@casa"
    ak.write_text(ak.read_text() + otra + "\n")
    assert IN.main(argumentos_instalador(nodo, ip="192.0.2.99")) == 0
    lineas = ak.read_text().splitlines()
    assert lineas[-1] == otra
    assert len(lineas) == 2 and 'from="192.0.2.99"' in lineas[0]


def test_instalar_amplia_los_limites_y_no_los_reduce(nodo):
    otra_raiz = str(nodo["tmp"] / "otra")
    assert IN.main(argumentos_instalador(nodo, ct="202", raices=otra_raiz)) == 0
    lim = json.loads((nodo["cfg"].parent / of.LIMITES_NOMBRE).read_text())
    assert lim["cts"] == ["201", "202"]
    assert str(nodo["tmp"] / "r") in lim["raices"] and otra_raiz in lim["raices"]


def test_instalar_no_cambia_un_firmante_ya_fijado(nodo):
    otro = nodo["tmp"] / "otra.pub"
    otro.write_bytes((nodo["tmp"] / "otra").with_suffix(".pub").read_bytes())
    args = argumentos_instalador(nodo)
    args[args.index("--firmante-pub") + 1] = str(otro)
    assert IN.main(args) == 2
    firmante = (nodo["cfg"].parent / of.FIRMANTE_NOMBRE).read_text()
    assert firmante.startswith("boveda-nodos ssh-ed25519 ")
    assert firmante.split()[2] == nodo["pub_firma"].read_text().split()[1], "sigue el firmante original"


def test_instalar_no_amplia_si_la_configuracion_instalada_no_cabe(nodo):
    nodo["cfg"].write_bytes(cfg_nueva(nodo, 0, ct="999"))
    with pytest.raises(IN.ErrorInstalacion, match="no cabe en los límites"):
        IN.instalar(str(nodo["raiz"]), str(nodo["pub_boveda"]), IP, ["202"], [str(nodo["tmp"] / "r")],
                    nodo=NODO, firmante_pub=str(nodo["pub_firma"]), raices_nodo=[str(nodo["tmp"] / "r")])
    assert "202" not in (nodo["cfg"].parent / of.LIMITES_NOMBRE).read_text(), "no se escribieron límites"


# ── 030-nodo: límites, lista negra, authorized_keys, nombre del nodo y firmante opcional ──────────────

def cfg_con(n, serie: int, nodo: str = NODO, **extra) -> bytes:
    """Una configuración firmable para `nodo`, con lo que se le añada (ficheros, CT…)."""
    base = {"version": 1, "serie": serie, "nodo": nodo, "registro": str(n["registro"]), "cts": {},
            "nodo_ficheros": {}}
    base.update(extra)
    return texto(base)


def correr_con(n, cfg: pathlib.Path, contenido: bytes):
    """Como `enviar`, pero contra la configuración `cfg` (un nodo instalado aparte)."""
    firma = firmar(n["firma"], contenido, n["tmp"])
    out, err = io.BytesIO(), io.StringIO()
    rc = of.main(entorno={"SSH_ORIGINAL_COMMAND": "configurar nodo"},
                 stdin=io.BytesIO(envoltorio(contenido, firma)), stdout=out, stderr=err, argv=[str(cfg)])
    return rc, out.getvalue().decode(), err.getvalue()


def instalar_extra(n, raices_nodo=(), raices=(), **kw):
    """Amplía los límites del nodo de la fixture con más raíces (la unión no reduce nada)."""
    return IN.instalar(str(n["raiz"]), str(n["pub_boveda"]), IP, ["201"], list(raices) or [str(n["tmp"] / "r")],
                       nodo=NODO, firmante_pub=str(n["pub_firma"]), raices_nodo=list(raices_nodo), **kw)


@pytest.mark.parametrize("ruta", [
    "/etc/boveda/orden-forzada-limites.json",   # sus propios límites
    "/etc/boveda/orden-forzada-firmante",       # el firmante
    "/etc/pve/priv/authorized_keys",            # la clave de root del clúster
    "/etc/cron.d/x",
    "/etc/cron.d/../cron.d/x",                  # `..` (ya lo rechaza la forma)
    "/usr/local/lib/boveda/orden_forzada.py",   # el programa de la orden
    "/usr/local/bin/x", "/usr/local/sbin/x",    # PATH de la orden, de los primeros
    "/etc/sudoers.d/x", "/etc/ssh/sshd_config", "/lib/systemd/system/x.service", "/etc/pam.d/x",
    "/etc/ld.so.preload", "/var/spool/cron/crontabs/root", "/etc/passwd", "/etc/shadow",
    "/etc/apt/sources.list", "/etc/logrotate.d/x", "/etc/sudo.conf",
])
def test_ningun_limite_abre_las_rutas_del_nodo_de_la_lista_negra(ruta):
    # Comprobación directa de `comprobar_limites` con límites que `validar_limites` NUNCA admitiría (raíz /etc, /usr,
    # /lib y /var): la lista negra tiene que ganar también ahí. Por eso no pasa por `instalar`, que ya las niega.
    limites = {"version": 1, "nodo": NODO, "cts": ["201"], "raices": ["/opt"],
               "raices_nodo": ["/etc", "/usr", "/lib", "/var"]}
    with pytest.raises(of.ConfiguracionNoValida):
        of.comprobar_limites({"version": 1, "serie": 5, "nodo": NODO, "cts": {},
                              "nodo_ficheros": {ruta: "0600"}}, limites)


def test_raices_del_nodo_van_vacias_por_defecto(nodo):
    # Instalación sin --raices-nodo: el nodo no admite ninguna ruta propia (solo los CT).
    raiz2 = nodo["tmp"] / "nodo2"
    raiz2.mkdir()
    assert IN.main(["--raiz", str(raiz2), "--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]),
                    "--firmante-pub", str(nodo["pub_firma"]), "--ip-boveda", IP, "--ct", "201",
                    "--raices", str(nodo["tmp"] / "r")]) == 0
    lim = json.loads((raiz2 / "etc/boveda" / of.LIMITES_NOMBRE).read_text())
    assert lim["raices_nodo"] == []
    cfg2 = raiz2 / "etc/boveda/orden-forzada.json"
    rc, _, _ = correr_con(nodo, cfg2, cfg_con(nodo, 1, nodo_ficheros={str(nodo["tmp"] / "r" / "x"): "0600"}))
    assert rc == of.CONFIG_MALA


def test_raices_de_limites_en_la_lista_negra_se_niegan(nodo):
    assert IN.main(argumentos_instalador(nodo, raices=str(nodo["raiz"]) + "/x")) == 0   # control: raíz normal
    # Incluye lo que `raiz_valida` niega por ser directorio del sistema, padre suyo o entrada de la lista negra.
    for malas in ["/etc/cron.d", "/root", "/etc/boveda", "/", "/etc", "/usr", "/var", "/usr/local", "/etc/apt",
                  "/etc/logrotate.d", "/usr/local/bin"]:
        assert IN.main(["--raiz", str(nodo["raiz"]), "--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]),
                        "--ip-boveda", IP, "--ct", "201", "--raices", str(nodo["tmp"] / "r"),
                        "--raices-nodo", malas]) == 2, malas


def test_ruta_de_ct_en_la_lista_negra_se_rechaza(nodo):
    # Los CT tienen su propia lista (por forma: el nodo no ve sus ficheros). Se prueba `comprobar_limites` con raíces
    # que `validar_limites` no admitiría, para que cuente la lista negra y no la raíz.
    limites = {"version": 1, "nodo": NODO, "cts": ["201"], "raices": ["/etc", "/root", "/usr"], "raices_nodo": []}
    rutas = ["/etc/cron.d/x", "/etc/ssh/sshd_config", "/etc/sudoers.d/x", "/etc/profile.d/x.sh",
             "/etc/ld.so.conf.d/x.conf", "/etc/pam.d/login", "/etc/systemd/system/x.service",
             "/root/.ssh/authorized_keys", "/etc/logrotate.d/x", "/etc/apt/sources.list", "/etc/network/interfaces",
             "/etc/init.d/x", "/etc/udev/rules.d/x", "/etc/modprobe.d/x.conf", "/etc/update-motd.d/x",
             "/etc/sudo.conf", "/etc/vzdump.conf", "/usr/local/bin/x", "/usr/local/sbin/x"]
    for ruta in rutas:
        with pytest.raises(of.ConfiguracionNoValida):
            of.comprobar_limites({"version": 1, "serie": 5, "nodo": NODO,
                                  "cts": {"201": {"ficheros": {ruta: "0600"}}}}, limites)
    # Control: lo que sí es de un CT (postfix, sin estar en la lista negra) pasa.
    of.comprobar_limites({"version": 1, "serie": 5, "nodo": NODO,
                          "cts": {"201": {"ficheros": {"/etc/postfix/sasl_passwd": "0600"}}}},
                         {**limites, "raices": ["/etc/postfix"]})


def test_enlace_del_nodo_a_zona_bloqueada_se_rechaza(nodo):
    # Dentro de una raíz del nodo, un enlace que apunta a cron: la RUTA RESUELTA cae en la lista negra.
    enlace = nodo["tmp"] / "r" / "enlace"
    enlace.symlink_to("/etc/cron.d")
    anterior = nodo["cfg"].read_bytes()
    rc, _, _ = correr_con(nodo, nodo["cfg"], cfg_con(nodo, 5, nodo_ficheros={str(enlace / "x"): "0600"}))
    assert rc == of.CONFIG_MALA
    assert nodo["cfg"].read_bytes() == anterior


def test_la_propia_orden_no_admite_registro_en_zona_bloqueada(nodo):
    # `registro` es escritura como root: también la lista negra.
    anterior = nodo["cfg"].read_bytes()
    rc, _, _ = correr_con(nodo, nodo["cfg"], cfg_con(nodo, 5, registro="/etc/boveda/registro.log"))
    assert rc == of.CONFIG_MALA
    assert nodo["cfg"].read_bytes() == anterior


# ── authorized_keys de root ─────────────────────────────────────────────────────────────────────────

BLOB_OTRA = "AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDeOperadorXXXXXXXXXXXXXXXXXXX"


def test_linea_previa_con_la_misma_clave_se_sustituye_y_no_queda_sin_command(nodo):
    ak = nodo["raiz"] / "root/.ssh/authorized_keys"
    ak.parent.mkdir(parents=True, exist_ok=True)
    pub = nodo["pub_boveda"].read_text().split()
    # La misma clave, sin restricciones (sshd daría la shell), y otra con otras opciones.
    ak.write_text(f"ssh-ed25519 {pub[1]} op-viejo\nfrom=\"10.9.9.9\",no-pty ssh-ed25519 {pub[1]} otro\n"
                  f"ssh-ed25519 {BLOB_OTRA} op@casa\n")
    assert IN.main(argumentos_instalador(nodo)) == 0
    lineas = ak.read_text().splitlines()
    con_clave = [l for l in lineas if pub[1] in l]
    assert len(con_clave) == 1 and con_clave[0].startswith('command="python3 -I /usr/local/lib/boveda/orden_forzada.py')
    assert lineas[-1] == f"ssh-ed25519 {BLOB_OTRA} op@casa", "las demás líneas, tal cual"


def test_enlace_de_root_a_pve_se_resuelve_y_escribe_el_destino(nodo):
    # Proxmox: /root/.ssh/authorized_keys -> /etc/pve/priv/authorized_keys. Se escribe el DESTINO real,
    # por renombrado, y el enlace queda como está.
    destino = nodo["raiz"] / "etc/pve/priv/authorized_keys"
    destino.parent.mkdir(parents=True)
    destino.write_text("ssh-ed25519 " + BLOB_OTRA + " op@pve\n")
    enlace = nodo["raiz"] / "root/.ssh/authorized_keys"
    enlace.parent.mkdir(parents=True, exist_ok=True)
    enlace.unlink(missing_ok=True)
    enlace.symlink_to("/etc/pve/priv/authorized_keys")
    assert IN.main(argumentos_instalador(nodo)) == 0
    assert enlace.is_symlink() and os.readlink(enlace) == "/etc/pve/priv/authorized_keys"
    lineas = destino.read_text().splitlines()
    assert lineas[0] == "ssh-ed25519 " + BLOB_OTRA + " op@pve", "la línea ajena, tal cual"
    assert lineas[1].startswith('command="python3 -I /usr/local/lib/boveda/orden_forzada.py')


def test_enlace_a_destino_desconocido_se_niega(nodo):
    enlace = nodo["raiz"] / "root/.ssh/authorized_keys"
    enlace.parent.mkdir(parents=True, exist_ok=True)
    (nodo["tmp"] / "en-otro-sitio").write_text("ssh-ed25519 " + BLOB_OTRA + " x\n")
    enlace.unlink(missing_ok=True)
    enlace.symlink_to(str(nodo["tmp"] / "en-otro-sitio"))
    assert IN.main(argumentos_instalador(nodo)) == 2
    assert (nodo["tmp"] / "en-otro-sitio").read_text() == "ssh-ed25519 " + BLOB_OTRA + " x\n"


# ── el nombre del nodo: un envoltorio no se reenvía ─────────────────────────────────────────────────

def test_envoltorio_firmado_para_otro_nodo_se_rechaza(nodo):
    anterior = nodo["cfg"].read_bytes()
    rc, _, err = enviar(nodo, cfg_con(nodo, 5, nodo="nodo-b"))
    assert rc == of.RECHAZO and "otro nodo" in err
    assert nodo["cfg"].read_bytes() == anterior


def test_configuracion_firmada_sin_nodo_se_rechaza(nodo):
    anterior = nodo["cfg"].read_bytes()
    sin = json.loads(cfg_con(nodo, 5).decode())
    del sin["nodo"]
    rc, _, err = enviar(nodo, texto(sin))
    assert rc == of.RECHAZO and "otro nodo" in err
    assert nodo["cfg"].read_bytes() == anterior


def test_el_nombre_del_nodo_no_cambia_una_vez_fijado(nodo):
    args = argumentos_instalador(nodo)
    args[args.index("--nodo") + 1] = "otro-nombre"
    assert IN.main(args) == 2
    assert json.loads((nodo["cfg"].parent / of.LIMITES_NOMBRE).read_text())["nodo"] == NODO


# ── firmante opcional: el nodo se instala sin él y el firmante se añade después ──────────────────────

def test_instalar_sin_firmante_no_habilita_configuraciones_firmadas(nodo):
    raiz2 = nodo["tmp"] / "nodo-sin-firmante"
    raiz2.mkdir()
    assert IN.main(["--raiz", str(raiz2), "--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]),
                    "--ip-boveda", IP, "--ct", "201", "--raices", str(nodo["tmp"] / "r"),
                    "--raices-nodo", str(nodo["tmp"] / "r")]) == 0
    assert not (raiz2 / "etc/boveda" / of.FIRMANTE_NOMBRE).exists()
    assert "from=\"192.0.2.10\"" in (raiz2 / "root/.ssh/authorized_keys").read_text()
    cfg2 = raiz2 / "etc/boveda/orden-forzada.json"
    rc, _, err = correr_con(nodo, cfg2, cfg_con(nodo, 5))
    assert rc == of.CONFIG_MALA and "firmante" in err


def test_el_firmante_se_anade_despues_con_la_misma_herramienta(nodo):
    raiz2 = nodo["tmp"] / "nodo-despues"
    raiz2.mkdir()
    base = ["--raiz", str(raiz2), "--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]), "--ip-boveda", IP,
            "--ct", "201", "--raices", str(nodo["tmp"] / "r"), "--raices-nodo", str(nodo["tmp"] / "r")]
    assert IN.main(base) == 0
    assert IN.main(base + ["--firmante-pub", str(nodo["pub_firma"])]) == 0
    assert (raiz2 / "etc/boveda" / of.FIRMANTE_NOMBRE).read_text().startswith("boveda-nodos ssh-ed25519 ")
    cfg2 = raiz2 / "etc/boveda/orden-forzada.json"
    rc, _, err = correr_con(nodo, cfg2, cfg_con(nodo, 5))
    assert rc == of.OK, err


def test_enlace_del_nodo_que_sale_de_la_raiz_se_rechaza_aunque_no_sea_zona_bloqueada(nodo):
    # El destino (tmp/fuera) no está en la lista negra: solo el control de raíz lo puede parar.
    enlace = nodo["tmp"] / "r" / "salida"
    enlace.symlink_to(nodo["tmp"] / "fuera")
    anterior = nodo["cfg"].read_bytes()
    rc, _, _ = correr_con(nodo, nodo["cfg"], cfg_con(nodo, 5, nodo_ficheros={str(enlace / "x"): "0600"}))
    assert rc == of.CONFIG_MALA
    assert nodo["cfg"].read_bytes() == anterior


def test_la_linea_propia_queda_en_su_sitio_al_repetir(nodo):
    # Con otra línea DETRÁS de la nuestra, repetir la instalación no la mueve: queda donde estaba.
    ak = nodo["raiz"] / "root/.ssh/authorized_keys"
    otra = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDeOperadorXXXXXXXXXXXXXXXXXXXX op@casa"
    otra2 = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDeOperadorYYYYYYYYYYYYYYYYYYYY op@oficina"
    assert IN.main(argumentos_instalador(nodo)) == 0
    ak.write_text(ak.read_text() + otra2 + "\n")
    primera = ak.read_text().splitlines()
    assert IN.main(argumentos_instalador(nodo)) == 0
    assert ak.read_text().splitlines() == primera, "la segunda pasada no cambia el orden"
    assert primera[0].startswith('command="') and primera[1] == otra2


# ── 0.5 (D1): «todos» los guest del nodo menos los excluidos ────────────────

def _lim(n):
    return json.loads((n["cfg"].parent / of.LIMITES_NOMBRE).read_text())


def test_instalar_con_todos_amplia_y_no_vuelve_a_lista(nodo):
    IN.instalar(str(nodo["raiz"]), str(nodo["pub_boveda"]), IP, "todos", [str(nodo["tmp"] / "r")], nodo=NODO,
                firmante_pub=str(nodo["pub_firma"]), excluidos=["140"])
    assert _lim(nodo)["cts"] == "todos" and _lim(nodo)["excluidos"] == ["140"]
    instalar_extra(nodo)                                            # otra vez con la lista de antes («201»)
    assert _lim(nodo)["cts"] == "todos", "los límites solo se amplían desde la consola"
    IN.instalar(str(nodo["raiz"]), str(nodo["pub_boveda"]), IP, "todos", [str(nodo["tmp"] / "r")], nodo=NODO,
                firmante_pub=str(nodo["pub_firma"]), excluidos=["150"])
    assert _lim(nodo)["excluidos"] == ["140", "150"]


def test_cli_del_instalador_acepta_todos_y_excluir(nodo):
    rc = IN.main(["--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]), "--ip-boveda", IP, "--ct", "todos",
                  "--excluir", "140", "--raices", str(nodo["tmp"] / "r"), "--raiz", str(nodo["raiz"]),
                  "--firmante-pub", str(nodo["pub_firma"])])
    assert rc == 0 and _lim(nodo)["cts"] == "todos" and _lim(nodo)["excluidos"] == ["140"]
    for excluir in (["--excluir", "x;id"], ["--excluir", "0140"], []):     # «todos» sin excluir la bóveda, no (M3)
        assert IN.main(["--nodo", NODO, "--clave-pub", str(nodo["pub_boveda"]), "--ip-boveda", IP, "--ct", "todos",
                        *excluir, "--raices", str(nodo["tmp"] / "r"), "--raiz", str(nodo["raiz"])]) == 2
