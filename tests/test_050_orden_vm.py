"""0.5: la orden forzada llega a VM por el agente de QEMU, acepta «todos los guest menos los excluidos» y tiene cuatro
verbos de solo lectura (inventario, buscar, leer_adoptar, huellas_copias). El sobre de `qm guest exec` del banco es
el que dio PVE 9.2 en el ensayo de nodo5 (tests/orden_fakes.py, QM)."""
import hashlib
import json
import pathlib

import pytest

from orden_fakes import Banco
from boveda.conectores import orden_forzada as of


@pytest.fixture
def banco(tmp_path):
    b = Banco(tmp_path)
    b.cfg["cts"]["130"] = {"ficheros": {b.p("opt/vm/.env"): "0600"}}
    (b.raiz / "opt/vm").mkdir()
    (b.raiz / "opt/vm").chmod(0o755)
    b.escribir_config()
    return b


def sha(x: bytes) -> str:
    return hashlib.sha256(x).hexdigest()


def llamadas(banco, nombre):
    return [e[1:] for e in banco.ejecutado() if e[0] == nombre]


# ── VM por qm guest exec ──────────────────────────────────────────────────────

def test_escribir_y_leer_en_una_vm_va_por_qm_guest_exec(banco):
    ruta = banco.p("opt/vm/.env")
    rc, out, err = banco.orden(f"escribir 130 {ruta} 0600 nuevo - 20260101-010101", entrada=b"CLAVE=secreta-vm\n")
    assert rc == 0, err
    assert pathlib.Path(ruta).read_bytes() == b"CLAVE=secreta-vm\n"
    qm = llamadas(banco, "qm")
    assert qm and qm[0][:3] == ["guest", "exec", "130"] and "--pass-stdin" in qm[0]
    corte = qm[0].index("--")
    assert qm[0][corte + 1:corte + 5] == ["timeout", "-k", "5", str(of.TIEMPO_VM)]   # nada se queda vivo en la VM
    assert not llamadas(banco, "pct")
    assert all("secreta-vm" not in " ".join(a) for a in qm)                           # el valor nunca en argv
    banco.limpiar_log()
    rc, out, err = banco.orden(f"leer 130 {ruta}")
    assert rc == 0 and out == b"CLAVE=secreta-vm\n", err
    leer = llamadas(banco, "qm")[0]
    assert "--pass-stdin" in leer and of.GUION_LEER.strip() not in leer            # 0.5.2: el guion, por stdin


