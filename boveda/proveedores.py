"""0.16.0: de qué proveedor es cada clave y qué servicios la usan. Solo lee el mapa: ni valores ni la red.

El proveedor de un secreto sale, por este orden:
  1. de su campo `proveedor`, si lo tiene («ninguno» lo saca de aquí);
  2. de la dirección de su `prueba_funcional` o de su `panel`, si es de un proveedor conocido;
  3. de su nombre o de sus variables: `panel_litellm_clave` es de LiteLLM, y `tienda_correo_token`, del servicio «correo»;
  4. de otra clave que se prueba en la misma dirección y cuyo proveedor ya se sabe;
  5. del dominio de esa dirección.

Lo que un servicio guarda para sí (su clave de sesión, su base de datos) no es la clave de un proveedor y no sale.
"""
from __future__ import annotations

import ipaddress
import re
import unicodedata

IA, FUERA, CASA = "ia", "fuera", "casa"
TEMAS = ((IA, "Modelos de IA"), (FUERA, "Otros proveedores"), (CASA, "Servicios propios"))
NINGUNO = "ninguno"
NOMBRE_VALIDO = re.compile(r"\w[\w .+&/()'-]{0,59}")

# (nombre, tema, dominios, palabras que lo delatan en el nombre del secreto o de la variable). El primero que casa, gana.
CONOCIDOS = (
    ("LiteLLM", IA, (), ("litellm",)),
    ("OmniRoute", IA, (), ("omniroute",)),
    ("Ollama", IA, ("ollama.com",), ("ollama",)),
    ("OpenRouter", IA, ("openrouter.ai",), ("openrouter",)),
    ("OpenAI", IA, ("openai.com",), ("openai",)),
    ("Anthropic", IA, ("anthropic.com", "claude.com"), ("anthropic",)),
    ("Google Gemini", IA, ("generativelanguage.googleapis.com", "aistudio.google.com"), ("gemini",)),
    ("NVIDIA", IA, ("nvidia.com",), ("nvidia",)),
    ("Mistral", IA, ("mistral.ai",), ("mistral",)),
    ("DeepSeek", IA, ("deepseek.com",), ("deepseek",)),
    ("Groq", IA, ("groq.com",), ("groq",)),
    ("Hugging Face", IA, ("huggingface.co",), ("huggingface",)),
    ("Perplexity", IA, ("perplexity.ai",), ("perplexity",)),
    ("ElevenLabs", IA, ("elevenlabs.io",), ("elevenlabs",)),
    ("Google", FUERA, ("google.com", "googleapis.com"), ("google",)),
    ("GitHub", FUERA, ("github.com",), ("github",)),
    ("GitLab", FUERA, ("gitlab.com",), ("gitlab",)),
    ("Cloudflare", FUERA, ("cloudflare.com",), ("cloudflare",)),
    ("AWS", FUERA, ("amazonaws.com", "aws.amazon.com"), ("aws",)),
    ("Microsoft", FUERA, ("microsoft.com", "microsoftonline.com", "azure.com"), ("azure", "microsoft")),
    ("Supabase", FUERA, ("supabase.com", "supabase.co"), ("supabase",)),
    ("Telegram", FUERA, ("telegram.org",), ("telegram",)),
    ("Slack", FUERA, ("slack.com",), ("slack",)),
    ("Discord", FUERA, ("discord.com",), ("discord",)),
    ("Stripe", FUERA, ("stripe.com",), ("stripe",)),
    ("Exa", FUERA, ("exa.ai",), ("exa",)),
    ("TMDB", FUERA, ("themoviedb.org",), ("tmdb",)),
)
MODOS_DE_DENTRO = ("postgres", "mysql", "derivada")      # contraseñas de base de datos y hashes: nadie de fuera las da
CLAVES_DE_MAQUINA = ("ssh", "wireguard")                 # tienen su página
# https://usuario@host:puerto/… (o [IPv6]): solo interesan el host y el puerto. Sin `urllib`: la web no lleva librerías de red.
URL = re.compile(r"https?://(?:[^\s/?#@]*@)?(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::([0-9]{1,5}))?(?=[/?#\s,;)]|$)", re.I)
DE_CASA = (".internal", ".local", ".lan", ".home", ".home.arpa", ".localhost")
SEGUNDO_NIVEL = ("co", "com", "org", "net", "gob", "gov", "ac", "edu")


