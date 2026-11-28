"""031-nodo (N-C4): /run, /dev, /proc, /sys y /var/lib no son raíces; /run/systemd, /etc/default, /etc/rc.local,
/var/lib/dpkg y /var/lib/pve-cluster están en la lista negra del nodo. Revisión de la 0.3.0, ronda 3.

Qué entra y por qué (cada entrada, con su razón):
- /run, /dev, /proc, /sys: sistemas de ficheros del núcleo y de systemd. Una raíz ahí abre sockets, nodos de dispositivo
  y el estado de los servicios. Van en DIRECTORIOS_SISTEMA (no admiten raíz ni padre de una entrada concreta).
- /var/lib: el estado de paquetes y servicios. Como raíz abriría /var/lib/dpkg, /var/lib/pve-cluster y todo lo demás.
  Va en DIRECTORIOS_SISTEMA. Sus subdirectorios concretos siguen admitidos, como cualquier otro.
- /run/systemd: unidades transitorias de systemd, que root ejecuta. Lista negra (nodo y CT).
- /etc/default: los init.d de Debian lo cargan con `.` como shell, como root. Equivale a /etc/init.d, que ya está
  bloqueado. Lista negra (nodo y CT).
- /etc/rc.local: se ejecuta como root al arrancar. Lista negra (nodo y CT).
- /var/lib/dpkg: la base de paquetes; sus guiones (`*.postinst` y similares) se ejecutan con la siguiente operación de
  apt o dpkg. Lista negra (nodo y CT).
- /var/lib/pve-cluster: el sistema de ficheros del clúster (config.db de pmxcfs). Solo en el nodo. Lista negra del nodo.
"""
import pytest

from boveda.conectores import orden_forzada as of

RAICES_SISTEMA_NUEVAS = ["/run", "/dev", "/proc", "/sys", "/var/lib"]
RAICES_BLOQUEADAS_NUEVAS = ["/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster"]


@pytest.mark.parametrize("raiz", RAICES_SISTEMA_NUEVAS)
@pytest.mark.parametrize("nodo", [True, False])
def test_directorio_del_sistema_no_es_raiz(raiz, nodo):
    assert not of.raiz_valida(raiz, nodo)


@pytest.mark.parametrize("raiz", ["/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster"])
def test_entrada_nueva_de_la_lista_negra_del_nodo_no_es_raiz(raiz):
    assert not of.raiz_valida(raiz, True)


@pytest.mark.parametrize("raiz", ["/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg"])
def test_entrada_nueva_de_la_lista_negra_de_los_ct_no_es_raiz(raiz):
    assert not of.raiz_valida(raiz, False)


def test_subdirectorios_concretos_siguen_admitidos():
    # Lo que no es sistema ni está bloqueado sigue siendo una raíz válida: no se cierra de más.
    for raiz in ["/opt/litellm", "/etc/postfix", "/etc/ssl/private", "/var/lib/boveda", "/srv/datos"]:
        assert of.raiz_valida(raiz, False), raiz
        assert of.raiz_valida(raiz, True), raiz
    # 0.3.2 (B3): /run se veta entero en el nodo; en un CT sigue siendo una raíz válida como cualquier otra.
    assert of.raiz_valida("/run/lock/x", False)
    assert not of.raiz_valida("/run/lock/x", True)


def test_padres_de_las_entradas_nuevas_no_son_raiz():
    # /run es padre de /run/systemd; /etc lo es de /etc/default; /var lo es de /var/lib: ninguno se admite.
    for raiz in ["/run", "/etc", "/var", "/var/lib", "/"]:
        assert not of.raiz_valida(raiz, True), raiz


@pytest.mark.parametrize("ruta", ["/etc/default/cron", "/etc/default", "/etc/rc.local",
                                  "/run/systemd/system/x.service", "/var/lib/dpkg/status",
                                  "/var/lib/pve-cluster/config.db"])
def test_lista_negra_del_nodo_cubre_las_rutas_nuevas(ruta):
    assert of.bloqueada(ruta, nodo=True)


@pytest.mark.parametrize("ruta", ["/etc/default/cron", "/etc/rc.local", "/run/systemd/system/x.service",
                                  "/var/lib/dpkg/status"])
def test_lista_negra_de_los_ct_cubre_las_rutas_nuevas(ruta):
    assert of.bloqueada(ruta, nodo=False)


def test_rutas_de_la_lista_negra_que_ya_estaban_siguen_igual():
    assert of.bloqueada("/etc/apt/sources.list", nodo=True)
    assert not of.bloqueada("/etc/postfix/sasl_passwd", nodo=True)
    assert not of.bloqueada("/var/lib/boveda/x", nodo=False)
