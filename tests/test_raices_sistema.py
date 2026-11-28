"""030-nodo2 (N3): raíces de límites y lista negra.

- Ni `/etc`, `/usr`, `/var`, `/lib`, `/bin`, `/sbin`, `/boot` ni `/root` se admiten como raíz, ni sus padres (`/`,
  `/usr/local`…), en el nodo ni en los CT. Solo subdirectorios concretos.
- La lista negra incluye lo que cita la revisión (ronda 2): logrotate, apt, network, init.d, udev, modprobe.d,
  update-motd.d, sudo.conf, vzdump.conf, /usr/local/bin y /usr/local/sbin.
- En los CT, la raíz por defecto ya no es /etc: son /etc/postfix y /etc/ssl/private, que son los destinos reales
  de ops/vault-mapa.yaml (sasl_passwd en nodo1, nodo2 y copias; cert.key del CT 902).
"""
import os

import pytest

from boveda.conectores import orden_forzada as of

RAICES_SISTEMA = [
    "/", "/etc", "/usr", "/var", "/lib", "/bin", "/sbin", "/boot", "/root",   # los directorios del sistema y /
    "/usr/local",                       # padre de /usr/local/bin y de /usr/local/lib/boveda
    "/etc/boveda", "/etc/pve", "/etc/passwd",   # entradas concretas de la lista negra
    "/etc/apt", "/etc/logrotate.d", "/etc/network", "/etc/init.d", "/etc/udev", "/etc/modprobe.d",
    "/etc/update-motd.d", "/etc/sudo.conf", "/etc/vzdump.conf", "/usr/local/bin", "/usr/local/sbin",
    "/var/spool",                       # padre de /var/spool/cron
    "/etc/cron.d",                      # entrada con comodín: la cubre `bloqueada` sobre la propia raíz
]
RAICES_CONCRETAS = ["/opt", "/srv", "/opt/litellm", "/etc/postfix", "/etc/ssl/private"]

# Los destinos reales bajo /etc de ops/vault-mapa.yaml (y las raíces por defecto del guion):
#   nodo1, nodo2 y copias: /etc/postfix/sasl_passwd (destinos declarados); CT 902: /etc/ssl/private/cert.key.
DESTINOS_REALES_ETC = {"/etc/postfix": "/etc/postfix/sasl_passwd", "/etc/ssl/private": "/etc/ssl/private/cert.key"}
RAICES_POR_DEFECTO_CT = "/opt,/srv,/etc/postfix,/etc/ssl/private"


@pytest.mark.parametrize("raiz", RAICES_SISTEMA)
@pytest.mark.parametrize("nodo", [True, False])
def test_raiz_del_sistema_o_su_padre_no_se_admite(raiz, nodo):
    assert of.raiz_valida(raiz, nodo) is False, (raiz, nodo)


@pytest.mark.parametrize("raiz", RAICES_CONCRETAS)
@pytest.mark.parametrize("nodo", [True, False])
def test_subdirectorios_concretos_se_admiten(raiz, nodo):
    assert of.raiz_valida(raiz, nodo) is True, (raiz, nodo)


@pytest.mark.parametrize("ruta", [
    "/etc/logrotate.d/x", "/etc/apt/sources.list", "/etc/network/interfaces", "/etc/init.d/x",
    "/etc/udev/rules.d/x", "/etc/modprobe.d/x.conf", "/etc/update-motd.d/x", "/etc/sudo.conf", "/etc/vzdump.conf",
    "/usr/local/bin/x", "/usr/local/sbin/x",
])
@pytest.mark.parametrize("nodo", [True, False])
def test_lista_negra_ampliada_con_lo_de_la_revision(ruta, nodo):
    assert of.bloqueada(ruta, nodo=nodo) is True, (ruta, nodo)


@pytest.mark.parametrize("ruta", ["/etc/postfix/sasl_passwd", "/etc/ssl/private/cert.key", "/opt/litellm/.env"])
def test_destinos_reales_no_estan_en_la_lista_negra(ruta):
    assert of.bloqueada(ruta, nodo=False) is False
    assert of.bloqueada(ruta, nodo=True) is False


def test_raices_por_defecto_del_ct_son_validas_y_no_incluyen_etc_entero():
    raices = RAICES_POR_DEFECTO_CT.split(",")
    assert "/etc" not in raices
    assert all(of.raiz_valida(r, False) for r in raices)


def test_destinos_reales_bajo_etc_caben_en_las_raices_por_defecto():
    # Un destino de ops/vault-mapa.yaml bajo /etc tiene que quedar dentro de una raíz por defecto del CT, y el guion
    # tiene que poder escribirlo: `comprobar_limites` (que es lo que aplica el nodo) lo acepta.
    raices = RAICES_POR_DEFECTO_CT.split(",")
    for raiz, destino in DESTINOS_REALES_ETC.items():
        assert raiz in raices, raiz
        assert destino.startswith(raiz + "/")
        of.comprobar_limites({"version": 1, "serie": 1, "nodo": "nodo-a", "cts": {"101": {"ficheros": {destino: "0600"}}}},
                             {"version": 1, "nodo": "nodo-a", "cts": ["101"], "raices": raices, "raices_nodo": []})


def test_raiz_que_en_el_nodo_resuelve_a_etc_se_niega(tmp_path):
    # En el nodo, la raíz se mira también RESUELTA: un enlace de /opt que apunta a /etc no es una raíz válida.
    enlace = tmp_path / "enlace"
    os.symlink("/etc", enlace)
    assert of.raiz_valida(str(enlace), True) is False
