"""Los guiones del escritor de las herramientas de antes (`ops/escribir-destino.py`, paso 2b), copia exacta.

NO es código de producción. Es la ESPECIFICACIÓN contra la que se comprueba el camino nuevo:
  · la paridad de contenido (`test_paridad_escritores.py`) ejecuta estos guiones en el taller y compara
    ficheros, modos y valores con las operaciones nuevas;
  · el contrato (`test_contrato.py`) comprueba que el guion sigue siendo el que mandan las herramientas de antes.

Se sacaron del paquete `boveda.motor.escritores` al hacer el paso 10.9: el camino de producción ya no los usa.
"""
import hashlib
import re
import secrets
from dataclasses import dataclass

CABECERA = '\nset -e\nexport LC_ALL=C\nRUTA="__RUTA__"\nCLAVE="__CLAVE__"\nDENTRO="__DENTRO__"\nSECCION="__SECCION__"\nTS=$(date +%Y%m%d-%H%M%S)\n\nVALOR=$(cat <<\'__DELIM__\'\n__VALOR__\n__DELIM__\n)\n\n# Retención 2 y con shred, como el deployer (2026-10-09). Antes eran 5 y con rm\n# fuera de Docker, y DENTRO de Docker no se podaba nada: las copias, con\n# secretos anteriores en claro, se acumulaban sin límite.\npodar() {   # $1 = ruta; deja las 2 copias más recientes\n  ls -t "$1".bak-* 2>/dev/null | tail -n +3 | xargs -r shred -uz 2>/dev/null \\\n    || ls -t "$1".bak-* 2>/dev/null | tail -n +3 | xargs -r rm -f\n}\n\ncopia() {\n  if [ -n "$DENTRO" ]; then\n    docker exec -i "$DENTRO" sh -c "cp \'$RUTA\' \'$RUTA.bak-$TS\' && chmod 0600 \'$RUTA.bak-$TS\' \\\n      && { ls -t \'$RUTA\'.bak-* 2>/dev/null | tail -n +3 | xargs -r shred -uz 2>/dev/null \\\n           || ls -t \'$RUTA\'.bak-* 2>/dev/null | tail -n +3 | xargs -r rm -f; }"\n  else\n    [ -r "$RUTA" ] || return 0\n    cp "$RUTA" "$RUTA.bak-$TS" && chmod 0600 "$RUTA.bak-$TS"\n    podar "$RUTA"\n  fi\n}\n\nescribir_dentro() {   # $1 = contenido, por stdin\n  docker exec -i "$DENTRO" sh -c "cat > \'$RUTA\' && chmod 0600 \'$RUTA\'"\n}\n'

