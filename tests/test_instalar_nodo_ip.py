"""030-nodo2 (N1): la IP de `from=` en authorized_keys de root.

Dos barreras, cada una con su prueba: `_ip_valida` (la IP sola: IPv4, o IPv6 sin `%`, en forma canónica) y
`LINEA_AK` (la línea entera con una expresión cerrada, antes de escribirla). Una IP con salto de línea, comillas o
`%zona` no deja nunca una línea ajena: ni el fichero cambia, ni se crea.
"""
import pytest

from boveda.conectores import instalar_nodo as IN
from test_configuracion_firmada import IP, argumentos_instalador, nodo  # noqa: F401  (fixture `nodo`)

BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIPUBNODOSPRUEBAXXXXXXXXXXXX"
MALAS = [
    "192.0.2.10\nssh-ed25519 " + BLOB + " intruso",   # salto de línea: una línea ajena
    '192.0.2.10"',                                    # comilla
    'fe80::1%eth0',                                   # identificador de zona IPv6
    'fe80::1%x"\nssh-ed25519 ' + BLOB + ' x',         # zona con comilla y salto
    "192.0.2.10 ",                                    # espacio
    "010.0.0.1",                                      # ceros a la izquierda: no es forma canónica
    "1.2.3",
    "",
]


@pytest.mark.parametrize("ip", ["192.0.2.10", "10.0.0.5", "2001:db8::1", "::ffff:192.0.2.10"])
def test_ip_valida_se_acepta_tal_cual(ip):
    assert IN._ip_valida(ip) == ip


@pytest.mark.parametrize("ip", MALAS)
def test_ip_con_caracteres_ajenos_se_niega_en_la_primera_barrera(ip):
    with pytest.raises(IN.ErrorInstalacion, match="--ip-boveda"):
        IN._ip_valida(ip)


@pytest.mark.parametrize("ip", MALAS)
def test_instalar_con_ip_ajena_no_toca_authorized_keys_ni_nada(nodo, ip):  # noqa: F811
    ak = nodo["raiz"] / "root" / ".ssh" / "authorized_keys"
    ak.parent.mkdir(parents=True, exist_ok=True)
    ak.write_text("ssh-ed25519 " + BLOB + " ya-estaba\n")
    antes = {p: p.read_bytes() for p in nodo["raiz"].rglob("*") if p.is_file()}
    rc = IN.main(argumentos_instalador(nodo, ip=ip))
    assert rc == 2
    assert ak.read_text() == "ssh-ed25519 " + BLOB + " ya-estaba\n"
    despues = {p: p.read_bytes() for p in nodo["raiz"].rglob("*") if p.is_file()}
    assert despues == antes, "ni un fichero del nodo cambia con una IP así"


@pytest.mark.parametrize("ip", [
    'fe80::1%eth0',                       # pasa la primera (ipaddress la acepta), la cierra la línea
    '192.0.2.10"x',                       # la primera la niega; aquí, sin ella, también
    "192.0.2.10\nx",
    "fe80::1%x\" boveda",
])
def test_la_linea_cerrada_niega_una_ip_que_pasara_la_primera_barrera(nodo, ip, tmp_path):  # noqa: F811
    # Sin `_ip_valida` delante: solo la expresión cerrada de la línea decide.
    ak = tmp_path / "ak"
    ak.write_text("ssh-ed25519 " + BLOB + " ya-estaba\n")
    with pytest.raises(IN.ErrorInstalacion, match="forma esperada"):
        IN._cambios_authorized_keys(str(ak), ip, "ssh-ed25519", BLOB)
    assert ak.read_text() == "ssh-ed25519 " + BLOB + " ya-estaba\n"


def test_la_linea_de_una_ip_buena_pasa_la_expresion_cerrada(tmp_path):
    ak = tmp_path / "ak"
    for ip in ["192.0.2.10", "2001:db8::1"]:
        nuevo = IN._cambios_authorized_keys(str(ak), ip, "ssh-ed25519", BLOB)
        assert nuevo is not None
        linea = nuevo.decode("utf-8")
        assert IN.LINEA_AK.fullmatch(linea), linea
        assert linea.count("\n") == 1 and linea.startswith('command="python3 -I /usr/local/lib/boveda/orden_forzada.py')
        assert f'from="{ip}" ssh-ed25519 {BLOB} boveda\n' in linea


def test_la_expresion_cerrada_no_acepta_otro_comando_ni_otro_comentario():
    base = f'command="{IN.CMD_REAL}",restrict,from="192.0.2.10" ssh-ed25519 {BLOB} boveda\n'
    assert IN.LINEA_AK.fullmatch(base)
    assert not IN.LINEA_AK.fullmatch(base.replace("restrict,", ""))
    assert not IN.LINEA_AK.fullmatch(base.replace("boveda\n", "boveda\nssh-ed25519 " + BLOB + " x\n"))
    assert not IN.LINEA_AK.fullmatch(base.replace("ssh-ed25519", "ssh-dss"))
    assert not IN.LINEA_AK.fullmatch(base.replace("boveda\n", "boveda"))           # sin salto final


def test_la_ip_de_la_instalacion_real_es_la_que_se_pasa(nodo):  # noqa: F811
    # Control: una IP buena se instala en la línea con from= exacto, una sola vez.
    assert IN.main(argumentos_instalador(nodo, ip=IP)) == 0
    ak = (nodo["raiz"] / "root" / ".ssh" / "authorized_keys").read_text()
    assert ak.count(f'from="{IP}"') == 1 and ak.count("\n") == 1
    assert IN.main(argumentos_instalador(nodo, ip=IP)) == 0          # idempotente
    assert (nodo["raiz"] / "root" / ".ssh" / "authorized_keys").read_text() == ak
