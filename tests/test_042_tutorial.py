"""0.4.2: el asistente de instalación en modo tutorial. Cada paso dice en qué paso estás, qué hace y por qué, y lleva
al siguiente; «Datos» ofrece las tres opciones (nueva, un repo propio que ya tienes e importar) y, si la identidad no
abre el repo, enseña también la clave de rescate."""
from banco_repos import identidad_nueva
from boveda import instalacion as INS
from boveda import nuevo as N
from test_instalacion import LOGIN, entrar, pedir
from test_instalacion_pasos import FRASE, _con_identidad, app, ayudante, base, cfg, paso  # noqa: F401  (fixtures)


def _html(c, nombre):
    r = pedir(c, "get", f"/instalar/pasos/{nombre}", LOGIN)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_cada_paso_dice_cual_es_y_que_hace(app, ayudante):
    c = entrar(app, ayudante)
    total = len(INS.PASOS)
    for n, p in enumerate(INS.PASOS, start=1):
        html = _html(c, p.nombre)
        assert f"Paso {n} de {total}" in html, p.nombre
        assert "Qué hace:" in html, f"el paso {p.nombre} no explica qué hace"


def test_la_lista_dice_para_que_es_cada_paso(app, ayudante):
    c = entrar(app, ayudante)
    html = pedir(c, "get", "/instalar/pasos", LOGIN).get_data(as_text=True)
    for p in INS.PASOS:
        assert INS.RESUMEN_DE_PASOS[p.nombre] in html, p.nombre


def test_el_siguiente_solo_aparece_con_el_paso_hecho(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    assert "Siguiente: Pimienta" not in _html(c, "datos")
    r = paso(c, "datos", modo="nueva")
    assert r.status_code == 200 and "Siguiente: Pimienta" in r.get_data(as_text=True)


def test_datos_sin_repo_ofrece_las_tres_opciones_con_tus_claves(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    html = _html(c, "datos")
    claves = INS.leer_claves(cfg)
    assert "1. Empezar de cero" in html and "Crear bóveda nueva" in html
    # 0.6.0: la opción 2 se hace en la web (dirección, clave de la bóveda y huella), sin consola ni conectar-datos.sh.
    assert "2. Ya tengo un repo de datos" in html and 'value="remoto-ver"' in html and "conectar-datos.sh" not in html
    assert "3. Vengo de un vault" in html and "boveda importar" in html
    assert claves["humana"] in html and claves["rescate"] in html, "importar cifra para la identidad y el rescate"
    assert "name=\"modo\" value=\"conectar\"" not in html


def test_datos_con_repo_solo_pide_comprobar(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    _, otra = identidad_nueva()
    N.preparar(cfg.datos, [otra])
    N.cifrar_vacios(cfg.datos)
    html = _html(c, "datos")
    assert "Comprobar acceso" in html and "Crear bóveda nueva" not in html


def test_sin_acceso_enseña_tambien_la_clave_de_rescate(app, ayudante, cfg):
    c = _con_identidad(app, ayudante)
    _, otra = identidad_nueva()
    N.preparar(cfg.datos, [otra])
    N.cifrar_vacios(cfg.datos)
    html = paso(c, "datos", modo="conectar").get_data(as_text=True)
    claves = INS.leer_claves(cfg)
    assert claves["humana"] in html and claves["rescate"] in html
    # 0.6.0: el cambio se sube a la copia remota y «Comprobar acceso» lo trae solo: sin `git -C … pull` en consola.
    assert "sops updatekeys" in html and "Sube el cambio a la copia remota" in html and "git -C" not in html


def test_instalando_no_sale_el_aviso_de_solo_lectura_sino_el_del_asistente(base, ayudante):
    """Visto en la primera instalación real: la página de poner contraseña decía «Modo solo lectura: todavía no hay
    bóveda: créala en Arranque», que en producción no existe. Instalando, se dice que se sigue en el asistente."""
    from boveda.app import create_app
    from test_instalacion import Reloj, config_instalacion
    from boveda import acceso as AC
    cfg = config_instalacion(base, ayudante, acceso="clave")
    c = create_app(cfg, reloj=Reloj()).test_client()
    testigo = AC.Almacen(cfg.estado).crear_enlace("ana", 15)
    r = pedir(c, "get", f"/acceso/enlace?t={testigo}", LOGIN)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Modo solo lectura" not in html and "créala en Arranque" not in html
    assert "Instalación en curso" in html and 'href="/instalar/"' in html


def test_instalando_al_poner_la_contrasena_va_al_asistente(base, ayudante):
    """0.4.3: tras poner la contraseña, la web lleva directo a /instalar/ (antes, a la cuenta, sin saber qué seguía)."""
    from boveda import acceso as AC
    from boveda.app import create_app
    from test_instalacion import Reloj, config_instalacion, csrf_de
    cfg = config_instalacion(base, ayudante, acceso="clave")
    c = create_app(cfg, reloj=Reloj()).test_client()
    testigo = AC.Almacen(cfg.estado).crear_enlace("ana", 15)
    html = pedir(c, "get", f"/acceso/enlace?t={testigo}", LOGIN).get_data(as_text=True)
    clave = "contraseña larga de prueba"
    r = pedir(c, "post", "/acceso/enlace", LOGIN,
              data={"_csrf": csrf_de(html), "t": testigo, "contrasena": clave, "repetida": clave})
    assert r.status_code == 302 and r.headers["Location"].endswith("/instalar/")