CUERPOS = {
    'fichero': '\ncopia\nif [ -n "$DENTRO" ]; then\n  printf \'%s\\n\' "$VALOR" | escribir_dentro\n  NUEVO=$(docker exec -i "$DENTRO" sh -c "cat \'$RUTA\'")\nelse\n  printf \'%s\\n\' "$VALOR" > "$RUTA"\n  chmod 0600 "$RUTA"\n  NUEVO=$(cat "$RUTA")\nfi\nprintf \'HUELLA:%s\\n\' "$(printf \'%s\' "$NUEVO" | sed -e \'$a\\\' | head -c -1 | sha256sum | cut -c1-10)"\n',
    'pem': '\ncopia\nif [ -n "$DENTRO" ]; then\n  printf \'%s\' "$VALOR" | escribir_dentro\n  NUEVO=$(docker exec -i "$DENTRO" sh -c "cat \'$RUTA\'")\nelse\n  printf \'%s\' "$VALOR" > "$RUTA"\n  chmod 0600 "$RUTA"\n  NUEVO=$(cat "$RUTA")\nfi\nprintf \'HUELLA:%s\\n\' "$(printf \'%s\' "$NUEVO" | sha256sum | cut -c1-10)"\n',
    'yaml': '\n[ -r "$RUTA" ] || { echo "ERROR: no existe $RUTA"; exit 1; }\ngrep -qE "^[[:space:]-]*${CLAVE}:" "$RUTA" || { echo "ERROR: no hay clave \'$CLAVE\' en $RUTA"; exit 1; }\ncopia\npython3 - "$RUTA" "$CLAVE" "$SECCION" <<\'PY\' 3<<EOF_VAL\nimport io, re, sys\nruta, clave, seccion = sys.argv[1], sys.argv[2], sys.argv[3]\nvalor = io.open(3, encoding="utf-8").read().rstrip("\\n")\nlineas = open(ruta, encoding="utf-8").read().splitlines(keepends=True)\npatron = re.compile(r"^([\\s-]*" + re.escape(clave) + r":[ \\t]*)(.*)$")\n\n# Si se pide una seccion, solo se mira DENTRO de ella. Sin esto se parchea la\n# PRIMERA coincidencia del fichero: en pve.yml, que tiene un token_value por\n# nodo, rotar el de ser6 escribia encima del de nodo5 y rompia los dos a la vez.\ndesde, hasta = 0, len(lineas)\nif seccion:\n    cab = re.compile(r"^" + re.escape(seccion) + r":[ \\t]*$")\n    for i, l in enumerate(lineas):\n        if cab.match(l):\n            desde = i + 1\n            for j in range(desde, len(lineas)):\n                if lineas[j].strip() and not lineas[j][0].isspace() and not lineas[j].lstrip().startswith("#"):\n                    hasta = j\n                    break\n            break\n    else:\n        sys.exit("ERROR: no hay seccion \'%s\' en %s" % (seccion, ruta))\n\ntocadas = 0\nfor i in range(desde, hasta):\n    m = patron.match(lineas[i])\n    if m:\n        fin = "\\n" if lineas[i].endswith("\\n") else ""\n        lineas[i] = m.group(1) + valor + fin\n        tocadas += 1\n        break\nif not tocadas:\n    sys.exit("ERROR: no se pudo parchear")\nopen(ruta, "w", encoding="utf-8").write("".join(lineas))\nPY\n$VALOR\nEOF_VAL\nif [ -n "$SECCION" ]; then\n  HUELLA_DE=$(awk -v s="$SECCION" -v c="$CLAVE" \'\n    $0 ~ "^"s":[ \\t]*$" {dentro=1; next}\n    dentro && /^[^[:space:]#]/ {dentro=0}\n    dentro && $0 ~ "^[[:space:]-]*"c":" {sub("^[[:space:]-]*"c":[[:space:]]*",""); print; exit}\n  \' "$RUTA")\nelse\n  HUELLA_DE=$(grep -m1 -E "^[[:space:]-]*${CLAVE}:" "$RUTA" | sed -E "s/^[[:space:]-]*${CLAVE}:[[:space:]]*//")\nfi\nprintf \'HUELLA:%s\\n\' "$(printf \'%s\' "$HUELLA_DE" | tr -d \'\\n\' | sha256sum | cut -c1-10)"\n',
    'env_linea': '\n[ -n "$DENTRO" ] && { echo "ERROR: env_linea no escribe dentro de un contenedor Docker"; exit 1; }\n[ -r "$RUTA" ] || { echo "ERROR: no existe $RUTA"; exit 1; }\ncase "$VALOR" in "$CLAVE="*) ;; *) echo "ERROR: la línea nueva no empieza por $CLAVE="; exit 1;; esac\nn=$(awk -v k="$CLAVE=" \'index($0,k)==1{c++} END{print c+0}\' "$RUTA")\n[ "$n" = 1 ] || { echo "ERROR: \'$CLAVE\' aparece $n veces en $RUTA (se esperaba 1)"; exit 1; }\ncopia\nNUEVA="$VALOR" awk -v k="$CLAVE=" \'BEGIN{n=ENVIRON["NUEVA"]} index($0,k)==1{print n; next} {print}\' "$RUTA" > "$RUTA.tmp-$TS" \\\n  && cat "$RUTA.tmp-$TS" > "$RUTA"; rc=$?; rm -f "$RUTA.tmp-$TS"\n[ "$rc" = 0 ] || { echo "ERROR: no se pudo escribir $RUTA"; exit 1; }\nprintf \'HUELLA:%s\\n\' "$(awk -v k="$CLAVE=" \'index($0,k)==1{printf "%s", $0; exit}\' "$RUTA" | sha256sum | cut -c1-10)"\n',
    'env_ml': '\n[ -r "$RUTA" ] || { echo "ERROR: no existe $RUTA"; exit 1; }\ngrep -qE "^${CLAVE}=" "$RUTA" || { echo "ERROR: no hay variable \'$CLAVE\' en $RUTA"; exit 1; }\ncopia\npython3 - "$RUTA" "$CLAVE" <<\'PY\' 3<<EOF_VAL\nimport io, re, sys\nruta, clave = sys.argv[1], sys.argv[2]\nvalor = io.open(3, encoding="utf-8").read()\n# Un PEM termina en salto. El heredoc se lo come, asi que se repone: sin el,\n# openssl y algunas librerias de JWT rechazan la clave.\nvalor = valor.rstrip("\\n") + "\\n"\nescapado = valor.replace("\\\\", "\\\\\\\\").replace(\'"\', \'\\\\"\').replace("\\n", "\\\\n")\nlineas = open(ruta, encoding="utf-8").read().splitlines(keepends=True)\npatron = re.compile(r"^" + re.escape(clave) + r"=")\nn = 0\nfor i, l in enumerate(lineas):\n    if patron.match(l):\n        fin = "\\n" if l.endswith("\\n") else ""\n        lineas[i] = \'%s="%s"%s\' % (clave, escapado, fin)\n        n += 1\n        break\nif not n:\n    sys.exit("ERROR: no se pudo parchear")\nopen(ruta, "w", encoding="utf-8").write("".join(lineas))\nPY\n$VALOR\nEOF_VAL\nprintf \'HUELLA:%s\\n\' "$(python3 - "$RUTA" "$CLAVE" <<\'PY2\'\nimport hashlib, re, sys\nruta, clave = sys.argv[1], sys.argv[2]\nfor l in open(ruta, encoding="utf-8"):\n    if l.startswith(clave + "="):\n        v = l.split("=", 1)[1].strip()\n        if v.startswith(\'"\') and v.endswith(\'"\'):\n            v = v[1:-1]\n        v = v.replace("\\\\n", "\\n").replace(\'\\\\"\', \'"\').replace("\\\\\\\\", "\\\\")\n        print(hashlib.sha256(v.encode()).hexdigest()[:10])\n        break\nPY2\n)"\n',
    'yaml_lista': '\n[ -r "$RUTA" ] || { echo "ERROR: no existe $RUTA"; exit 1; }\nN=$(grep -cE "^[[:space:]]*-[[:space:]]*\\"?${CLAVE}:" "$RUTA" || true)\n[ "$N" = "1" ] || { echo "ERROR: se esperaba 1 elemento \'${CLAVE}:\' y hay $N"; exit 1; }\ncopia\npython3 - "$RUTA" "$CLAVE" <<\'PY\' 3<<EOF_VAL\nimport io, re, sys\nruta, clave = sys.argv[1], sys.argv[2]\nvalor = io.open(3, encoding="utf-8").read().rstrip("\\n")\nlineas = open(ruta, encoding="utf-8").read().splitlines(keepends=True)\npatron = re.compile(r\'^(\\s*-\\s*)("?)\' + re.escape(clave) + r\':\')\nn = 0\nfor i, l in enumerate(lineas):\n    m = patron.match(l)\n    if m:\n        fin = "\\n" if l.endswith("\\n") else ""\n        comilla = m.group(2)\n        lineas[i] = "%s%s%s%s%s" % (m.group(1), comilla, valor, comilla, fin)\n        n += 1\n        break\nif not n:\n    sys.exit("ERROR: no se pudo parchear")\nopen(ruta, "w", encoding="utf-8").write("".join(lineas))\nPY\n$VALOR\nEOF_VAL\nprintf \'HUELLA:%s\\n\' "$(sed -nE "s/^[[:space:]]*-[[:space:]]*\\"?(${CLAVE}:.*[^\\"])\\"?[[:space:]]*$/\\1/p" "$RUTA" | head -1 | tr -d \'\\n\' | sha256sum | cut -c1-10)"\n',
    'php': '\nif [ -n "$DENTRO" ]; then\n  docker exec -i "$DENTRO" sh -c "grep -qE \\"[\'\\\\\\"]${CLAVE}[\'\\\\\\"][[:space:]]*=>|[$]CFG->${CLAVE}[[:space:]]*=\\" \'$RUTA\'" \\\n    || { echo "ERROR: no hay clave \'$CLAVE\' en $RUTA"; exit 1; }\n  copia\n  docker exec -i "$DENTRO" sh -c "cat > /tmp/.parche.py" <<\'PY\'\nimport io, re, sys\nruta, clave, valor = sys.argv[1], sys.argv[2], sys.stdin.read().rstrip("\\n")\nt = open(ruta, encoding="utf-8").read()\na = re.compile(r"([\'\\"]" + re.escape(clave) + r"[\'\\"]\\s*=>\\s*\')[^\']*(\')")\nb = re.compile(r"(\\$CFG->" + re.escape(clave) + r"\\s*=\\s*\')[^\']*(\')")\nn = 0\nt, k = a.subn(lambda m: m.group(1) + valor + m.group(2), t, count=1); n += k\nif not n:\n    t, k = b.subn(lambda m: m.group(1) + valor + m.group(2), t, count=1); n += k\nif not n: sys.exit("ERROR: no se pudo parchear")\nopen(ruta, "w", encoding="utf-8").write(t)\nPY\n  printf \'%s\' "$VALOR" | docker exec -i "$DENTRO" sh -c "python3 /tmp/.parche.py \'$RUTA\' \'$CLAVE\'; rm -f /tmp/.parche.py"\n  NUEVO=$(docker exec -i "$DENTRO" sh -c "grep -m1 -E \\"[\'\\\\\\"]${CLAVE}[\'\\\\\\"][[:space:]]*=>|[$]CFG->${CLAVE}\\" \'$RUTA\'")\nelse\n  grep -qE "[\'\\"]${CLAVE}[\'\\"][[:space:]]*=>|[$]CFG->${CLAVE}[[:space:]]*=" "$RUTA" \\\n    || { echo "ERROR: no hay clave \'$CLAVE\' en $RUTA"; exit 1; }\n  copia\n  printf \'%s\' "$VALOR" | python3 -c "\nimport io, re, sys\nruta, clave, valor = sys.argv[1], sys.argv[2], sys.stdin.read().rstrip(\'\\n\')\nt = open(ruta, encoding=\'utf-8\').read()\na = re.compile(r\\"([\'\\\\\\"]\\" + re.escape(clave) + r\\"[\'\\\\\\"]\\s*=>\\s*\')[^\']*(\')\\")\nb = re.compile(r\\"(\\\\\\$CFG->\\" + re.escape(clave) + r\\"\\s*=\\s*\')[^\']*(\')\\")\nt, n = a.subn(lambda m: m.group(1) + valor + m.group(2), t, count=1)\nif not n:\n    t, n = b.subn(lambda m: m.group(1) + valor + m.group(2), t, count=1)\nif not n: sys.exit(\'ERROR: no se pudo parchear\')\nopen(ruta, \'w\', encoding=\'utf-8\').write(t)\n" "$RUTA" "$CLAVE"\n  NUEVO=$(grep -m1 -E "[\'\\"]${CLAVE}[\'\\"][[:space:]]*=>|[$]CFG->${CLAVE}" "$RUTA")\nfi\nprintf \'HUELLA:%s\\n\' "$(printf \'%s\' "$NUEVO" | sed -E "s/.*=>[[:space:]]*\'//; s/.*=[[:space:]]*\'//; s/\'.*//" | tr -d \'\\n\' | sha256sum | cut -c1-10)"\n',
    'postgres_fila': '\n[ -n "$CLAVE" ] || { echo "ERROR: falta --clave con esquema.tabla.columna:condicion"; exit 1; }\nTABLA=$(echo "$CLAVE" | cut -d: -f1)\nCOND=$(echo "$CLAVE" | cut -d: -f2-)\nCOL=$(echo "$TABLA" | sed \'s/.*\\.//\')\nREL=$(echo "$TABLA" | sed \'s/\\.[^.]*$//\')\numask 077\n# Nombre AL AZAR y creado con O_EXCL (mktemp), no fijo: /dev/shm lo puede escribir\n# cualquiera, y con un nombre fijo otro usuario crea antes un enlace simbólico y\n# hace que este guion, que corre como root, escriba donde quiera. Y se borra\n# SIEMPRE: la trampa de salida cubre los `exit` y los fallos bajo `set -e`.\nDST=$(mktemp /dev/shm/.dst.XXXXXX) || { echo "ERROR: no se pudo crear el temporal"; exit 1; }\nRES=""\n# `|| true` en cada orden de la limpieza: con `set -e` un shred sobre un fichero ya\n# borrado mata la trampa ANTES de llegar al rm del resultado (se vio en las pruebas).\nlimpiar() {\n  shred -u "$DST" 2>/dev/null || true\n  rm -f "$DST" ${RES:+"$RES"}\n}\ntrap limpiar EXIT\nprintf \'%s\' "$VALOR" > "$DST"\nchown postgres "$DST" 2>/dev/null || true\nchmod 400 "$DST"\nRES=$(mktemp /dev/shm/.res.XXXXXX)\n# pg_read_file en vez de \\set: `psql -c` NO procesa ordenes con barra\n# invertida, y ademas asi el valor no pasa por la orden SQL ni por argv.\n# Requiere superusuario para leer una ruta absoluta, y `su - postgres` lo es.\n# `|| RC=$?`: con `set -e` un UPDATE fallido mataría el guion aquí, antes de\n# llegar a la limpieza de abajo con el mensaje de error.\nRC=0\nsu - postgres -c "psql -d \'$RUTA\' -v ON_ERROR_STOP=1 -tAc \\"UPDATE $REL SET $COL = pg_read_file(\'$DST\') WHERE $COND\\"" > "$RES" 2>&1 || RC=$?\nshred -u "$DST" 2>/dev/null || true; rm -f "$DST"\nif [ $RC -ne 0 ]; then\n  echo "ERROR: el UPDATE fallo: $(head -c 160 "$RES")"\n  exit 1\nfi\nNUEVO=$(su - postgres -c "psql -d \'$RUTA\' -tAc \\"SELECT $COL FROM $REL WHERE $COND\\"" 2>/dev/null)\nprintf \'HUELLA:%s\\n\' "$(printf \'%s\' "$NUEVO" | sha256sum | cut -c1-10)"\n',
    'postfix_sasl': '\n# Un «:» en el valor NO se puede verificar: el formato de sasl_passwd no tiene\n# escape, y la relectura de este guion toma lo que va tras el ultimo «:». Se\n# rechaza ANTES de tocar nada: sin copia, sin escritura, sin postmap.\ncase "$VALOR" in *:*) echo "ERROR: el valor lleva \':\' y postfix_sasl no lo puede verificar. No se ha escrito nada."; exit 1 ;; esac\ngrep -q \':\' "$RUTA" || { echo "ERROR: $RUTA no tiene el formato esperado"; exit 1; }\ncopia\nprintf \'%s\' "$VALOR" | python3 -c "\nimport re, sys\nruta, valor = sys.argv[1], sys.stdin.read().rstrip(\'\\n\')\nlineas = open(ruta, encoding=\'utf-8\').read().splitlines()\n# Linea: clave, espacio, usuario:contrasena. La contrasena empieza tras el PRIMER\n# \':\' del campo, no tras el ultimo: una contrasena antigua con \':\' no debe dejar\n# la nueva pegada a un trozo de la vieja.\nm = re.match(r\'(\\S+\\s+[^:\\s]*:)\', lineas[0]) if lineas else None\nif not m:\n    sys.exit(\'ERROR: la primera linea no tiene el formato clave usuario:contrasena\')\nlineas[0] = m.group(1) + valor\nopen(ruta, \'w\', encoding=\'utf-8\').write(\'\\n\'.join(lineas) + \'\\n\')\n" "$RUTA"\nchmod 0600 "$RUTA"\npostmap "$RUTA" || { echo "ERROR: postmap fallo"; exit 1; }\nsystemctl reload postfix 2>/dev/null || systemctl restart postfix || { echo "ERROR: postfix no recargo"; exit 1; }\n# Misma particion que el escritor: lo que va tras el primer \':\' del campo usuario.\nprintf \'HUELLA:%s\\n\' "$(sed -n \'1{s/^[^[:space:]]*[[:space:]]*[^:]*://;p;}\' "$RUTA" | tr -d \'\\n\' | sha256sum | cut -c1-10)"\n',
}

