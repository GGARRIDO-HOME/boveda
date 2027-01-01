"""Genera las plantillas .env.template desde el registro y rendera un .env final.

Trasladado tal cual de las herramientas de antes (`ops/vault-render.py`, paso 2d del plan de la
bóveda completa): las rutas salen de `boveda.motor.datos`, y el render se puede
pedir en memoria (`renderizar`) además de por la orden de siempre.

Dos modos:

  --plantillas    Escribe la plantilla de cada servicio (services/<svc>/.env.template)
  --render <svc>  Rendera el .env de un servicio sustituyendo ${SECRET:x}
                  por los valores del vault (cifrado). --stdout lo escribe por
                  stdout, que es como lo usa el desplegador.

El renderer SÓLO sustituye ${SECRET:id}. No ejecuta shell, no expande $VAR.
Es declarativo: si aparece algo que no es ${SECRET:...}, se deja tal cual.

NO IMPRIME VALORES (salvo el .env en --stdout). Solo nombres, huellas y diffs.

    python -m boveda.motor.render --plantillas
    python -m boveda.motor.render --render litellm --stdout
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field

from . import datos as _datos
from .lineas import lineas, tiene_separador_raro

VERDE, ROJO, AMAR, GRIS, FIN_ = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"

P_SECRET = re.compile(r'\$\{SECRET:([a-z0-9_]+)\}')


def h(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()[:10]


@dataclass
class Render:
    """Lo que sale de renderizar un servicio. `avisos` va a stderr: POR QUÉ,
    en modo --stdout el .env sale por stdout, y cualquier mensaje que comparta
    ese canal acaba DENTRO del fichero desplegado. No es teórico: los .env de
    los CT 113 y 110 llegaron a producción con un aviso de primera fila,
    códigos de color ANSI incluidos."""
    rc: int
    texto: str = ""
    lineas: int = 0
    avisos: list = field(default_factory=list)
    ajenos: list = field(default_factory=list)      # 0.9.10: secretos que pide y el mapa no destina a este programa


def cargar_secrets(d: _datos.Datos | None = None, avisos: list | None = None) -> dict:
    """Descifra los ficheros SOPS y devuelve {NOMBRE: valor}."""
    d = d or _datos.datos()
    avisos = avisos if avisos is not None else []
    secrets = {}
    for path, fmt in [(d.servicios, "env"), (d.infra, "yaml")]:
        if not path.exists():
            continue
        cmd = ["sops", "-d", str(path)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                if path == d.infra:
                    avisos.append(f"  {GRIS}No se puede descifrar {path.name} (clave 'infra' no presente)."
                                  f" Servicios que solo necesitan services seguirán funcionando.{FIN_}")
                    continue
                avisos.append(f"  {ROJO}Error descifrando {path.name}: {r.stderr.strip()}{FIN_}")
                continue
        except Exception as e:
            avisos.append(f"  {ROJO}Error descifrando {path.name}: {e}{FIN_}")
            continue

        if fmt == "env":
            for linea in lineas(r.stdout):
                linea = linea.strip()
                if not linea or linea.startswith("#") or "=" not in linea:
                    continue
                k, v = linea.split("=", 1)
                secrets[k.strip()] = v
        else:
            import yaml
            data = yaml.safe_load(r.stdout)
            if data:
                for k, v in data.items():
                    if v is not None:
                        secrets[k] = str(v)
    return secrets


P_HUECO_ML = re.compile(r"^#\s*([A-Za-z_][A-Za-z0-9_]*)=\.\.\.\s*$")     # «# JWT_KEY=...», de generar_plantillas


def lineas_env_ml(servicio: str, d: _datos.Datos, secrets: dict, faltan: list) -> dict:
    """{VAR: 'VAR="…"'} de los destinos env_ml del programa `servicio`, con el valor escapado por el mismo escritor
    que usa la entrega (formatos env_ml: salto final repuesto; \\, " y saltos escapados). Un secreto que no se
    puede leer va a `faltan`: sin él, el render quitaría la línea del CT."""
    import yaml
    from .escritores import formatos
    try:
        mapa = yaml.safe_load(d.mapa.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}
    out = {}
    for seccion in ("services", "infrastructure"):
        for nombre, e in (mapa.get(seccion) or {}).items():
            for dest in ((e.get("destinos") or []) if isinstance(e, dict) else []):
                if not (isinstance(dest, dict) and dest.get("formato") == "env_ml"
                        and dest.get("servicio") == servicio and dest.get("var")):
                    continue
                var = str(dest["var"])
                clave = str(nombre).upper() if seccion == "services" else str(nombre).lower()
                if clave not in secrets:
                    faltan.append(clave)
                    continue
                v = secrets[clave]
                if seccion == "services":
                    v = v.replace("\\n", "\n")            # sops escribe los saltos de un .env como \n
                out[var] = formatos._aplicar_env_ml("env_ml", f"{var}=\n", var, None, v).rstrip("\n")
    return out


def pedidos_sin_destino(servicio: str, d: _datos.Datos, pedidos: set) -> list:
    """Los secretos que pide la plantilla y que el mapa no destina a este programa. Así se nota una referencia que
    llegó con un fichero importado o con un «Traer» (auditoría 2026-12). Uno que ni está en el mapa (un sobrante del
    vault) tampoco es de este programa."""
    import yaml
    try:
        mapa = yaml.safe_load(d.mapa.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return []
    fuera = []
    for n in sorted(pedidos):
        e = next((s[n.lower()] for s in (mapa.get("services") or {}, mapa.get("infrastructure") or {})
                  if n.lower() in s), None)
        if not (isinstance(e, dict) and any(isinstance(x, dict) and x.get("servicio") == servicio
                                            for x in e.get("destinos") or [])):
            fuera.append(n)
    return fuera


def lo_usan(secreto: str, servicios: list, ct, d: _datos.Datos) -> set:
    """0.17.0: de los programas de `ct`, los que reciben `secreto` (en su plantilla, o en un destino del mapa con otro formato): los
    que hay que entregar y reiniciar cuando cambia. Ante la duda, todos: con un destino de esa máquina que no dice de qué programa es,
    con una plantilla que no se puede leer, o si no lo usa ninguno."""
    import yaml
    n = secreto.lower()
    suyo = lambda x: x == n or x.startswith(n + "__")            # noqa: E731 - pdm_tokens y su parte pdm_tokens__n5
    try:
        mapa = yaml.safe_load(d.mapa.read_text()) or {}
        destinos = [x for s in ("services", "infrastructure") for k, e in (mapa.get(s) or {}).items()
                    if suyo(str(k).lower()) and isinstance(e, dict) for x in e.get("destinos") or []
                    if isinstance(x, dict) and str(x.get("ct")) == str(ct)]
        usan = {x["servicio"] for x in destinos if x.get("servicio") in servicios}
        if any(not x.get("servicio") for x in destinos):
            return set(servicios)
        for s in servicios:
            if any(suyo(x) for x in P_SECRET.findall(d.plantilla(s).read_text(encoding="utf-8", errors="replace"))):
                usan.add(s)
    except (OSError, yaml.YAMLError, _datos.ErrorDatos):
        return set(servicios)
    return usan or set(servicios)


def renderizar(servicio: str, d: _datos.Datos | None = None, secrets: dict | None = None) -> Render:
    """El .env de un servicio, en memoria. rc 0 si se pudo renderizar entero."""
    d = d or _datos.datos()
    out = Render(1)
    try:
        tpl_path = d.plantilla(servicio)
    except _datos.ErrorDatos as e:
        out.avisos.append(f"  {ROJO}No hay plantilla que se pueda usar para '{servicio}': {e}{FIN_}")
        return out
    if not tpl_path.exists():
        out.avisos.append(f"  {ROJO}No existe plantilla para '{servicio}'{FIN_}")
        return out

    if secrets is None:
        secrets = cargar_secrets(d, out.avisos)
    if not secrets:
        out.avisos.append(f"  {ROJO}No se pudieron cargar los secrets{FIN_}")
        return out

    # En bytes: `read_text` cambia «\r» por un salto de línea, y lo que en el parche era un comentario pasaba a ser una
    # variable de verdad (auditoría 2026-12).
    template = tpl_path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")
    if tiene_separador_raro(template):
        out.avisos.append(f"  {ROJO}La plantilla de '{servicio}' lleva un salto de línea que no es normal (un «\\r» suelto, "
                          f"U+2028…): mira quién lo puso. No se entrega.{FIN_}")
        return out
    faltan = []
    lineas_out = []
    pedidos = set()
    # 0.8.12: las variables multilínea del programa (destino env_ml) van en el render, escapadas como las escribe el
    # destino. Antes la plantilla las tenía como comentario: «Aplicar» escribía el PEM en su línea y, acto seguido,
    # el .env entero sin ella (CT 121), y la simulación las daba como «solo en el CT».
    ml = lineas_env_ml(servicio, d, secrets, faltan)
    for linea in lineas(template):
        hueco = P_HUECO_ML.match(linea)
        if hueco and hueco.group(1) in ml:
            lineas_out.append(ml.pop(hueco.group(1)))
            continue
        if linea.lstrip().startswith("#") or not linea.strip():     # la misma regla que `desplegador.comparar`
            lineas_out.append(linea)
            continue
        if linea.split("=", 1)[0].strip() in ml:
            ml.pop(linea.split("=", 1)[0].strip())      # la plantilla ya la trae: manda la plantilla

        def sustituir(m):
            nombre = m.group(1).upper()
            pedidos.add(nombre)
            if nombre in secrets:
                return secrets[nombre]
            faltan.append(nombre)
            return m.group(0)
        lineas_out.append(P_SECRET.sub(sustituir, linea))

    lineas_out += list(ml.values())                     # sin hueco en la plantilla: al final
    renderizado = "\n".join(lineas_out)
    lineas_reales = [l for l in lineas(renderizado) if l.strip() and not l.lstrip().startswith("#")]
    render_plano = "\n".join(lineas_reales) + "\n"

    if faltan:
        out.avisos.append(f"  {ROJO}Faltan secretos: {', '.join(faltan)}{FIN_}")
        return out

    # Un ${SECRET:...} que NO casa con P_SECRET (mayúsculas, un guion, un
    # espacio) no entra en `faltan`: la línea saldría tal cual y el desplegador
    # la llevaría a producción como valor literal. Pasó el 2026-09-05.
    sin_resolver = [l.split("=", 1)[0] for l in lineas_reales if "${SECRET:" in l]
    if sin_resolver:
        out.avisos.append(f"  {ROJO}Referencias sin resolver (¿nombre en mayusculas?): "
                          f"{', '.join(sin_resolver)}{FIN_}")
        return out

    out.ajenos = ajenos = pedidos_sin_destino(servicio, d, pedidos)
    if ajenos:
        # La web lee esta línea (interpretes.AJENOS): si cambia, cambia allí.
        out.avisos.append(f"  {ROJO}OJO: la plantilla de '{servicio}' pide {', '.join(ajenos)}, y el mapa no le destina "
                          f"eso. Mira quién lo puso antes de aplicar.{FIN_}")
    out.rc, out.texto, out.lineas = 0, render_plano, len(lineas_reales)
    return out


def generar_plantillas(d: _datos.Datos | None = None) -> None:
    import yaml
    d = d or _datos.datos()
    mapa = yaml.safe_load(d.mapa.read_text())
    por_servicio = defaultdict(list)
    for sec in ("services", "infrastructure"):
        for nombre, ent in (mapa.get(sec) or {}).items():
            for dest in ent.get("destinos", []):
                svc = dest.get("servicio")
                if not svc:
                    continue
                por_servicio[svc].append({
                    "var": dest.get("var", "?"), "secreto": nombre, "ct": dest.get("ct", "?"),
                    "plantilla": dest.get("plantilla"), "fichero": dest.get("fichero"),
                    "fmt": dest.get("formato"), "multilinea": dest.get("multilinea", False),
                    "seccion": sec,
                })

    escritas = 0
    for svc in sorted(por_servicio):
        entradas = por_servicio[svc]
        tpl_path = d.plantilla(svc)
        tpl_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"# Plantilla para {svc}",
                 "# Las referencias ${SECRET:x} se resuelven contra",
                 "# vault/sops/services.sops.env y vault/sops/infrastructure.sops.yaml",
                 "# NO editar valores: rotar = editar SOPS y re-desplegar",
                 ""]
        for e in sorted(entradas, key=lambda x: x["var"]):
            if e.get("multilinea"):
                lines.append(f"# {e['var']} — multilínea (PEM), vive en infrastructure.sops.yaml")
                lines.append(f"# {e['var']}=...")
                continue
            if e.get("plantilla"):
                lines.append(f"{e['var']}={e['plantilla']}".replace("{}", "${SECRET:" + e["secreto"] + "}"))
            elif e.get("fmt") == "php":
                lines.append(f"# {e['var']} — se despliega en PHP, no en .env")
                lines.append(f"# {e['var']}=${{SECRET:{e['secreto']}}}")
            else:
                lines.append(f"{e['var']}=${{SECRET:{e['secreto']}}}")
        tpl_path.write_text("\n".join(lines) + "\n")
        escritas += 1
        print(f"  {VERDE}escrita{FIN_} {tpl_path}")
    print(f"\n  {escritas} plantillas escritas en services/")


def render(servicio: str, aplicar: bool = False, stdout_mode: bool = False) -> int:
    """La orden de siempre: avisos a stderr, el .env por stdout en --stdout."""
    r = renderizar(servicio)
    for a in r.avisos:
        print(a, file=sys.stderr)
    if r.rc != 0:
        return 1
    if stdout_mode:
        sys.stdout.write(r.texto)
        return 0
    print(f"  {VERDE}Renderizado{FIN_} {servicio}: {r.lineas} variables, "
          f"{len(r.texto)} bytes, huella={h(r.texto)}", file=sys.stderr)
    if aplicar:
        print(f"  {AMAR}--aplicar no implementado todavía: usar desplegar-secretos.sh{FIN_}")
    else:
        print(f"  {GRIS}Dry-run. Añade --aplicar para desplegar.{FIN_}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--plantillas" in argv:
        generar_plantillas()
        return 0
    if "--render" in argv:
        idx = argv.index("--render")
        if idx + 1 >= len(argv):
            print("Uso: --render <servicio> [--aplicar]", file=sys.stderr)
            return 1
        return render(argv[idx + 1], "--aplicar" in argv, "--stdout" in argv)
    print("Uso:")
    print("  python -m boveda.motor.render --plantillas")
    print("  python -m boveda.motor.render --render <servicio> [--aplicar]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