def _plano(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if c.isalnum())


def _palabras(*textos) -> list:
    return [p for t in textos for p in re.split(r"[^a-z0-9]+", str(t or "").lower()) if p]


def _origen(url) -> tuple:
    """(host, puerto) de la primera dirección que haya en el texto, o ("", "")."""
    m = URL.search(str(url or ""))
    return (m.group(1).strip("[]").lower(), m.group(2) or "") if m else ("", "")


def _de_casa(host: str) -> bool:
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith(DE_CASA)


def _conocido_por_host(host: str):
    for c in CONOCIDOS:
        if any(host == d or host.endswith("." + d) for d in c[2]):
            return c
    return None


def _dominio(host: str) -> str:
    trozos = host.split(".")
    n = 3 if len(trozos) > 2 and len(trozos[-1]) == 2 and trozos[-2] in SEGUNDO_NIVEL else 2
    return ".".join(trozos[-n:])


def _servicios_de(s: dict) -> list:
    """Los servicios a los que va, una vez cada uno. Los destinos sin servicio van por su máquina."""
    vistos = {}
    for d in s["destinos"]:
        svc, ct = str(d.get("servicio") or ""), str(d.get("ct") or "")
        vistos.setdefault(svc or f"ct:{ct}", {"svc": svc, "ct": ct})
    return list(vistos.values())


def _por_nombre(s: dict, servicios) -> tuple | None:
    """(nombre, tema) por el nombre del secreto y, si no dice nada, por sus variables."""
    destinos = [set(_palabras(x["svc"])) for x in _servicios_de(s) if x["svc"]]
    for palabras in (_palabras(s["nombre"]), _palabras(*(d.get("var") for d in s["destinos"]))):
        for p in palabras:
            for nombre, tema, _, claves in CONOCIDOS:
                if p in claves:
                    return nombre, tema
        # Un servicio de aquí: con su nombre entero («mi-correo» pide «mi» y «correo»), y mejor el más largo. No vale el que
        # solo va a sí mismo (`tienda_clave` en la tienda es suya) ni el que es un trozo del nombre de a quien va
        # (`tienda_pruebas_clave` en «tienda-pruebas» no la da «tienda»).
        casan = [svc for svc in servicios if (t := set(_palabras(svc))) and t <= set(palabras)
                 and any(d != t for d in destinos or [set()]) and not any(t < d <= set(palabras) for d in destinos)]
        if casan:
            return max(casan, key=lambda svc: (len(_palabras(svc)), svc)), CASA
    return None


def nombrar(texto: str, servicios) -> tuple:
    """(nombre, tema) de lo que se ha escrito en la ficha: el conocido o el servicio que se llame así, o el texto tal cual."""
    buscado = _plano(texto)
    for nombre, tema, _, claves in CONOCIDOS:
        if buscado == _plano(nombre) or buscado in claves:
            return nombre, tema
    for svc in servicios:
        if buscado == _plano(svc):
            return svc, CASA
    return texto, FUERA


def validar_nombre(texto) -> str:
    """Lo que se escribe en la ficha, o "" para volver a lo que deduce la bóveda. ValueError si no vale."""
    t = " ".join(str(texto or "").split(" ")).strip()
    if t and not NOMBRE_VALIDO.fullmatch(t):
        raise ValueError("Escribe solo el nombre del proveedor: letras, cifras, espacios y . + & / ( ) ' -, hasta 60.")
    return NINGUNO if t.lower() == NINGUNO else t