_VALIDOS = {
    "ruta":    re.compile(r"/[A-Za-z0-9_./@+-]+"),
    "clave":   re.compile(r"[A-Za-z0-9_.:=@+-]+"),
    "dentro":  re.compile(r"[A-Za-z0-9_.-]+"),
    "seccion": re.compile(r"[A-Za-z0-9_.-]+"),
}
_BASE_DE_DATOS = re.compile(r"[A-Za-z0-9_]+")


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def entrada_valida(ruta, clave=None, dentro=None, seccion=None, formato=None):
    for campo, valor in (("ruta", ruta), ("clave", clave), ("dentro", dentro), ("seccion", seccion)):
        if valor in (None, "") and campo != "ruta":
            continue
        patron = _BASE_DE_DATOS if (campo == "ruta" and formato == "postgres_fila") else _VALIDOS[campo]
        if not isinstance(valor, str) or not patron.fullmatch(valor):
            return campo
    if "/../" in ruta + "/" or ruta.endswith("/.."):
        return "ruta"
    return None


class Rechazado(Exception):
    pass


def guion(formato, ruta, valor, clave=None, dentro=None, seccion=None, delim=None):
    """El guion que el escritor viejo mandaba al guest, con el valor dentro."""
    malo = entrada_valida(ruta, clave, dentro, seccion, formato)
    if malo:
        raise Rechazado(malo)
    delim = delim or "FIN_VALOR_" + secrets.token_hex(6)
    limpio = valor.rstrip("\n")
    if any(l.strip() == delim for l in limpio.splitlines()):
        raise Rechazado("delimitador")
    return (CABECERA.replace("__RUTA__", ruta)
                    .replace("__CLAVE__", clave or "")
                    .replace("__DENTRO__", dentro or "")
                    .replace("__SECCION__", seccion or "")
                    .replace("__DELIM__", delim)
                    .replace("__VALOR__", limpio)
            + CUERPOS[formato])


def huella_esperada(formato: str, valor: str) -> str:
    return h(valor.rstrip("\n") + "\n") if formato == "env_ml" else h(valor.rstrip("\n"))


@dataclass
class Escrito:
    ok: bool
    huella: str | None = None
    motivo: str = ""


def escribir_viejo(conector, ct, formato, ruta, valor, clave=None, dentro=None, seccion=None) -> Escrito:
    """El escritor viejo, tal cual: manda el guion por el conector y mira la huella que devuelve."""
    script = guion(formato, ruta, valor, clave, dentro, seccion)
    r = conector.script(ct, script)
    salida = r.todo
    if "ERROR" in salida or r.rc != 0:
        return Escrito(False, motivo=salida[:200])
    escrita = next((l[7:] for l in salida.splitlines() if l.startswith("HUELLA:")), None)
    if escrita != huella_esperada(formato, valor):
        return Escrito(False, escrita, "distinto")
    return Escrito(True, escrita)
