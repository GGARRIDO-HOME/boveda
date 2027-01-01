#!/usr/bin/env python3
"""Motor de rotación: cambia un secreto en el vault y lo propaga a TODOS sus
destinos, con verificación contra el proceso vivo.

Trasladado tal cual de las herramientas de antes (`ops/rotar.py`, paso 3c del plan de la bóveda
completa). Lo que cambia: las rutas salen de `boveda.motor.datos`, las herramientas que
llama son módulos del paquete (`python -m`) y la paridad se mide con el arnés
`ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque citen `ops/…`.


DE UNO EN UNO, A PROPÓSITO. El council lo recomendó y la noche del 2026-08-23
lo justificó: un fallo del motor en modo masivo golpea los 22 contenedores a la
vez. Rotando uno y verificando antes de seguir, un fallo se para en el primero.

EL ORDEN IMPORTA, y cada paso está donde está por un motivo:

  0. COMPROBACIÓN PREVIA — que el proceso vivo YA use lo que dice el vault.
     Rotar encima de una deriva la convierte en dos problemas mezclados.
  1. Generar el valor nuevo
  2. Escribirlo en el vault           ← reversible con un git checkout
  3. Aceptarlo en el tercero          ← ALTER ROLE, si es de PostgreSQL
  4. Escribirlo en todos los destinos ← con el escritor de cada formato
  5. Reiniciar los servicios tocados  ← recrear, no `restart`: no relee el .env
  6. VERIFICAR CONTRA EL PROCESO VIVO ← escribir no es que lo esté usando
  7. Si algo falla, revertir

Lo que NO hace, y lo dice claramente: los secretos marcados 'externa' necesitan
que una persona entre en un panel o vuelva a autenticarse. El motor te da los
pasos y se para.

    python3 ops/rotar.py --secreto api_jwt_secret          # ensayo
    python3 ops/rotar.py --secreto api_jwt_secret --aplicar
    python3 ops/rotar.py --lista                                  # qué se puede rotar
"""
import argparse, hashlib, pathlib, re, secrets, string, subprocess, sys, yaml
from urllib.parse import urlsplit

from .. import datos as _datos
from ..lineas import lineas
from .. import enlaces, entorno, escritores, registro
from ..contrato import NO_PASA, SE_PERDERIAN, SIN_COMPARAR
from ..vault import cifrar as _cifrar
from . import _orden

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"


def _d():
    """Los datos de la bóveda. Se leen en cada llamada: BOVEDA_DATOS puede cambiar entre órdenes."""
    return _datos.datos()


def _sops():
    return _d().servicios


def _infra():
    return _d().infra


def h(v): return hashlib.sha256(v.encode()).hexdigest()[:10]


def mapa():
    return yaml.safe_load(_d().mapa.read_text())


def entrada(nombre):
    m = mapa()
    for sec in ("services", "infrastructure"):
        if nombre in (m.get(sec) or {}):
            return sec, m[sec][nombre]
    return None, None


