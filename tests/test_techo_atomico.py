"""El techo diario de propuestas es ATÓMICO (0.2.1): se comprueba dentro del cerrojo de `Almacen.crear_propuesta`,
en el mismo paso que cuenta la propuesta. Antes se comprobaba fuera, y dos peticiones a la vez pasaban las dos.

Prueba con hilos: veinte peticiones simultáneas contra un techo de cinco. Tienen que entrar cinco, y las quince
restantes, 429 (TechoAlcanzado), sin que el conteo del día pase del techo."""
import threading

import pytest

from boveda import agentes as AG


@pytest.fixture
def almacen(tmp_path, reloj):
    a = AG.Almacen(tmp_path / "estado", reloj)
    a._clave_ids()                       # la clave de los identificadores, antes de los hilos
    return a


def test_techo_se_cumple_con_peticiones_simultaneas(almacen):
    testigo, _ = almacen.crear_testigo("agente-uno", "proponer")
    n, techo = 20, 5
    barrera = threading.Barrier(n)
    resultados = []
    cerrojo = threading.Lock()

    def proponer():
        barrera.wait()                   # todas a la vez
        try:
            almacen.crear_propuesta(testigo, "rotacion", {"secreto": "api_token"}, "motivo", valor=False,
                                    maximo=999, techo=techo)
            r = "ok"
        except AG.TechoAlcanzado:
            r = "techo"
        with cerrojo:
            resultados.append(r)

    hilos = [threading.Thread(target=proponer) for _ in range(n)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert resultados.count("ok") == techo, resultados
    assert resultados.count("techo") == n - techo
    assert almacen.del_dia(testigo["id"]) == techo
    assert len(almacen.propuestas(testigo["id"])) == techo


def test_el_rechazo_por_techo_no_cuenta_como_intento(almacen):
    testigo, _ = almacen.crear_testigo("agente-dos", "proponer")
    for _ in range(2):
        almacen.crear_propuesta(testigo, "rotacion", {"secreto": "api_token"}, "m", valor=False, maximo=9, techo=2)
    with pytest.raises(AG.TechoAlcanzado):
        almacen.crear_propuesta(testigo, "rotacion", {"secreto": "api_token"}, "m", valor=True, maximo=9, techo=2)
    t = next(x for x in almacen.testigos() if x["id"] == testigo["id"])
    assert t["intentos"] == 2 and t["aciertos"] == 0, "un valor rechazado por techo no cuenta como acierto"


def test_sin_techo_el_comportamiento_es_el_de_siempre(almacen):
    testigo, _ = almacen.crear_testigo("agente-tres", "proponer")
    for _ in range(4):
        almacen.crear_propuesta(testigo, "rotacion", {"secreto": "api_token"}, "m", valor=False, maximo=9)
    assert almacen.del_dia(testigo["id"]) == 4