def test_en_una_vm_ningun_argumento_largo_y_el_guion_por_stdin(banco):
    """Prueba real en nodo5 (2026-11-26): un argumento de 5.000 caracteres en `qm guest exec` falla con «QEMU guest agent
    is not running» y el guion de escribir mide unos 5.000. El doble de qm tiene ese tope (1000)."""
    assert len(of.GUION_ESCRIBIR) > 1000
    ruta = banco.p("opt/vm/.env")
    rc, out, err = banco.orden(f"escribir 130 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == 0, err
    for a in llamadas(banco, "qm"):
        assert max(len(x) for x in a) < 300 and "GUION" not in " ".join(a)
    argv = of.argv_de("130", "vm", of.GUION_ESCRIBIR, ["x"])
    assert of.ARRANQUE_VM in argv and str(len(of.guion_vm(of.GUION_ESCRIBIR))) in argv


def test_el_arranque_de_la_vm_no_ejecuta_un_guion_cortado(tmp_path):
    """Si llegan menos bytes de los anunciados, no se ejecuta nada (sale con 6)."""
    import subprocess
    marca = tmp_path / "hecho"
    guion = f"touch {marca}; echo hecho".encode()
    r = subprocess.run(["sh", "-c", of.ARRANQUE_VM, "_", str(len(guion) + 5)], input=guion, capture_output=True)
    assert r.returncode == 6 and not marca.exists()
    r = subprocess.run(["sh", "-c", of.ARRANQUE_VM, "_", str(len(guion)), "arg"], input=guion + b"resto", capture_output=True)
    assert r.returncode == 0 and marca.exists() and r.stdout == b"hecho\n"
    g = b'echo "$1"; cat'
    r = subprocess.run(["sh", "-c", of.ARRANQUE_VM, "_", str(len(g)), "a1"], input=g + b"VALOR=x\n", capture_output=True)
    assert r.returncode == 0 and r.stdout == b"a1\nVALOR=x\n"                 # dd no se come el valor que va detrás


def test_el_codigo_de_salida_de_la_vm_se_respeta(banco):
    rc, out, err = banco.orden(f"leer 130 {banco.p('opt/vm/.env')}")
    assert rc == of.NO_EXISTE, err                                                    # el guion sale con 3


@pytest.mark.parametrize("fallo, codigo", [("qm_sin_terminar", of.FALLO), ("qm_basura", of.FALLO),
                                           ("qm_falla", of.FALLO), ("qm_cortada", of.DEMASIADA)])
def test_un_sobre_raro_de_la_vm_es_un_fallo(banco, fallo, codigo):
    ruta = banco.p("opt/vm/.env")
    pathlib.Path(ruta).write_text("A=1\n")
    banco.fijar(**{fallo: True})
    rc, out, err = banco.orden(f"leer 130 {ruta}")
    assert rc == codigo, err
    assert out == b""


def test_sobre_vm_exige_proceso_terminado_con_codigo():
    assert of.sobre_vm(json.dumps({"exitcode": 0, "exited": 1, "out-data": "x"}).encode(), 10) == (0, b"x")
    for malo in ({"pid": 1}, {"exited": 1}, {"exitcode": True, "exited": 1}, {"exitcode": 0, "exited": 0}, []):
        with pytest.raises(of.Parada):
            of.sobre_vm(json.dumps(malo).encode(), 10)
    with pytest.raises(of.Parada) as e:
        of.sobre_vm(json.dumps({"exitcode": 0, "exited": 1, "out-data": "x" * 11}).encode(), 10)
    assert e.value.codigo == of.DEMASIADA


# ── límites: «todos» menos los excluidos, y el guest tiene que ser de este nodo ─

def test_un_guest_que_no_es_de_este_nodo_se_rechaza_sin_ejecutar(banco):
    banco.limites["cts"] = "todos"
    banco.cfg["cts"]["777"] = {"ficheros": {banco.p("opt/app/x.env"): "0600"}}
    banco.escribir_config()
    rc, out, err = banco.orden(f"leer 777 {banco.p('opt/app/x.env')}")
    assert rc == of.RECHAZO and banco.ejecutado() == []


def test_todos_menos_los_excluidos(banco):
    banco.limites.update(cts="todos", excluidos=["201"])
    banco.escribir_config()
    rc, _, err = banco.orden(f"leer 201 {banco.p('opt/app/.env')}")
    assert rc == of.RECHAZO and banco.ejecutado() == [], err
    pathlib.Path(banco.p("opt/vm/.env")).write_text("A=1\n")
    assert banco.orden(f"leer 130 {banco.p('opt/vm/.env')}")[0] == 0


def test_validar_limites_v05():
    base = {"version": 1, "nodo": "nodo5", "raices": ["/opt"], "raices_nodo": []}
    assert of.validar_limites({**base, "cts": "todos", "excluidos": ["140"]})
    for malo in ({"cts": "algunos"}, {"cts": "todos", "excluidos": "140"}, {"cts": "todos", "excluidos": ["x"]},
                 {"cts": "todos", "pve": "relativa"}):
        with pytest.raises(of.ConfiguracionNoValida):
            of.validar_limites({**base, **malo})


def test_una_configuracion_con_un_guest_excluido_no_cabe():
    lim = {"version": 1, "nodo": "nodo5", "cts": "todos", "excluidos": ["140"], "raices": ["/opt"], "raices_nodo": []}
    of.comprobar_limites({"version": 1, "cts": {"199": {"ficheros": {"/opt/a/.env": "0600"}}}}, lim)
    with pytest.raises(of.ConfiguracionNoValida):
        of.comprobar_limites({"version": 1, "cts": {"140": {"ficheros": {"/opt/a/.env": "0600"}}}}, lim)


# ── inventario ────────────────────────────────────────────────────────────────

def test_inventario_lista_ct_y_vm_con_su_agente(banco):
    rc, out, err = banco.orden("inventario nodo")
    assert rc == 0, err
    g = {x["id"]: x for x in json.loads(out)["guests"]}
    assert g["201"] == {"id": "201", "tipo": "ct", "nombre": "ct201", "estado": "running", "permitido": True,
                        "nivel": "secretos"}         # 0.9.1: el nivel de cada guest
    assert g["129"]["estado"] == "stopped"
    assert g["130"] == {"id": "130", "tipo": "vm", "nombre": "pdm", "estado": "running", "permitido": True,
                        "agente": "responde", "nivel": "secretos"}
    banco.fijar(agente_responde=False)
    assert json.loads(banco.orden("inventario nodo")[1])["guests"][-1]["agente"] == "activado"


def test_inventario_solo_va_al_nodo(banco):
    assert banco.orden("inventario 201")[0] == of.RECHAZO


def test_inventario_marca_lo_excluido(banco):
    banco.limites.update(cts="todos", excluidos=["129"])
    banco.escribir_config()
    g = {x["id"]: x for x in json.loads(banco.orden("inventario nodo")[1])["guests"]}
    assert g["129"]["permitido"] is False and g["201"]["permitido"] is True


# ── buscar y leer_adoptar ─────────────────────────────────────────────────────

def test_buscar_da_rutas_sin_contenidos(banco):
    pathlib.Path(banco.p("opt/app/.env")).write_text("TOKEN=valor-que-no-sale\n")
    pathlib.Path(banco.p("opt/app/nota.txt")).write_text("no es de configuración\n")
    rc, out, err = banco.orden("buscar 201")
    assert rc == 0, err
    texto = out.decode()
    assert banco.p("opt/app/.env") in texto and "nota.txt" not in texto and "valor-que-no-sale" not in texto
    for linea in texto.splitlines():
        tam, fecha, ruta = linea.split(" ", 2)
        assert tam.isdigit() and fecha.isdigit() and ruta.startswith(str(banco.raiz) + "/")


def test_buscar_en_una_vm_y_no_en_el_nodo(banco):
    pathlib.Path(banco.p("opt/vm/.env")).write_text("A=1\n")
    rc, out, err = banco.orden("buscar 130")
    assert rc == 0 and banco.p("opt/vm/.env") in out.decode(), err
    assert banco.orden("buscar nodo")[0] == of.RECHAZO


def test_filtrar_busqueda_quita_lo_raro():
    salida = b"10 1700000000 /opt/a/.env\nbasura\n10 x /opt/b/.env\n10 1 /srv/fuera/.env\n10 1 /opt/../etc/shadow\n"
    assert of.filtrar_busqueda(salida, ["/opt"]) == b"10 1700000000 /opt/a/.env\n"


def test_leer_adoptar_dentro_de_las_carpetas(banco):
    ruta = banco.p("opt/app/otra.env")
    pathlib.Path(ruta).write_text("X=1\n")
    rc, out, err = banco.orden(f"leer_adoptar 201 {ruta}")
    assert rc == 0 and out == b"X=1\n", err
    assert "leer_adoptar" in banco.registro_texto() and "X=1" not in banco.registro_texto()


def test_leer_adoptar_fuera_de_las_carpetas_se_rechaza(banco):
    banco.limites["raices"] = [banco.p("opt")]
    banco.escribir_config()
    for ruta in ("/etc/shadow", banco.p("var/www/config.php")):
        rc, out, err = banco.orden(f"leer_adoptar 201 {ruta}")
        assert rc == of.RECHAZO and banco.ejecutado() == [], (ruta, err)


# ── huellas de copias ─────────────────────────────────────────────────────────

def test_huellas_copias_dice_donde_esta_un_valor_sin_sacarlo(banco):
    pathlib.Path(banco.p("opt/app/.env")).write_text('API_TOKEN="supersecreto-1"\nOTRA=nada-que-ver\n')
    pathlib.Path(banco.p("var/www/config.php")).write_text("$clave = 'supersecreto-1';\n")
    pedidas = f"{sha(b'supersecreto-1')}\n{sha(b'no-esta-en-ningun-sitio')}\n".encode()
    rc, out, err = banco.orden("huellas_copias 201", entrada=pedidas)
    assert rc == 0, err
    lineas = out.decode().splitlines()
    assert lineas[-1] == "COMPLETO"
    donde = {l.split(" ", 1)[1] for l in lineas[:-1]}
    assert banco.p("opt/app/.env") in donde
    assert all(l.split(" ", 1)[0] == sha(b"supersecreto-1") for l in lineas[:-1])
    assert b"supersecreto" not in out and b"nada-que-ver" not in out


def test_huellas_copias_exige_huellas_validas(banco):
    for malo in (b"", b"no-es-hex\n", ("a" * 64 + "\n").encode() * (of.TOPE_HUELLAS + 1)):
        assert banco.orden("huellas_copias 201", entrada=malo)[0] == of.RECHAZO


def test_huellas_copias_en_el_nodo_no_falla(banco):
    rc, out, err = banco.orden("huellas_copias nodo", entrada=(sha(b"x" * 8) + "\n").encode())
    assert rc == 0 and out.decode().splitlines()[-1] == "COMPLETO", err


def test_trozos_de_configuracion():
    t = of.trozos('A="valor-uno"\nclave: valor-dos,\n# comentario-largo\n  tres-palabras aqui-va-otra  \ncorto=ab\n')
    assert {"valor-uno", "valor-dos", "aqui-va-otra", "tres-palabras"} <= t
    assert "comentario-largo" not in t and "ab" not in t


def test_cosecha_incompleta_se_dice():
    import base64
    s = b"#F:/opt/a/.env\n" + base64.b64encode(b"K=secreto-largo\n") + b"\n#MAS\n"
    out = of.huellas_en_cosecha(s, {sha(b"secreto-largo")}).decode().splitlines()
    assert out == [f"{sha(b'secreto-largo')} /opt/a/.env", "INCOMPLETO"]


# ── el cliente (operaciones.Orden y elegir.OrdenFirmada) ─────────────────────

from boveda.conectores import elegir as EL                     # noqa: E402
from boveda.conectores import operaciones as op                # noqa: E402
from boveda.motor import datos as D                            # noqa: E402


def cliente(banco, topo=None):
    topo = topo or D.Topologia(nodo_por_defecto="nodo1")
    con = {"nodo1": op.Conexion(host="nodo1", clave=banco.raiz / "clave", known_hosts=banco.raiz / "kh",
                               ssh=str(banco.ssh_falso()))}
    return op.Orden(con, topo)


def test_cliente_inventario_buscar_leer_y_huellas(banco):
    o = cliente(banco)
    g = {x["id"]: x for x in o.inventario("nodo1")}
    assert g["130"]["tipo"] == "vm" and g["130"]["agente"] == "responde" and g["201"]["tipo"] == "ct"
    ruta = banco.p("opt/app/.env")
    pathlib.Path(ruta).write_text("TOKEN=valor-largo-1\n")
    assert ruta in [r for r, _, _ in o.buscar(o.en_ct(201))]
    assert o.leer_adoptar(o.en_ct(201), ruta) == b"TOKEN=valor-largo-1\n"
    res, completo = o.huellas_copias(o.en_ct(201), [sha(b"valor-largo-1")])
    assert completo and res == [(sha(b"valor-largo-1"), ruta)]
    with pytest.raises(op.OrdenRechazada):
        o.huellas_copias(o.en_ct(201), ["no-hex"])


def test_cliente_escribe_en_una_vm(banco):
    o = cliente(banco)
    e = o.escribir(o.en_ct(130), banco.p("opt/vm/.env"), b"A=uno-dos-tres\n", modo="0600", previo="nuevo")
    assert e.huella == sha(b"A=uno-dos-tres\n")
    assert any(x[0] == "qm" for x in banco.ejecutado())


def test_con_un_nodo_conectado_una_maquina_con_nombre_va_por_ssh(banco, tmp_path, monkeypatch):
    """0.5: el hueco de la 0.4.15. Antes, con nodos conectados, `ct: web1` fallaba («un CT es un número»)."""
    topo = D.Topologia(nodo_por_defecto="nodo1", maquinas={"este": D.Maquina(local=True)})
    con = {"nodo1": op.Conexion(host="nodo1", clave=banco.raiz / "clave", known_hosts=banco.raiz / "kh",
                               ssh=str(banco.ssh_falso()))}
    o = EL.OrdenFirmada(con, topo, tmp_path)
    monkeypatch.delenv("BOVEDA_FIRMAR_NODOS", raising=False)
    destino = tmp_path / "app" / ".env"
    destino.parent.mkdir()
    lugar = o.lugar("este")
    assert lugar == op.Lugar("este", "nodo")
    o.escribir(lugar, str(destino), b"K=local-valor\n", modo="0600", previo="nuevo")
    assert destino.read_bytes() == b"K=local-valor\n"
    assert not [x for x in banco.ejecutado() if x[0] == "ssh"]       # no pasó por la orden del nodo
    assert o.lugar(201) == op.Lugar("nodo1", "201")                    # un guest sigue yendo por el nodo


# ── revisión de seguridad de la 0.5 ──────────────────────────────────────────

def test_leer_adoptar_no_sigue_un_enlace_intermedio(banco, tmp_path):
    """H1: `/opt/x` -> fuera de las raíces; `leer_adoptar CT /opt/x/secreto` pasaba la comprobación por forma."""
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "shadow").write_text("root:hash\n")
    (banco.raiz / "opt" / "enlace").symlink_to(fuera)
    rc, out, err = banco.orden(f"leer_adoptar 201 {banco.p('opt/enlace/shadow')}")
    assert rc == of.COMPROBACION and out == b"", err


