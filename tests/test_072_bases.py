"""0.7.2, contraseñas de bases de datos por las operaciones (`postgres_rol`, `postgres_probar`, `mysql_usuario`,
`mysql_probar` de boveda/conectores/orden_forzada.py): el receptor de verdad, en modo máquina, con un `psql`, un `su`,
un `docker` y un `mysql` falsos que guardan la contraseña en un fichero. Y los roles que la configuración firmada deja
tocar (operaciones.construir, desde `bases_de_datos` de boveda.yaml)."""
import hashlib
import io
import json
import os

import pytest

from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of

CLAVE = b"NuevaClave0123456789abcdef"

PSQL = r'''#!/bin/sh
# psql falso: la contraseña del rol vive en $ESTADO/pg (una por fichero, sin rol: el que se rote).
sql=""
while [ $# -gt 0 ]; do
  case "$1" in -c|-tAc) sql=$2; shift;; esac
  shift
done
[ -n "$sql" ] || sql=$(cat)
case "$sql" in
  *"select md5"*) [ -f "$ESTADO/pg" ] && md5sum < "$ESTADO/pg" | cut -c1-32 ;;
  *"ALTER ROLE"*) [ -f "$ESTADO/no-cambia" ] && exit 0
                  printf '%s' "$sql" | sed "s/.*PASSWORD '\(.*\)';.*/\1/" > "$ESTADO/pg"
                  printf '%s\n' "$sql" >> "$ESTADO/sentencias" ;;
  "select 1") [ "$PGPASSWORD" = "$(cat "$ESTADO/pg")" ] && echo 1 || { echo "FATAL: password" >&2; exit 2; } ;;
esac
'''
SU = '#!/bin/sh\n# su falso: su postgres -s /bin/sh -c ORDEN\nshift 4\nexec /bin/sh -c "$1"\n'
DOCKER = '#!/bin/sh\n# docker falso: docker exec [-i] CONTENEDOR ORDEN…\nshift\n[ "$1" = -i ] && shift\n' \
         'echo "$1" >> "$ESTADO/contenedores"\nshift\nexec "$@"\n'
MYSQL = r'''#!/bin/sh
sql=""; usuario=""
while [ $# -gt 0 ]; do
  case "$1" in -e) sql=$2; shift;; -u) usuario=$2; shift;; esac
  shift
done
[ -n "$sql" ] || sql=$(cat)
case "$sql" in
  *"authentication_string"*) [ -f "$ESTADO/my" ] && md5sum < "$ESTADO/my" | cut -c1-32 ;;
  *"ALTER USER"*) printf '%s' "$sql" | sed -n "s/.*IDENTIFIED BY '\([^']*\)'.*/\1/p" > "$ESTADO/my" ;;
  "select 42") [ "$MYSQL_PWD" = "$(cat "$ESTADO/my")" ] && echo 42 || exit 1 ;;
esac
'''


@pytest.fixture
def maquina(tmp_path, monkeypatch):
    etc, srv, bin_, est = tmp_path / "etc", tmp_path / "srv", tmp_path / "bin", tmp_path / "estado"
    for d in (etc, srv, bin_, est):
        d.mkdir()
    for d in (tmp_path, etc, srv):
        os.chmod(d, 0o755)
    (etc / of.LIMITES_NOMBRE).write_text(json.dumps({"version": 1, "modo": "maquina", "nodo": "db1",
                                                     "raices": [str(srv)]}))
    roles = {"postgres": {"app": {"contenedor": "-", "base": "app"},
                          "fotos": {"contenedor": "fotos_db", "base": "fotos"}},
             "mysql": {"aula@localhost": {"base": "aula"}}}
    cfg = {"version": 1, "serie": 1, "nodo": "db1", "registro": str(srv / "registro.log"),
           "ruta_binarios": f"{bin_}:/usr/bin:/bin",
           "maquina": {"ficheros": {}, "directorios_compose": [], "unidades": [], "contenedores": {}, "postgres": {},
                       "roles": roles}}
    (etc / "orden-forzada.json").write_text(json.dumps(cfg))
    for nombre, texto in (("psql", PSQL), ("su", SU), ("docker", DOCKER), ("mysql", MYSQL)):
        (bin_ / nombre).write_text(texto)
        (bin_ / nombre).chmod(0o755)
    for f in etc.iterdir():
        f.chmod(0o644)
    (est / "pg").write_text("VieJa0123456789")
    (est / "my").write_text("VieJa0123456789")
    monkeypatch.setenv("ESTADO", str(est))
    return {"cfg": etc / "orden-forzada.json", "estado": est}


def _orden(m, linea, entrada=b""):
    out, err = io.BytesIO(), io.StringIO()
    entorno = {"SSH_ORIGINAL_COMMAND": linea}
    rc = of.main(entorno=entorno, stdin=io.BytesIO(entrada), stdout=out, stderr=err, argv=[str(m["cfg"])])
    return rc, out.getvalue(), err.getvalue()


