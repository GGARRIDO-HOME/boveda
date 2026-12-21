"""0.9.0: manda un aviso por un canal (docs/DISENO-0.9.md §4). Lo lanza la web (`boveda/avisos.py`), que no abre
conexiones de red (tests/test_web_seguridad.py): como el despliegue, lo que sale a la red sale de un hijo.

    python -I -B -m boveda.motor.avisos enviar      < {"tipo", "datos", "secretos", "asunto", "texto"}

`tipo` es correo, telegram o webhook. `datos` son los campos que no son secretos (servidor, puerto, chat…) y
`secretos` los que sí (contraseña, token, URL del webhook, valor de la cabecera): llegan por stdin, nunca por argv ni
por el entorno, y no salen en lo que se imprime. Salida: JSON {"ok": bool, "motivo": texto sin secretos}.
Códigos: 0 enviado · 1 no se pudo · 2 petición no válida.
"""
from __future__ import annotations

import datetime as _dt
import email.message
import email.utils
import json
import smtplib
import ssl
import sys
import urllib.error
import urllib.request

from ..avisos_forma import TOPE_TEXTO, Invalido, validar  # noqa: F401  (TOPE_TEXTO: lo usan las pruebas)

TIEMPO = 15
TOPE_ENTRADA = 64 * 1024


def _correo(v: dict) -> None:
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = v["remitente"], v["destinatario"], v["asunto"]
    m["Date"] = email.utils.formatdate(localtime=False)
    m["Message-ID"] = email.utils.make_msgid(domain="boveda")
    m.set_content(v["texto"])
    contexto = ssl.create_default_context()
    if v["seguridad"] == "ssl":
        s = smtplib.SMTP_SSL(v["servidor"], v["puerto"], timeout=TIEMPO, context=contexto)
    else:
        s = smtplib.SMTP(v["servidor"], v["puerto"], timeout=TIEMPO)
    with s:
        if v["seguridad"] == "starttls":
            s.starttls(context=contexto)
        if v["usuario"]:
            s.login(v["usuario"], v["contrasena"])
        s.send_message(m)


def _post(url: str, cuerpo: bytes, cabeceras: dict) -> None:
    pet = urllib.request.Request(url, data=cuerpo, method="POST", headers={"User-Agent": "boveda", **cabeceras})
    # Sin redirecciones: una 30x no lleva el aviso (ni la cabecera) a otro sitio.
    abridor = urllib.request.build_opener(_SinRedireccion, urllib.request.HTTPSHandler(
        context=ssl.create_default_context()))
    with abridor.open(pet, timeout=TIEMPO) as r:
        if not 200 <= r.status < 300:
            raise _Http(r.status)


class _Http(Exception):
    def __init__(self, codigo: int):
        super().__init__(codigo)
        self.codigo = codigo


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Http(code)


def _telegram(v: dict) -> None:
    cuerpo = json.dumps({"chat_id": v["chat"], "text": f"{v['asunto']}\n\n{v['texto']}",
                         "disable_web_page_preview": True}).encode()
    _post(f"https://api.telegram.org/bot{v['token']}/sendMessage", cuerpo, {"Content-Type": "application/json"})


def _webhook(v: dict) -> None:
    cuerpo = json.dumps({"origen": "boveda", "evento": v["evento"], "asunto": v["asunto"], "texto": v["texto"],
                         "cuando": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")},
                        ensure_ascii=False).encode()
    cab = {"Content-Type": "application/json"}
    if v["cabecera"]:
        cab[v["cabecera"]] = v["valor_cabecera"]
    _post(v["url"], cuerpo, cab)


def enviar(v: dict) -> tuple[bool, str]:
    """-> (ok, motivo). El motivo nunca lleva un secreto: solo la clase del fallo y, si lo hay, el código HTTP."""
    try:
        {"correo": _correo, "telegram": _telegram, "webhook": _webhook}[v["tipo"]](v)
        return True, "enviado"
    except _Http as e:
        return False, f"el servidor contestó {e.codigo}"
    except urllib.error.HTTPError as e:
        return False, f"el servidor contestó {e.code}"
    except smtplib.SMTPAuthenticationError:
        return False, "el servidor de correo no aceptó el usuario o la contraseña"
    except smtplib.SMTPException as e:
        return False, f"el servidor de correo lo rechazó ({type(e).__name__})"
    except ssl.SSLError:
        return False, "fallo de TLS (certificado o protocolo)"
    except (urllib.error.URLError, OSError) as e:
        razon = getattr(e, "reason", None)
        return False, f"no se pudo conectar ({type(razon).__name__ if razon is not None else type(e).__name__})"


def main(argv=None, stdin=None, stdout=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    if argv != ["enviar"]:
        print(json.dumps({"ok": False, "motivo": "uso: python -m boveda.motor.avisos enviar"}), file=stdout)
        return 2
    crudo = stdin.read(TOPE_ENTRADA + 1)
    try:
        if len(crudo) > TOPE_ENTRADA:
            raise Invalido("petición demasiado grande")
        v = validar(json.loads(crudo.decode("utf-8")))
    except (Invalido, ValueError, UnicodeDecodeError) as e:
        print(json.dumps({"ok": False, "motivo": str(e) if isinstance(e, Invalido) else "petición no válida"},
                         ensure_ascii=False), file=stdout)
        return 2
    ok, motivo = enviar(v)
    print(json.dumps({"ok": ok, "motivo": motivo}, ensure_ascii=False), file=stdout)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