def test_la_cosecha_hostil_no_se_cree(banco):
    import base64
    secreto = b"K=secreto-largo\n"
    b64 = base64.b64encode(secreto).decode()
    h = sha(b"secreto-largo")
    hostil = (f"#D:{'x' * 5000}\n{b64}\n#F:/etc/shadow\n{b64}\n#F:/opt/a/.env\n{b64}\n"
              f"#F:/opt/b/.env\n{'A' * (of.COSECHA_FICHERO * 2)}\n").encode()
    out = of.huellas_en_cosecha(hostil, {h}, ["/opt"]).decode().splitlines()
    assert out == [f"{h} /opt/a/.env", "INCOMPLETO"]


def test_huellas_copias_queda_en_el_registro_con_cuantas(banco):
    banco.orden("huellas_copias 201", entrada=(sha(b"x" * 8) + "\n" + sha(b"y" * 8) + "\n").encode())
    assert "n=2" in banco.registro_texto()


def test_un_id_con_cero_delante_no_es_un_guest(banco):
    banco.limites["cts"] = "todos"
    banco.escribir_config()
    assert banco.orden("buscar 0201")[0] == of.RECHAZO and banco.ejecutado() == []


def test_el_error_del_cliente_lleva_el_motivo_del_nodo():
    """0.5.2: en nodo5, la entrega decía «código 4» y el nodo había dicho «qm guest exec falló (¿agente parado?)»."""
    from boveda.conectores import operaciones as OP
    assert OP.motivo_del_nodo(b"orden forzada: qm guest exec fall\xc3\xb3 (\xc2\xbfagente parado?)\n") == \
        "qm guest exec falló (¿agente parado?)"
    assert OP.motivo_del_nodo(b"Warning: banner\norden forzada: rechazada: ruta no permitida\n") == "rechazada: ruta no permitida"
    assert OP.motivo_del_nodo(b"otra cosa\n") == "" and OP.motivo_del_nodo(None) == ""
    raro = OP.motivo_del_nodo(b"orden forzada: \x1b[31m<script>x</script>" + b"a" * 500)
    assert "\x1b" not in raro and "<" not in raro and len(raro) <= 160
