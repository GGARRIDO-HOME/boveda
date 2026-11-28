"""El HEAD de un repo propio lo escribe la bóveda: uno ajeno desancla hasta que el dueño lo acepta.
Un checkout que no es propio (la v1) no se mira."""
import pathlib
import subprocess

from banco_repos import fuente, git, identidad_nueva
from boveda import nuevo as N
from boveda import propio as PR
from boveda.config import Config
from boveda.motor.paquete import MotorPaquete


def _motor(datos: pathlib.Path, estado: pathlib.Path) -> MotorPaquete:
    cfg = Config(modo="taller", datos=datos, estado=estado, sin_tailscale=True,
                 identidad=estado / "identidad.age", cerrojo=estado / "cerrojo", diario=estado)
    return MotorPaquete(cfg)


def _acepta(m: MotorPaquete) -> None:
    e = m.estado_motor()
    m.aceptar_motor(e.head, e.datos_head)
    assert m.estado_motor().anclado


def _commit_ajeno(repo: pathlib.Path, nombre: str) -> str:
    (repo / nombre).write_text("cambio de un agente\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "agente: " + nombre)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def _repo_propio(tmp_path):
    _, pub = identidad_nueva()
    repo = tmp_path / "datos"
    diario = tmp_path / "estado"
    diario.mkdir()
    N.preparar(repo, [pub])
    N.cifrar_vacios(repo)
    N.confirmar(repo, "bóveda: nuevo", diario=diario, por="prueba", creacion=True)
    (repo / "vault/huellas.json").write_text('{"agujas": {}}\n')
    return repo, diario


def test_un_commit_ajeno_en_un_repo_propio_desancla(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    m = _motor(repo, diario)
    _acepta(m)
    head_ajeno = _commit_ajeno(repo, "agente.txt")
    e = m.estado_motor()
    assert not e.anclado
    assert "no lo escribió la bóveda" in e.motivo
    assert head_ajeno[:7] in m.diff_motor()
    _acepta(m)                                   # el dueño lo revisa y lo acepta
    assert m.estado_motor().anclado


def test_un_commit_de_la_boveda_no_desancla(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    m = _motor(repo, diario)
    _acepta(m)
    with m.escritor("prueba"):
        r = m.commit("bóveda: prueba")
    assert r.ok, r.texto
    assert m.estado_motor().anclado, m.estado_motor().motivo
    assert PR.heads_escritos(diario, repo) >= {git(repo, "rev-parse", "HEAD").stdout.strip()}


def test_quitar_la_marca_no_basta(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    m = _motor(repo, diario)
    _acepta(m)
    (repo / "boveda.yaml").write_text("{}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "agente quita la marca")
    e = m.estado_motor()
    assert not e.anclado and "no lo escribió la bóveda" in e.motivo


def test_marca_sin_diario_tambien_se_vigila(tmp_path):
    """Un repo que dice `origen: boveda` a mano (sin diario) no tiene HEAD escritos: el primero se acepta."""
    tmp = tmp_path
    repo = fuente(tmp / "r", identidad_nueva()[1], con_infra=False,
                  extra={"boveda.yaml": "origen: boveda\n"})
    diario = tmp / "estado"
    diario.mkdir()
    m = _motor(repo, diario)
    assert PR.es_propio(diario, repo) and not PR.creado(diario, repo)
    assert not m.estado_motor().anclado
    _acepta(m)
    _commit_ajeno(repo, "agente.txt")
    assert "no lo escribió" in m.estado_motor().motivo


def test_un_checkout_que_no_es_propio_no_se_mira(tmp_path):
    """La v1: sin marca y sin diario. Los commits de los agentes no desancla."""
    repo = fuente(tmp_path / "v1", identidad_nueva()[1], con_infra=False)
    diario = tmp_path / "estado"
    diario.mkdir()
    m = _motor(repo, diario)
    _acepta(m)
    _commit_ajeno(repo, "agente.txt")
    assert m.estado_motor().anclado
    assert not PR.es_propio(diario, repo)


def _commit_de_la_boveda(repo, diario, nombre: str) -> str:
    """Un commit que escribe la bóveda: lo registra en el diario como su HEAD."""
    h = _commit_ajeno(repo, nombre)
    PR.registrar_head(diario, repo, h, "prueba")
    return h


def test_un_reset_a_un_head_antiguo_de_la_boveda_no_se_acepta(tmp_path):
    """`git reset --hard` a un HEAD que la bóveda escribió alguna vez (antes de una rotación) NO es el dato
    vigente: el motor no lo acepta en silencio."""
    repo, diario = _repo_propio(tmp_path)
    antiguo = git(repo, "rev-parse", "HEAD").stdout.strip()
    vigente = _commit_de_la_boveda(repo, diario, "rotacion.txt")
    m = _motor(repo, diario)
    m.aceptar_motor(m.estado_motor().head, vigente)
    assert m.estado_motor().anclado
    git(repo, "reset", "-q", "--hard", antiguo)
    e = _motor(repo, diario).estado_motor()
    assert not e.anclado


def test_head_aceptable_solo_el_ultimo_o_un_descendiente_registrado(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    b = _commit_de_la_boveda(repo, diario, "b.txt")
    c = _commit_de_la_boveda(repo, diario, "c.txt")
    assert PR.head_aceptable(diario, repo, c)                 # el último registrado
    assert not PR.head_aceptable(diario, repo, b)             # escrito alguna vez, pero no el vigente
    d = _commit_ajeno(repo, "d.txt")                          # un descendiente que la bóveda NO escribió
    assert not PR.head_aceptable(diario, repo, d)
    PR.registrar_head(diario, repo, d, "prueba")               # ahora sí lo escribió: es el vigente
    assert PR.head_aceptable(diario, repo, d)
    assert not PR.head_aceptable(diario, repo, c)             # volver atrás ya no vale


def test_reset_al_ancla_tras_commits_de_la_boveda_no_se_acepta(tmp_path):
    """El ancla está en A (aceptada). La bóveda registra B y C. Un `git reset --hard A` vuelve a A, que ES el
    ancla, sin que nadie acepte nada en medio: el motor NO lo acepta en silencio."""
    repo, diario = _repo_propio(tmp_path)
    a = git(repo, "rev-parse", "HEAD").stdout.strip()
    m = _motor(repo, diario)
    m.aceptar_motor(m.estado_motor().head, m.estado_motor().datos_head)
    assert _motor(repo, diario).estado_motor().anclado
    _commit_de_la_boveda(repo, diario, "b.txt")
    _commit_de_la_boveda(repo, diario, "c.txt")
    git(repo, "reset", "-q", "--hard", a)
    assert not _motor(repo, diario).estado_motor().anclado


def test_aceptar_un_head_ajeno_lo_registra_como_vigente(tmp_path):
    """El dueño acepta en Salud un commit ajeno: pasa a ser el último HEAD propio registrado (y el ancla)."""
    repo, diario = _repo_propio(tmp_path)
    ajeno = _commit_ajeno(repo, "agente.txt")
    m = _motor(repo, diario)
    assert not m.estado_motor().anclado
    _acepta(m)
    assert PR.ultimo_head(diario, repo) == ajeno


def test_retroceso_a_un_head_propio_anterior_lo_dice_en_el_parche(tmp_path):
    """0.2.1: un HEAD que la bóveda escribió, pero anterior al ancla, es un retroceso. El parche lo dice; antes,
    la cabecera no salía y el parche podía parecer el de un cambio nuevo."""
    repo, diario = _repo_propio(tmp_path)
    antiguo = git(repo, "rev-parse", "HEAD").stdout.strip()
    vigente = _commit_de_la_boveda(repo, diario, "rotacion.txt")
    m = _motor(repo, diario)
    m.aceptar_motor(m.estado_motor().head, vigente)
    assert m.estado_motor().anclado
    assert antiguo in PR.heads_escritos(diario, repo)
    git(repo, "reset", "-q", "--hard", antiguo)
    texto = _motor(repo, diario).diff_motor()
    assert "RETROCEDIDO" in texto and antiguo[:12] in texto and vigente[:12] in texto


def test_retroceso_sin_ficheros_vigilados_no_da_una_lista_vacia(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    antiguo = git(repo, "rev-parse", "HEAD").stdout.strip()
    notas = _commit_de_la_boveda(repo, diario, "notas-no-vigiladas.txt")   # fuera de lo que se vigila
    m = _motor(repo, diario)
    m.aceptar_motor(m.estado_motor().head, notas)
    assert m.estado_motor().anclado
    git(repo, "reset", "-q", "--hard", antiguo)
    texto = _motor(repo, diario).diff_motor()
    assert texto.strip() != ""
    assert "RETROCEDIDO" in texto and "ningún fichero vigilado" in texto


def test_un_avance_propio_no_se_marca_como_retroceso(tmp_path):
    repo, diario = _repo_propio(tmp_path)
    m = _motor(repo, diario)
    _acepta(m)
    _commit_de_la_boveda(repo, diario, "nuevo.txt")
    assert "RETROCEDIDO" not in _motor(repo, diario).diff_motor()