def leer_vault():
    r = subprocess.run(["sops", "-d", str(_sops())], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        sys.exit(f"No se pudo descifrar el vault: {r.stderr.strip()[:200]}")
    return {l.split("=", 1)[0].strip(): l.split("=", 1)[1].rstrip("\n")
            for l in lineas(r.stdout) if "=" in l and not l.startswith("#")}


def leer_infra():
    """El OTRO fichero del vault. Devuelve {} si no se puede abrir.

    POR QUE: --verificar solo miraba services.sops.env y en MAYUSCULAS, asi que
    para cualquier secreto de infrastructure respondia "no esta en el vault" —
    que es exactamente lo que respondera tambien si el secreto de verdad no
    esta. Un mensaje correcto por la razon equivocada. Es el mismo punto ciego
    que ya tenian verificar-vivo, buscar-expuestos y vault-poner (regla 11).
    """
    if not _infra().exists():
        return {}
    r = subprocess.run(["sops", "-d", str(_infra())], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return {}
    d = yaml.safe_load(r.stdout) or {}
    return d if isinstance(d, dict) else {}


def valor_del_vault(nombre):
    """El valor de este secreto, mire donde mire. (valor, nombre_real) o (None, aviso).

    Un secreto del mapa puede guardarse en infrastructure repartido en varias
    claves con sufijo __algo (calibre_web_keys -> calibre_web_keys__key). Se
    devuelve la primera, que basta para la prueba funcional.
    """
    v = leer_vault().get(nombre.upper())
    if v:
        return v, nombre.upper()
    infra = leer_infra()
    if not infra:
        return None, ("no se pudo abrir infrastructure.sops.yaml: exporta "
                      "SOPS_AGE_KEY_FILE con la clave 'infra'")
    if nombre.lower() in infra:
        return str(infra[nombre.lower()]), nombre.lower()
    sufijos = sorted(k for k in infra if k.startswith(nombre.lower() + "__"))
    if sufijos:
        return str(infra[sufijos[0]]), sufijos[0]
    return None, f"'{nombre}' no esta en ninguno de los dos ficheros del vault"


def escribir_vault(claves):
    motivo = _cifrar.guardar(_sops(), "# Cifrado con SOPS. Ver .sops.yaml para los destinatarios.\n"
                             + "".join(f"{k}={v}\n" for k, v in sorted(claves.items())), _d().raiz)
    if motivo:
        print(f"  {ROJO}No se pudo guardar en el vault: {motivo}.{FIN} El fichero sigue como estaba, cifrado.")
        return False
    return True


PREFIJOS = ("sk-", "hc_", "glpat-", "ghp_", "xoxb-")


def conservar_prefijo(viejo: str, nuevo: str) -> str:
    """Si el valor anterior llevaba un prefijo reconocible, el nuevo también.

    La master de LiteLLM empieza por 'sk-'. Generar una cadena alfanumérica sin
    ese prefijo puede hacer que el servicio la rechace, y el fallo aparece como
    un 401 desconcertante en cuatro contenedores a la vez. Conservar el formato
    del valor anterior es gratis y evita esa clase entera de sorpresa."""
    for pref in PREFIJOS:
        if viejo.startswith(pref):
            return pref + nuevo[:max(8, len(nuevo) - len(pref))]
    return nuevo


def generar(longitud=32):
    """Solo alfanuméricos: estos valores acaban dentro de URLs de conexión, y
    un '/' o un '@' rompería el parseo dando un fallo de autenticación
    desconcertante en vez de un error claro."""
    a = string.ascii_letters + string.digits
    return "".join(secrets.choice(a) for _ in range(longitud))


def correr(cmd, entrada_txt=None, t=400):
    return _orden.correr(cmd, _d().raiz, entrada_txt, t)


def orden_mysql(rol, aplicar):
    """La orden con la que se delega una rotación de MySQL.

    Hasta el 2026-11-14 la lista se cortaba con `[:3]` y llegaba `--rol` sin
    valor: argparse rechazaba la orden y rotar `moodle_db` fallaba siempre, en
    ensayo y aplicando, sin decir por qué. Lo encontró el arnés de paridad."""
    return ([*_orden.PYTHON, "-m", "boveda.motor.rotacion.rotar_clave_bd", "--rol", rol]
            + (["--aplicar"] if aplicar else []))


def _cadena_curl(s: str) -> str:
    """Cadena entre comillas para un fichero de configuracion de curl (-K)."""
    if "\n" in s or "\r" in s:
        # Dentro de la config, un salto de linea abre otra opcion: un valor
        # con \n podria inyectar `url = ...` o `output = ...`. Ningun secreto
        # que viaje en una cabecera o una URL puede llevarlo.
        raise ValueError("el valor lleva un salto de línea: no se puede probar por HTTP")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def destino_prueba(url) -> str:
    """«https://máquina:puerto» de una prueba funcional. ValueError si no se puede mandar ahí un secreto.

    POR QUÉ (auditoría 2026-12, S4b-06): la URL sale del mapa, que puede llegar por git, y `{}` es el valor en claro.
    Solo http y https; y la máquina se tiene que poder leer de un vistazo: ni la decide el valor, ni hay un `usuario@`
    que haga pasar una por otra."""
    url = str(url or "")
    try:
        u = urlsplit(url)
        maquina = u.hostname
    except ValueError:
        maquina = None
    if not maquina or u.scheme.lower() not in ("http", "https"):
        raise ValueError("la URL de la prueba tiene que empezar por http:// o https:// y decir una máquina")
    if "{" in u.netloc or "@" in u.netloc or "\\" in url or re.search(r"[\x00-\x20\x7f]", url):
        raise ValueError("la URL de la prueba no puede llevar el valor, un «@» ni caracteres raros en la máquina")
    return f"{u.scheme.lower()}://{u.netloc}"


def _cabecera(texto: str) -> str:
    """Una cabecera para curl. Con «@» delante, curl no la manda: manda las líneas del fichero que se llame así."""
    if texto.lstrip().startswith("@"):
        raise ValueError("una cabecera que empieza por «@» haría que curl enviase un fichero de esta máquina")
    return f"header = {_cadena_curl(texto)}"


def orden_curl(pf, valor) -> tuple[list[str], str]:
    """argv y configuracion de curl para la prueba `pf` con `valor`.

    EL SECRETO VA EN LA CONFIGURACION, que curl lee por stdin (`-K -`), y NUNCA
    en argv. Hasta el 2026-10-11 iba en `-H`, `-u` y la URL: visible en `ps`
    para cualquier proceso mientras duraba la prueba (regla 7). Se sigue
    usando curl, y no urllib, para no cambiar nada mas: las redirecciones no
    se siguen (hay pruebas que esperan un 303), mismo TLS, mismo agente.
    """
    destino_prueba(pf.get("url"))
    # `globoff`: sin él, curl abre en varias URL las llaves y corchetes de la dirección, o los del propio valor.
    lineas = ['proto = "=http,https"', "globoff"]
    # El {} tambien se sustituye en la URL, no solo en la cabecera: TMDB lleva
    # la clave en la query, no en un Authorization. Antes la URL se usaba tal
    # cual y esas pruebas habrian consultado literalmente "{}", devolviendo un
    # 400 que parecia un secreto invalido.
    lineas.append(f"url = {_cadena_curl(pf['url'].replace('{}', valor))}")
    if pf.get("cabecera"):
        lineas.append(_cabecera(pf["cabecera"].replace("{}", valor)))
    # Cabeceras sin secreto (Content-Type de una prueba que hace POST).
    for c in pf.get("cabeceras_extra") or []:
        lineas.append(_cabecera(c))
    # `usuario` para las que autentican con basic auth. No se puede hacer con
    # `cabecera` porque haria falta base64(usuario:valor), y meter el secreto en
    # una cabecera montada a mano invita a construirla mal. curl lo hace bien
    # y el valor no aparece en la URL.
    if pf.get("usuario"):
        lineas.append(f"user = {_cadena_curl(pf['usuario'] + ':' + valor)}")
    # `metodo` y `cuerpo` para las pruebas que solo pueden demostrar que la
    # credencial SIRVE haciendo algo: con Gemini, listar modelos daba 200 con
    # el credito prepago agotado y generar daba 402 (2026-10-08).
    if pf.get("metodo"):
        lineas.append(f"request = {_cadena_curl(pf['metodo'])}")
    if pf.get("cuerpo"):
        lineas.append(f"data-raw = {_cadena_curl(pf['cuerpo'].replace('{}', valor))}")
    argv = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
            "-m", str(pf.get("timeout", 15)), "-K", "-"]
    return argv, "\n".join(lineas) + "\n"


def prueba_funcional(ent, valor, etiqueta="") -> bool | None:
    """¿Este valor SIRVE para algo? Devuelve None si no hay prueba declarada.

    POR QUE EXISTE: verificar-vivo.py comprueba que el proceso USA el valor
    nuevo. No comprueba que el valor VALGA. Son cosas distintas, y el
    2026-08-23 rote n8n_api_key con una cadena aleatoria: el proceso la cogio
    perfectamente, el healthcheck dijo sano, y la clave era inutil — n8n
    devolvia 401 a cada llamada del dashboard.

    La prueba se lanza DOS veces: antes con el valor viejo y despues con el
    nuevo. Si con el viejo no pasa, la prueba esta mal escrita, no el secreto;
    sin esa pasada previa, una prueba rota parece una rotacion rota."""
    pf = ent.get("prueba_funcional")
    if pf == "none":
        return None                   # declarado a proposito: no hay extremo
    if not pf:
        # Ausente NO es lo mismo que 'none': ausente significa que nadie lo ha
        # pensado. Se avisa para que no se confunda con "comprobado y no hay".
        print(f"      {AMAR}sin prueba funcional declarada — decláralo en el mapa,")
        print(f"      con un extremo o con 'prueba_funcional: none'{FIN}")
        return None
    if pf.get("tipo") != "http":
        return None
    try:
        argv, config = orden_curl(pf, valor)
    except ValueError as e:
        print(f"      {ROJO}✗{FIN} prueba funcional {etiqueta}: {e}")
        return False
    r = correr(argv, config, t=40)
    codigo = (r.stdout or "").strip()
    esperado = str(pf.get("espera", 200))
    ok = codigo == esperado
    marca = f"{VERDE}✓{FIN}" if ok else f"{ROJO}✗{FIN}"
    print(f"      {marca} prueba funcional {etiqueta}: HTTP {codigo} (se esperaba {esperado}) en "
          f"{destino_prueba(pf['url'])}")
    return ok


def verificar_vivo(ct=None, secreto=None, recien=False):
    """-> True si lo vivo usa lo del vault, False si no (o no se pudo mirar), y None si no hay nada que comparar: ningún
    destino suyo tiene lector. None no es un sí: quien rota sigue, pero dice «sin verificar». `recien`: el valor se acaba de
    cambiar, y un servicio que reinicia su dueño aún tiene el anterior."""
    cmd = [*_orden.PYTHON, "-m", "boveda.motor.verificacion.vivo"]
    if ct: cmd += ["--ct", str(ct)]
    if secreto: cmd += ["--secreto", secreto]
    if recien: cmd.append("--recien-cambiado")
    r = correr(cmd, t=600)
    return None if r.returncode == SIN_COMPARAR else r.returncode == 0


def mirar_vivo(cts, nombre, recien=False) -> tuple:
    """-> (el primer CT que NO usa lo del vault, o «»; los CT donde no se ha podido comparar nada)."""
    sin = []
    for c in cts:
        v = verificar_vivo(c, nombre, recien)
        if v is None:
            sin.append(c)
        elif not v:
            return c, sin
    return "", sin


def decir_vivo(cts_sin: list, bien: str) -> None:
    if cts_sin:
        print(f"      {AMAR}SIN VERIFICAR en {', '.join('CT' + c for c in cts_sin)}: ningún lector sabe mirar ese "
              f"destino, o lo reinicias tú. Comprueba a mano que el servicio funciona.{FIN}")
    else:
        print(f"      {VERDE}✓{FIN} {bien}")


def los_reinicia_su_dueno(ent) -> list:
    """0.16.1: «servicio@CT» de los destinos cuyo servicio tiene `reinicio: ninguno`. Hasta que su dueño los reinicie, probar el
    valor nuevo contra ellos es probar el proceso viejo."""
    suyos = registro.reinicia_el_dueno()
    return sorted({f"{d['servicio']}@CT{d['ct']}" for d in (ent.get("destinos") or [])
                   if isinstance(d, dict) and (str(d.get("ct")), d.get("servicio")) in suyos})


def esperan_todos(ent, suyos: list) -> bool:
    """¿Esperan a su dueño TODOS los que usan el secreto? Entonces nadie tiene aún el valor nuevo, y probarlo sería probar el
    proceso viejo. Si lo usa también otro (la clave maestra de LiteLLM: LiteLLM y sus clientes), sí se prueba."""
    return bool(suyos) and all(f"{d.get('servicio')}@CT{d.get('ct')}" in suyos for d in (ent.get("destinos") or [])
                               if isinstance(d, dict))


def decir_reinicios(ent, suyos: list, sirve: bool) -> None:
    if not suyos:
        return
    resto = (", y el nuevo está sin probar." if esperan_todos(ent, suyos) else
             ". Hazlo ya: los demás ya usan el nuevo, y puede que no le dejen entrar.")
    print(f"  {AMAR}FALTA QUE REINICIES: {', '.join(suyos)}. Hasta entonces sigue con el valor anterior{resto}{FIN}")
    if not sirve:
        print(f"  {ROJO}{NO_PASA}. Reinicia lo que falta y comprueba que todo funciona; si no, pon otro valor.{FIN}")


def tutorial_externa(nombre, ent, valor_actual=None):
    org = ent.get("origen") or {}
    # PRUEBA DE BASE, antes de pedirle nada a nadie. Si la prueba declarada no
    # pasa con el valor que HOY funciona, la prueba esta mal escrita — y
    # descubrirlo despues de rotar convierte un fallo del mapa en un susto:
    # parece que el secreto nuevo no vale cuando lo que no vale es el test.
    if valor_actual and isinstance(ent.get("prueba_funcional"), dict):
        print(f"\n  {GRIS}Comprobando que la prueba declarada pasa con el valor actual...{FIN}")
        if prueba_funcional(ent, valor_actual, "(valor actual)") is False:
            # No se afirma que la prueba este mal: la causa mas comun es que el
            # valor del vault ya este muerto porque acabas de rotarlo en el
            # panel. Ver el mismo razonamiento en ops/rotar-menu.py.
            print(f"  {AMAR}La prueba no pasa con el valor que hay en el vault.{FIN}")
            print(f"  {GRIS}O ya lo rotaste en el panel —y entonces produccion esta usando")
            print(f"  una credencial muerta— o la prueba del mapa esta mal escrita.{FIN}\n")
    print(f"\n  {AMAR}'{nombre}' lo tiene que rotar una persona.{FIN}")
    print(f"  {GRIS}Hay un tercero que debe aceptar el valor nuevo: un panel web,")
    print(f"  una reautenticación. El motor no puede hacerlo solo.{FIN}\n")
    if ent.get("revocar"):
        print(f"  1. Genera el valor nuevo en:  {ent['revocar']}")
    else:
        print(f"  1. Genera el valor nuevo en el panel del proveedor")
    print(f"  2. Guárdalo en el vault:")
    print(f"       sops {_sops().relative_to(_d().raiz)}")
    print(f"       {GRIS}(busca {nombre.upper()}, pega el valor, guarda){FIN}")
    # CADA DESTINO SE PROPAGA COMO PIDE SU FORMATO, no todos con el deployer.
    # El deployer solo sabe escribir ficheros .env de un CT: mandarlo contra un
    # destino `formato:` —o contra un nodo— falla. Antes esta funcion imprimia
    # `desplegar-secretos.sh <ct>` para los cuatro destinos de smtp_password,
    # incluidos los tres /etc/postfix/sasl_passwd de nodo1, nodo2 y copias. Quien
    # siguiera esos pasos al pie de la letra se encontraba tres errores y una
    # contrasena a medio rotar.
    print(f"  3. Propágalo a producción:")
    for d in (ent.get("destinos") or []):
        if not (isinstance(d, dict) and d.get("ct")):
            continue
        if d.get("formato"):
            extra = f" --clave {d['var']}" if d.get("var") else ""
            extra += f" --dentro {d['dentro']}" if d.get("dentro") else ""
            print(f"       sops -d {_sops().relative_to(_d().raiz)} | grep '^{nombre.upper()}=' | cut -d= -f2- | tr -d '\\n' \\")
            print(f"         | python3 ops/escribir-destino.py --ct {d['ct']} "
                  f"--formato {d['formato']} --ruta {d['fichero']}{extra}")
        else:
            print(f"       ./ops/desplegar-secretos.sh {d['ct']} --aplicar")
    print(f"  4. Comprueba que el proceso vivo lo cogió:")
    cts = sorted({str(d['ct']) for d in (ent.get('destinos') or [])
                  if isinstance(d, dict) and str(d.get('ct', '')).isdigit()}, key=_orden_destino)
    for c in cts:
        print(f"       python3 ops/verificar-vivo.py --ct {c}")
    nodos = sorted({str(d['ct']) for d in (ent.get('destinos') or [])
                    if isinstance(d, dict) and not str(d.get('ct', '')).isdigit() and d.get('ct')})
    if nodos:
        print(f"       {GRIS}en los nodos ({', '.join(nodos)}) el propio escritor")
        print(f"       relee y compara la huella tras escribir{FIN}")
    print(f"  5. REVOCA el valor anterior en el panel. Si no, sigue vivo.\n")
    if org.get("fichero_real"):
        print(f"  {GRIS}Dónde vive hoy: {org['fichero_real']}{FIN}\n")
    print(f"  {GRIS}Cuando lo hayas pegado en el vault:")
    print(f"    python3 ops/rotar.py --secreto {nombre} --verificar{FIN}\n")
    return 0


def _orden_destino(x):
    """Los guests van por numero; los nodos (nodo1, nodo2, copias) despues, alfabeticos.

    POR QUE: hasta el 2026-08-25 todos los destinos eran CTs o VMs y bastaba
    `key=int`. Al declarar los tres /etc/postfix/sasl_passwd de smtp_password,
    `int('nodo1')` reventaba la rotacion entera antes de tocar nada.
    """
    s = str(x)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def _cmd_escritor(d):
    """La orden del escritor para un destino. La usan el propagado y la vuelta atrás:
    si no son la misma, la vuelta atrás escribiría en otro sitio que la ida."""
    cmd = [*_orden.PYTHON, "-m", "boveda.motor.escritores",
           "--ct", str(d.get("ct")), "--ruta", d.get("fichero", ""),
           "--formato", d.get("formato") or ("pem" if d.get("multilinea") else "fichero")]
    if d.get("var") and d.get("formato") in ("yaml", "php", "yaml_lista"):
        cmd += ["--clave", d["var"]]
    if d.get("dentro"):
        cmd += ["--dentro", d["dentro"]]
    for k, v in escritores.permisos(d).items():
        cmd += [f"--{k}", str(v)]
    return cmd


def _rotar_derivada(nombre, ent, aplicar) -> int:
    """Rota una `derivada` con herramienta (apr1 o bcrypt): paso 3d-ii.

    Orden: la contraseña se ENTREGA a la persona antes de tocar el servidor (ver
    derivada.entregar). Solo entonces se escribe la línea usuario:hash en el vault y en
    los destinos, se verifica contra el proceso vivo y se prueba la contraseña NUEVA.
    Si algo falla después de escribir, se devuelve el hash ANTERIOR a los destinos
    escritos y al vault: la contraseña vieja vuelve a valer.
    """
    from . import derivada as der
    herramienta, usuario = ent["herramienta"], ent["usuario"]
    destinos = [d for d in (ent.get("destinos") or []) if isinstance(d, dict)]
    cts = sorted({str(d["ct"]) for d in destinos if d.get("ct")}, key=_orden_destino)
    vault = leer_vault()
    clave = nombre.upper()
    if clave not in vault:
        print(f"  {ROJO}{clave} no está en el vault.{FIN}")
        return 1
    viejo = vault[clave]
    print(f"  actual: {h(viejo)}  (línea usuario:hash)")
    print(f"\n  0/6 comprobando que el proceso vivo ya usa lo del vault...")
    mal, sin = mirar_vivo(cts, nombre)
    if mal:
        print(f"      {ROJO}El CT{mal} NO usa lo que dice el vault. Arréglalo antes de rotar.{FIN}\n")
        return 1
    decir_vivo(sin, "punto de partida limpio")
    print(f"  Herramienta {herramienta} · usuario {usuario} · destinos: {len(destinos)}")
    if not aplicar:
        print(f"\n  {GRIS}Ensayo. Se generaría una contraseña nueva (no se muestra), se entregaría")
        print(f"  en un fichero 0600 y se cambiaría en: {', '.join('CT' + c for c in cts)}")
        print(f"  Añade --aplicar para hacerlo de verdad.{FIN}\n")
        return 0

    claro = der.generar_claro()
    try:
        linea = der.linea_htpasswd(herramienta, usuario, claro)
        with der.entregar(claro):
            # Desde aquí la persona ya tiene la contraseña: el servidor puede cambiar.
            return _aplicar_derivada(nombre, ent, vault, viejo, linea, claro, destinos, cts)
    except der.ErrorDerivada as e:
        print(f"  {ROJO}{e}{FIN}\n")
        return 1


def _aplicar_derivada(nombre, ent, vault, viejo, linea, claro, destinos, cts) -> int:
    original = _sops().read_bytes()
    print(f"\n  1/6 escribiendo la línea usuario:hash en el vault...")
    vault[nombre.upper()] = linea
    if not escribir_vault(vault):
        return 1
    print(f"      {VERDE}✓{FIN}")
    escritos = []

    def revertir(motivo):
        print(f"\n  {ROJO}{motivo}. Revirtiendo al hash anterior...{FIN}")
        pendientes = []
        enlaces.escribir(_sops(), original, 0o600)
        for d in escritos:
            rr = correr(_cmd_escritor(d), entrada_txt=viejo)
            if rr.returncode != 0:
                pendientes.append(f"CT{d.get('ct')} {d.get('fichero', '')}: sigue con el hash NUEVO")
        if pendientes:
            print(f"  {ROJO}NO DESHECHO, revisa a mano:{FIN}")
            for x in pendientes:
                print(f"    - {x}")
        else:
            print(f"      {VERDE}✓{FIN} vault y destinos vuelven al hash anterior")
        return 1

    print(f"  3/6 propagando a {len(destinos)} destino(s)...")
    for d in destinos:
        escritos.append(d)
        r = correr(_cmd_escritor(d), entrada_txt=linea)
        print("      " + (r.stdout or r.stderr).strip()[:160])
        if r.returncode != 0:
            return revertir("Falló al escribir un destino")
    print(f"  4/6 comprobando contra el proceso vivo...")
    mal, sin = mirar_vivo(cts, nombre, recien=True)
    if mal:
        return revertir(f"El CT{mal} no cogió el hash nuevo")
    decir_vivo(sin, "el proceso usa el hash nuevo")
    print(f"  5/6 la contraseña nueva tiene que abrir la prueba funcional...")
    suyos = los_reinicia_su_dueno(ent)
    sirve = esperan_todos(ent, suyos) or prueba_funcional(ent, claro, "con la contraseña NUEVA") is not False
    if not sirve and not suyos:
        return revertir("El proceso cogió el hash nuevo, pero la contraseña NO abre la prueba")
    print(f"\n  6/6 {VERDE}Rotado.{FIN} {nombre}: {h(viejo)} → {h(linea)}")
    decir_reinicios(ent, suyos, sirve)
    print(f"  {GRIS}Commitea el vault: git add vault/sops/services.sops.env && git commit{FIN}\n")
    return 0


def rotar(nombre, aplicar):
    sec, ent = entrada(nombre)
    if not ent:
        print(f"  {ROJO}'{nombre}' no está en el mapa.{FIN}")
        return 1
    modo = ent.get("rotacion", "interna")
    destinos = [d for d in (ent.get("destinos") or []) if isinstance(d, dict)]
    cts = sorted({str(d["ct"]) for d in destinos if d.get("ct")}, key=_orden_destino)

    print(f"\n{'═'*72}\n  Rotar {nombre}  ·  modo: {modo}  ·  destinos: {len(destinos)}\n{'═'*72}")
    if ent.get("aviso_rotacion"):
        print(f"  {AMAR}{ent['aviso_rotacion']}{FIN}")

    if modo == "no_rotar":
        print(f"  {ROJO}Marcado 'no_rotar'.{FIN}")
        print(f"  {GRIS}{(ent.get('nota') or 'Rotarlo rompe algo por diseño.').strip()}{FIN}\n")
        # En vez de solo negarse, dice qué hacer. Sin `procedimiento` en el mapa, lo dice
        # sin inventar pasos: pide declararlo.
        if ent.get("procedimiento"):
            print(f"  Procedimiento:")
            for linea in str(ent["procedimiento"]).strip().splitlines():
                print(f"    {linea.strip()}")
        else:
            print(f"  {AMAR}Sin procedimiento declarado: no se puede rotar desde aquí. Apúntalo en el mapa")
            print(f"  (campo `procedimiento`) cuando se sepa cómo se hace.{FIN}")
        print()
        return 2
    if modo == "manual":
        print(f"  {ROJO}Marcado 'manual': este secreto tiene un problema sin resolver.{FIN}")
        print(f"  {GRIS}{(ent.get('aviso_rotacion') or '').strip()}{FIN}\n")
        return 2
    if modo == "mysql":
        rol = ent.get("rol") or nombre.replace("_db", "")
        print(f"\n  Delegando en rotar-clave-bd.py (MySQL, rol {rol})...")
        r = correr(orden_mysql(rol, aplicar), t=_orden.TIEMPO_ROTACION)
        for l in r.stdout.splitlines():
            # Con un fallo se enseña todo: lo que quedó cambiado y lo que no se sabe está en las líneas de detalle.
            if r.returncode or any(x in l for x in ("Rotado", "SET PASSWORD", "ALTER", "conecta", "OK /", "Ensayo")):
                print(f"      {GRIS}{l.strip()}{FIN}")
        if r.returncode != 0:
            print(f"  {ROJO}rotar-clave-bd.py salió con código {r.returncode}.{FIN}\n")
        return 0 if r.returncode == 0 else 1
    if modo == "derivada" and ent.get("herramienta"):
        if sec == "infrastructure":
            print(f"  {AMAR}Vive en infrastructure: hace falta la clave 'infra', que no está en ninguna")
            print(f"  máquina. Rótalo con su herramienta desde donde la tengas.{FIN}\n")
            return 2
        return _rotar_derivada(nombre, ent, aplicar)
    if modo == "derivada":
        print(f"  {ROJO}El valor no es una cadena libre.{FIN}")
        print(f"  {GRIS}Es un hash, un par de claves o algo que emite un tercero. Si el")
        print(f"  motor generase 32 caracteres al azar y los escribiese ahi, el")
        print(f"  servicio se quedaria sin acceso.{FIN}\n")
        print(f"  Genera el valor con SU herramienta y guardalo a mano:")
        print(f"    bcrypt  →  htpasswd -nbB usuario 'contrasena'")
        print(f"    apr1    →  htpasswd -nb usuario 'contrasena'")
        print(f"    par JWT →  openssl genpkey -algorithm RSA -out privada.pem")
        print(f"               openssl rsa -pubout -in privada.pem -out publica.pem")
        print(f"    SSH     →  ssh-keygen -t ed25519 -f nueva")
        print(f"    TLS     →  con la CA que corresponda\n")
        print(f"  Luego:  sops {_sops().relative_to(_d().raiz)}   y despliega los CT afectados.\n")
        print(f"  {GRIS}Si el mapa declara `herramienta:` y `usuario:`, la bóveda lo genera sola.{FIN}\n")
        return 2
    if modo == "externa":
        # Se le pasa el valor de hoy para que la prueba declarada se ejecute
        # ANTES de pedir nada: una prueba mal escrita se detecta ahora, no
        # despues de rotar cuando ya no se sabe que ha fallado.
        if tutorial_externa(nombre, ent, leer_vault().get(nombre.upper())) == 1:
            return 1
        return 2
    if sec == "infrastructure":
        print(f"  {AMAR}Vive en infrastructure: hace falta la clave 'infra',")
        print(f"  que no está en ninguna máquina. Rótalo desde donde la tengas.{FIN}\n")
        return 2

    vault = leer_vault()
    clave = nombre.upper()
    if clave not in vault:
        print(f"  {ROJO}{clave} no está en el vault.{FIN}")
        return 1
    viejo = vault[clave]
    print(f"  actual: {h(viejo)}  {len(viejo)} car.")

    # 0. No rotar encima de una deriva
    print(f"\n  0/6 comprobando que el proceso vivo ya usa lo del vault...")
    mal, sin = mirar_vivo(cts, nombre)
    if mal:
        print(f"      {ROJO}El CT{mal} NO usa lo que dice el vault. Arréglalo antes de rotar:")
        print(f"      ./ops/desplegar-secretos.sh {mal} --aplicar{FIN}\n")
        return 1
    decir_vivo(sin, "punto de partida limpio")
    previa = prueba_funcional(ent, viejo, "con el valor ACTUAL")
    if previa is False:
        print(f"      {ROJO}La prueba no pasa ni con el valor de ahora: está mal escrita")
        print(f"      o el servicio no responde. Arréglalo antes de rotar.{FIN}\n")
        return 1
    if previa is None:
        print(f"      {GRIS}sin prueba funcional declarada para este secreto{FIN}")

    nuevo = conservar_prefijo(viejo, generar(max(32, min(len(viejo), 64))))
    if modo == "postgres":
        # El valor lo genera rotar-clave-bd.py en su propio ciclo; imprimir
        # aqui una huella que nunca se aplica confundio la verificacion del
        # 2026-09-05 (decia 738ce8ab83 y el vault quedo con 8b6b691dec).
        print(f"  nuevo:  {GRIS}lo genera rotar-clave-bd.py; la huella la da --verificar{FIN}")
    else:
        print(f"  nuevo:  {h(nuevo)}  {len(nuevo)} car.")

    if not aplicar:
        print(f"\n  {GRIS}Ensayo. Se rotaría en: {', '.join('CT'+c for c in cts)}")
        print(f"  Añade --aplicar para hacerlo de verdad.{FIN}\n")
        return 0

    if modo == "postgres":
        # NO se escribe el vault aqui. rotar-clave-bd.py hace su propio ciclo
        # completo —genera, escribe, ALTER ROLE, despliega y verifica— y lo
        # primero que hace es comprobar que la contrasena ACTUAL conecta.
        # Escribirla antes le hacia leer el valor NUEVO como si fuera el
        # actual, no conectaba, y abortaba. Paso el 2026-08-23 con pg_litellm.
        rol = ent.get("rol") or nombre.replace("pg_", "")
        print(f"\n  Delegando en rotar-clave-bd.py (rol {rol})...")
        r = correr([*_orden.PYTHON, "-m", "boveda.motor.rotacion.rotar_clave_bd",
                    "--rol", rol, "--aplicar"], t=_orden.TIEMPO_ROTACION)
        for l in r.stdout.splitlines():
            if r.returncode or any(x in l for x in ("Rotado", "ALTER", "desplegado", "HEALTHY", "conecta", "Falló")):
                print(f"      {GRIS}{l.strip()}{FIN}")
        if r.returncode != 0:
            print(f"  {ROJO}Falló. Revisa la salida de arriba.{FIN}\n")
            return 1
        # los destinos que NO son .env los escribe este motor
        extra = [d for d in destinos if d.get("formato") in ("yaml", "php")]
        if extra:
            print(f"  Propagando {len(extra)} destino(s) que no son .env...")
            v2 = leer_vault()[clave]
            for d in extra:
                cmd = [*_orden.PYTHON, "-m", "boveda.motor.escritores",
                       "--ct", str(d["ct"]), "--ruta", d.get("fichero", ""),
                       "--formato", d["formato"], "--clave", d["var"]]
                if d.get("dentro"):
                    cmd += ["--dentro", d["dentro"]]
                rr = correr(cmd, entrada_txt=v2)
                print("      " + (rr.stdout or rr.stderr).strip()[:150])
                if rr.returncode != 0:
                    print(f"  {ROJO}El .env se roto pero un destino extra fallo. REVISALO.{FIN}\n")
                    return 1
        print(f"\n  {VERDE}Rotado.{FIN} {nombre}\n")
        return 0

    for c in cts:
        # Lo que haría que el desplegador se negara se mira ANTES de tocar nada (R2-02), en todos los CT.
        r = correr(_orden.desplegador(c, "--previa", "--de", nombre))
        if r.returncode != 0:
            print(f"  {ROJO}No se rota: no se podría desplegar el .env del CT{c}. No se ha tocado nada.{FIN}")
            print(f"  {AMAR}{_orden.motivo(r)}{FIN}\n")
            return 1

    print(f"\n  1/6 escribiendo en el vault...")
    original = _sops().read_bytes()      # para deshacer exacto (ver `revertir`)
    vault[clave] = nuevo
    if not escribir_vault(vault):
        return 1
    print(f"      {VERDE}✓{FIN}")

    # Destinos que se han tocado o se han intentado tocar con el valor NUEVO.
    # Se incluye el que falla: su escritura pudo dejar algo a medias.
    escritos = []
    desplegados = set()     # los CT cuyo .env ha podido cambiar

    def revertir(motivo):
        """Devuelve todo al valor ANTERIOR y dice lo que no ha podido devolver.

        Orden: el vault primero (el despliegue lee de él), luego los destinos con
        formato, que el despliegue NO toca —antes solo se redesplegaban los .env, y
        un pem o un php quedaban con el valor nuevo— y al final los CT con .env.
        El vault se restaura con los bytes de antes, no con `git checkout`, que
        devolvería lo último commiteado y no necesariamente lo de antes de rotar.
        """
        print(f"\n  {ROJO}{motivo}. Revirtiendo...{FIN}")
        pendientes = []
        enlaces.escribir(_sops(), original, 0o600)
        print(f"      {VERDE}✓{FIN} vault restaurado")
        for d in escritos:
            rr = correr(_cmd_escritor(d), entrada_txt=viejo)
            if rr.returncode != 0:
                pendientes.append(f"CT{d.get('ct')} {d.get('fichero', '')}: sigue con el valor NUEVO")
        for c in cts:
            rr = correr(_orden.desplegador(c, "--aplicar", "--desatendido", "--de", nombre), t=500)
            if rr.returncode != 0:
                queda = "su .env puede tener el valor NUEVO" if c in desplegados else "su .env no se ha tocado"
                pendientes.append(f"CT{c}: no se pudo volver a desplegar; {queda} ({_orden.motivo(rr)}). "
                                  f"./ops/desplegar-secretos.sh {c} --aplicar")
        if pendientes:
            print(f"  {ROJO}NO DESHECHO, revisa a mano:{FIN}")
            for x in pendientes:
                print(f"    - {x}")
        else:
            print(f"      {VERDE}✓{FIN} destinos devueltos al valor anterior y redesplegados")

    print(f"  2/6 sin tercero que avisar (rotación interna)")

    # 3-4. Propagar a cada destino
    print(f"  3/6 propagando a {len(destinos)} destino(s)...")
    for d in destinos:
        if d.get("var") and not d.get("formato"):
            continue                     # lo escribe el deployer con el .env entero
        escritos.append(d)
        r = correr(_cmd_escritor(d), entrada_txt=nuevo)
        print("      " + (r.stdout or r.stderr).strip()[:160])
        if r.returncode != 0:
            revertir("Falló al escribir un destino")
            return 1

    print(f"  4/6 desplegando los .env y reiniciando...")
    for c in cts:
        r = correr(_orden.desplegador(c, "--aplicar", "--desatendido", "--de", nombre), t=600)
        if r.returncode != SE_PERDERIAN:
            desplegados.add(c)
        for l in r.stdout.splitlines():
            if any(x in l for x in ("HEALTHY", "UNHEALTHY", "desplegado", "ERROR", "reinicio: ninguno")):
                print(f"      {GRIS}{l.strip()}{FIN}")
        if r.returncode != 0:
            print(f"      {ROJO}{_orden.motivo(r)}{FIN}")
            revertir(f"Falló el despliegue al CT{c}")
            return 1

    print(f"  5/6 comprobando contra el proceso vivo...")
    mal, sin = mirar_vivo(cts, nombre, recien=True)
    if mal:
        revertir(f"El CT{mal} no cogió el valor nuevo")
        return 1
    decir_vivo(sin, "el proceso usa el valor nuevo")

    suyos = los_reinicia_su_dueno(ent)
    sirve = esperan_todos(ent, suyos) or prueba_funcional(ent, nuevo, "con el valor NUEVO") is not False
    if not sirve and not suyos:       # con `suyos` no se deshace: puede que la prueba conteste por uno sin reiniciar
        revertir("El proceso cogió el valor nuevo, pero el valor NO SIRVE")
        return 1

    print(f"\n  6/6 {VERDE}Rotado.{FIN} {nombre}: {h(viejo)} → {h(nuevo)}")
    decir_reinicios(ent, suyos, sirve)
    print(f"  {GRIS}Commitea el vault: git add {_sops().relative_to(_d().raiz)} && git commit{FIN}\n")
    return 0


def listar():
    m = mapa()
    grupos = {"interna": [], "postgres": [], "externa": [], "no_rotar": []}
    sin_destino = 0
    for sec in ("services", "infrastructure"):
        for n, e in (m.get(sec) or {}).items():
            if not (e.get("destinos") or []):
                sin_destino += 1
                continue
            grupos.setdefault(e.get("rotacion", "interna"), []).append((n, sec))
    print(f"\n{'═'*72}\n  Qué se puede rotar, y cómo\n{'═'*72}")
    ETIQ = {
        "interna":  (VERDE, "el motor lo hace solo"),
        "postgres": (VERDE, "el motor lo hace solo (incluye ALTER ROLE)"),
        "mysql":    (VERDE, "el motor lo hace solo (incluye SET PASSWORD)"),
        "externa":  (AMAR,  "hace falta una persona en un panel — el motor da los pasos"),
        "derivada": (AMAR,  "el valor se genera con su herramienta (hash, par de claves): "
                            "ver operar-vault-secretos, apartado B"),
        "no_rotar": (ROJO,  "rotarlo rompe algo: procedimiento aparte"),
    }
    # Hasta el 2026-10-09 se recorría una lista fija de cuatro modos y se
    # callaban los 12 `derivada` y el `mysql` (regla 11). Ahora sale todo lo que
    # hay, y un modo que no está en ETIQ se avisa en vez de esconderse.
    orden = [g for g in ETIQ if g in grupos] + sorted(g for g in grupos if g not in ETIQ)
    total = sum(len(v) for v in grupos.values())
    # Se dice de cuántos: sin ese total, 71 «con destino» se leía como si el
    # mapa tuviera 71 secretos y no cuadraba con los 100 del vault (2026-10-09).
    print(f"  {total} secretos con destino, en {len(orden)} modos "
          f"(de {total + sin_destino} en el mapa; {sin_destino} sin destino no se listan)")
    for g in orden:
        col, desc = ETIQ.get(g, (ROJO, "MODO DESCONOCIDO: revisa el mapa"))
        print(f"\n  {col}{g.upper()}{FIN} ({len(grupos[g])})  {GRIS}— {desc}{FIN}")
        for n, sec in sorted(grupos.get(g, [])):
            marca = f" {GRIS}(infrastructure: necesita la clave 'infra'){FIN}" if sec == "infrastructure" else ""
            print(f"    {n}{marca}")
    print()


def verificar_secreto(nombre) -> int:
    """Comprueba el valor que hay AHORA en el vault, sin rotar nada.

    Existe porque el camino de las rotaciones externas se limitaba a imprimir
    instrucciones: la prueba funcional declarada no llegaba a ejecutarse nunca,
    justo en las rotaciones que mas la necesitan —las que dependen de que una
    persona pegue bien un valor de un panel—.
    """
    sec, ent = entrada(nombre)
    if not ent:
        print(f"  {ROJO}'{nombre}' no está en el mapa.{FIN}")
        return 1
    valor, real = valor_del_vault(nombre)
    if not valor:
        print(f"  {ROJO}{real}{FIN}")
        return 1
    print(f"\n{'═'*72}\n  Verificar {nombre}  ·  huella {entorno.huella(valor)}"
          f"  {GRIS}({real}){FIN}\n{'═'*72}")
    pf = prueba_funcional(ent, valor, "(valor del vault)")
    cts = sorted({str(d['ct']) for d in (ent.get('destinos') or [])
                  if isinstance(d, dict) and str(d.get('ct','')).isdigit()}, key=_orden_destino)
    # Se imprime el resultado de cada CT. Antes se calculaba y no se veia, y
    # una comprobacion invisible no distingue "paso" de "no llego a correr".
    vivo = None
    if cts:
        for c in cts:
            ok = verificar_vivo(c, nombre)
            if ok is None:
                decir_vivo([c], "")
                continue
            marca = f"{VERDE}✓{FIN}" if ok else f"{ROJO}✗{FIN}"
            print(f"      {marca} proceso vivo del CT{c} usa el valor del vault")
            vivo = ok if vivo is None else vivo and ok
    print()
    if pf is False or vivo is False:
        print(f"  {ROJO}NO verificado.{FIN} "
              f"{'la prueba funcional falla' if pf is False else 'el proceso vivo no usa el valor del vault'}\n")
        return 1
    if vivo is None and (cts or pf is None):
        print(f"  {AMAR}SIN VERIFICAR: {'el valor pasa su prueba, pero ' if pf else ''}nadie ha podido mirar si sus "
              f"destinos lo usan. No revoques el anterior hasta comprobarlo a mano.{FIN}\n")
        return SIN_COMPARAR
    print(f"  {VERDE}Verificado.{FIN} Ya puedes revocar el valor anterior en el panel.\n")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--secreto")
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--lista", action="store_true")
    ap.add_argument("--verificar", action="store_true",
                    help="comprueba el valor que hay AHORA en el vault: prueba "
                         "funcional y, si aplica, contra el proceso vivo")
    a = ap.parse_args()
    if a.lista:
        listar(); return 0
    if not a.secreto:
        ap.error("hace falta --secreto o --lista")
    if a.verificar:
        return verificar_secreto(a.secreto)
    return rotar(a.secreto, a.aplicar)


if __name__ == "__main__":
    sys.exit(main())