def _h(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(autouse=True)
def _estado_en_el_guion(monkeypatch):
    """El guion corre con el entorno cerrado del receptor (PATH, LANG): ESTADO le llega por el PATH de los falsos."""
    original = of._correr

    def correr(cfg, objetivo, guion, args, entrada, tope, contenedor=None, tipo="ct"):
        return original(cfg, objetivo, f'export ESTADO="{os.environ["ESTADO"]}"\n' + guion, args, entrada, tope,
                        contenedor, tipo)
    monkeypatch.setattr(of, "_correr", correr)


def test_cambia_la_contrasena_de_un_rol_y_la_prueba(maquina):
    rc, out, err = _orden(maquina, f"postgres_probar local - app app", b"VieJa0123456789")
    assert rc == 0 and out == b"CONECTA\n", err
    rc, out, err = _orden(maquina, f"postgres_rol local - app {_h(CLAVE)}", CLAVE)
    assert rc == 0 and out == b"CAMBIADO\n", err
    assert (maquina["estado"] / "pg").read_bytes() == CLAVE
    assert _orden(maquina, "postgres_probar local - app app", CLAVE)[0] == 0
    assert _orden(maquina, "postgres_probar local - app app", b"VieJa0123456789")[0] == of.COMPROBACION


def test_en_un_contenedor_va_por_docker_exec(maquina):
    rc, out, err = _orden(maquina, f"postgres_rol local fotos_db fotos {_h(CLAVE)}", CLAVE)
    assert rc == 0, err
    assert (maquina["estado"] / "contenedores").read_text().split() == ["fotos_db", "fotos_db", "fotos_db"]


def test_un_rol_que_no_esta_en_la_configuracion_no_se_toca(maquina):
    assert _orden(maquina, f"postgres_rol local - postgres {_h(CLAVE)}", CLAVE)[0] == of.RECHAZO
    assert _orden(maquina, f"postgres_rol local otro app {_h(CLAVE)}", CLAVE)[0] == of.RECHAZO   # otro contenedor
    assert _orden(maquina, "postgres_probar local - otra app", CLAVE)[0] == of.RECHAZO           # otra base
    assert (maquina["estado"] / "pg").read_text() == "VieJa0123456789"


@pytest.mark.parametrize("clave", [b"corta", b"con'comilla0123456", b"con espacio 0123456", b"x" * 200,
                                   b"con\\barra0123456"])
def test_una_contrasena_que_podria_salirse_de_la_sentencia_no_pasa(maquina, clave):
    assert _orden(maquina, f"postgres_rol local - app {_h(clave)}", clave)[0] == of.RECHAZO
    assert not (maquina["estado"] / "sentencias").exists()


def test_la_huella_anunciada_tiene_que_ser_la_del_contenido(maquina):
    assert _orden(maquina, f"postgres_rol local - app {_h(b'otra0123456789')}", CLAVE)[0] == of.RECHAZO


def test_si_el_hash_no_cambia_no_dice_que_si(maquina):
    (maquina["estado"] / "no-cambia").write_text("")
    rc, out, _ = _orden(maquina, f"postgres_rol local - app {_h(CLAVE)}", CLAVE)
    assert rc == of.FALLO and out == b""


def test_la_contrasena_no_va_en_ningun_argv(maquina, monkeypatch):
    vistos = []
    original = of.correr_con_tope

    def correr(argv, entrada, tope, tiempo=of.TIEMPO, env=None):
        vistos.append(argv)
        return original(argv, entrada, tope, tiempo=tiempo, env=env)
    monkeypatch.setattr(of, "correr_con_tope", correr)
    assert _orden(maquina, f"postgres_rol local - app {_h(CLAVE)}", CLAVE)[0] == 0
    assert vistos and all(CLAVE.decode() not in " ".join(a) for a in vistos)


def test_mysql(maquina):
    assert _orden(maquina, "mysql_probar local aula aula", b"VieJa0123456789")[0] == 0
    rc, out, err = _orden(maquina, f"mysql_usuario local aula localhost {_h(CLAVE)}", CLAVE)
    assert rc == 0 and out == b"CAMBIADO\n", err
    assert _orden(maquina, "mysql_probar local aula aula", CLAVE)[0] == 0
    assert _orden(maquina, f"mysql_usuario local aula otrohost {_h(CLAVE)}", CLAVE)[0] == of.RECHAZO
    assert _orden(maquina, "mysql_probar local otra aula", CLAVE)[0] == of.RECHAZO


@pytest.mark.parametrize("roles", [{"otro": {}}, {"postgres": {"Mal": {"contenedor": "-", "base": "a"}}},
                                   {"postgres": {"a": {"contenedor": "-"}}},
                                   {"postgres": {"a": {"contenedor": "x;y", "base": "a"}}},
                                   {"mysql": {"sinhost": {"base": "a"}}}, {"mysql": {"a@h": {"base": "a", "x": 1}}}])
def test_roles_mal_escritos_no_se_cargan(roles):
    cfg = {"version": 1, "maquina": {"ficheros": {}, "roles": roles}}
    with pytest.raises(of.ConfiguracionNoValida):
        of.validar_configuracion(cfg)


# ── el cliente ──────────────────────────────────────────────────────────────────────────────────────

class _Falso(op.Operaciones):
    def __init__(self, respuesta=b"CAMBIADO\n", error=None):
        self.respuesta, self.error, self.pedidos = respuesta, error, []

    def lugar(self, ct):
        return op.Lugar("db1", "local")

    def _correr(self, lugar, op_, args, entrada, tope):
        self.pedidos.append((op_, args, entrada))
        if self.error:
            raise self.error
        return self.respuesta


def test_el_cliente_valida_antes_de_mandar():
    c = _Falso()
    c.postgres_rol(c.lugar(1), None, "app", CLAVE)
    assert c.pedidos == [("postgres_rol", ["-", "app", _h(CLAVE)], CLAVE)]
    for malo in (b"corta", b"con'comilla0123456"):
        with pytest.raises(op.OrdenRechazada):
            c.postgres_rol(c.lugar(1), None, "app", malo)
    with pytest.raises(op.OrdenRechazada):
        c.postgres_rol(c.lugar(1), "x;y", "app", CLAVE)
    assert len(c.pedidos) == 1


def test_probar_devuelve_falso_si_no_conecta():
    assert _Falso(b"CONECTA\n").postgres_probar(op.Lugar("db1", "local"), None, "app", "app", CLAVE) is True
    no = _Falso(error=op.ComprobacionFallida("no conecta"))
    assert no.postgres_probar(op.Lugar("db1", "local"), None, "app", "app", CLAVE) is False
    assert no.mysql_probar(op.Lugar("db1", "local"), "aula", "aula", CLAVE) is False
    with pytest.raises(op.ErrorConexion):
        _Falso(error=op.ErrorConexion("ssh")).postgres_probar(op.Lugar("db1", "local"), None, "app", "app", CLAVE)


def test_un_cambio_sin_confirmar_es_un_fallo():
    with pytest.raises(op.ComprobacionFallida):
        _Falso(b"").postgres_rol(op.Lugar("db1", "local"), None, "app", CLAVE)


# ── la configuración firmada lleva los roles de bases_de_datos ──────────────────────────────────────

BOVEDA_YAML = """topologia:
  nodo_por_defecto: nodo5
  nodos: {129: nodo5, 126: nodo5, 300: nodo9}
bases_de_datos:
  postgres_ct: 129
  postgres:
    app: {clave: PG_APP, ct: 118, base: app}
    fotos: {clave: PG_FOTOS, ct: 126, base: fotos, ct_bd: 126, contenedor: fotos_postgres, rol: postgres}
    lejos: {clave: PG_LEJOS, ct: 300, base: lejos, ct_bd: 300}
    vps: {clave: PG_VPS, ct: vps-db, base: web, ct_bd: vps-db}
  mysql:
    aula: {clave: AULA_DB, ct: 126, base: aula}
"""


def _datos(tmp_path):
    from boveda.motor import datos as D
    (tmp_path / "boveda.yaml").write_text(BOVEDA_YAML)
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text("services: {}\n")
    return D.Datos.desde(tmp_path)


def test_la_configuracion_del_nodo_lleva_sus_roles(tmp_path):
    cfg = op.construir(_datos(tmp_path), "nodo5").configuracion
    assert cfg["cts"]["129"]["roles"] == {"postgres": {"app": {"contenedor": "-", "base": "app"}}}
    assert cfg["cts"]["126"]["roles"] == {"postgres": {"postgres": {"contenedor": "fotos_postgres", "base": "fotos"}},
                                          "mysql": {"aula@localhost": {"base": "aula"}}}
    assert "300" not in cfg["cts"]                                   # es de otro nodo


def test_la_configuracion_de_un_destino_lleva_los_suyos(tmp_path):
    cfg = op.construir(_datos(tmp_path), "vps-db", maquina=True).configuracion
    assert cfg["maquina"]["roles"] == {"postgres": {"vps": {"contenedor": "-", "base": "web"}}}


def test_sin_bases_la_configuracion_no_cambia_de_forma(tmp_path):
    from boveda.motor import datos as D
    (tmp_path / "boveda.yaml").write_text("topologia: {nodo_por_defecto: nodo5}\n")
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "vault-mapa.yaml").write_text("services: {}\n")
    cfg = op.construir(D.Datos.desde(tmp_path), "nodo5").configuracion
    assert all("roles" not in e for e in cfg["cts"].values())