def deducir(lista: list, servicios) -> dict:
    """{secreto: {"nombre", "tema", "como"} | None}. como: ficha, direccion, nombre, otra. `lista`, de app.secretos()."""
    servicios = sorted(servicios)
    salida: dict = {}
    origenes: dict = {}
    dudosos = []
    for s in lista:
        n = s["nombre"]
        salida[n] = None
        if s.get("proveedor"):
            if _plano(s["proveedor"]) != NINGUNO:
                nombre, tema = nombrar(s["proveedor"], servicios)
                salida[n] = {"nombre": nombre, "tema": tema, "como": "ficha"}
        elif s["es_secreto"] and s["modo"] not in MODOS_DE_DENTRO and s["tipo"] not in CLAVES_DE_MAQUINA:
            direcciones = [o for o in (_origen((s["prueba"] or {}).get("url")), _origen(s["panel_texto"])) if o[0]]
            c = next((c for h, _ in direcciones if (c := _conocido_por_host(h))), None)
            if c:
                salida[n] = {"nombre": c[0], "tema": c[1], "como": "direccion"}
            elif r := _por_nombre(s, servicios):
                salida[n] = {"nombre": r[0], "tema": r[1], "como": "nombre"}
            else:
                dudosos.append((s, direcciones))
                continue
            for o in direcciones:
                if not _conocido_por_host(o[0]):
                    origenes.setdefault(o, salida[n])
    for s, direcciones in dudosos:
        igual = next((origenes[o] for o in direcciones if o in origenes), None)
        if igual:
            salida[s["nombre"]] = {**igual, "como": "otra"}
        elif direcciones and s["destinos"]:
            host = direcciones[0][0]
            if not _de_casa(host):
                salida[s["nombre"]] = {"nombre": _dominio(host), "tema": FUERA, "como": "direccion"}
            elif not re.fullmatch(r"[0-9.:a-f]*[.:][0-9.:a-f]*", host):        # una IP no dice de quién es
                salida[s["nombre"]] = {"nombre": host.split(".")[0], "tema": CASA, "como": "direccion"}
    return salida


def construir(lista: list, despliegues: dict) -> dict:
    """Lo que enseña la página. -> {temas: [{tema, titulo, proveedores: [{nombre, servicio, claves}]}],
    servicios: [{svc, ct, claves}], sin: [nombres], n_claves, n_proveedores, compartidas}

    Una clave: {secreto, como, usan: [{svc, ct}], compartida (la usan dos servicios o más), propia (es la que el proveedor
    lleva dentro: quien la tiene entra como él)}."""
    de = deducir(lista, despliegues)
    grupos: dict = {}
    por_servicio: dict = {}
    sin = []
    for s in lista:
        p = de[s["nombre"]]
        if p is None:
            if s["modo"] == "externa" and s["es_secreto"] and not s.get("proveedor") and s["tipo"] not in CLAVES_DE_MAQUINA:
                sin.append(s["nombre"])
            continue
        todos = _servicios_de(s)
        usan = [x for x in todos if _plano(x["svc"]) != _plano(p["nombre"])]
        dentro = len(usan) < len(todos)
        if dentro and not usan and p["como"] != "ficha":
            continue                                             # suya y de nadie más
        clave = {"secreto": s["nombre"], "proveedor": p["nombre"], "como": p["como"], "usan": usan,
                 "compartida": len(usan) > 1, "propia": bool(dentro and usan and s["modo"] == "interna")}
        g = grupos.setdefault(_plano(p["nombre"]), {"nombre": p["nombre"], "tema": p["tema"], "claves": [], "servicio": next(
            (svc for svc in sorted(despliegues) if _plano(svc) == _plano(p["nombre"])), "")})
        g["claves"].append(clave)
        for x in usan:
            por_servicio.setdefault((x["svc"], x["ct"]), []).append(clave)
    # Un servicio de casa del que solo hay claves sin servicio (la contraseña de su web) no es proveedor de nadie.
    grupos = {k: g for k, g in grupos.items()
              if g["tema"] != CASA or any(c["usan"] or c["como"] == "ficha" for c in g["claves"])}
    temas = [{"tema": t, "titulo": titulo, "proveedores": sorted((g for g in grupos.values() if g["tema"] == t),
                                                                key=lambda g: _plano(g["nombre"]))} for t, titulo in TEMAS]
    claves = [c for g in grupos.values() for c in g["claves"]]
    quedan = {id(c) for c in claves}
    return {"temas": [t for t in temas if t["proveedores"]],
            "servicios": [{"svc": svc, "ct": ct, "claves": suyas} for (svc, ct), v in sorted(por_servicio.items(), key=lambda kv: (not kv[0][0], kv[0]))
                          if (suyas := sorted((c for c in v if id(c) in quedan), key=lambda c: _plano(c["proveedor"])))],
            "sin": sorted(sin), "n_claves": len(claves), "n_proveedores": len(grupos),
            "compartidas": sum(c["compartida"] for c in claves)}
