"""El canal de agentes: el segundo listener, que solo sirve la API (`/api/agente/`) a nodos etiquetados.

Es un envoltorio WSGI alrededor de la MISMA aplicación, con dos garantías que no dependen de cabeceras:
  1. Solo pasan las rutas de `/api/agente/`. Cualquier otra ruta (la web de personas) responde 404 sin
     llegar a la aplicación ni a la identidad de nadie.
  2. Solo pasa un nodo que `tailscale whois` identifica con una etiqueta de agente (boveda/nodos_agentes.py).
La aplicación marca la petición como «canal de agentes» SOLO porque este envoltorio pone
`boveda.canal` en el entorno WSGI: una cabecera HTTP no puede crear esa clave. Así, en este canal no se
aplica el login de Tailscale (un nodo de agente no lo tiene) ni las sesiones; la API exige su testigo.
"""
import json

PREFIJO = "/api/agente/"


def _responder(start_response, codigo: int, cuerpo: dict):
    datos = json.dumps(cuerpo).encode()
    start_response(f"{codigo} {'Not Found' if codigo == 404 else 'Forbidden'}",
                   [("Content-Type", "application/json"), ("Content-Length", str(len(datos))),
                    ("Cache-Control", "no-store")])
    return [datos]


class CanalAgentes:
    def __init__(self, app, nodos):
        self.app = app
        self.nodos = nodos

    def __call__(self, environ, start_response):
        if not environ.get("PATH_INFO", "").startswith(PREFIJO):
            return _responder(start_response, 404, {"error": "no existe"})
        admitido, quien = self.nodos.comprobar(environ.get("REMOTE_ADDR", ""))
        if not admitido:
            return _responder(start_response, 403, {"error": "este nodo no es de agente"})
        environ["boveda.canal"] = "agentes"
        environ["boveda.nodo"] = quien
        return self.app(environ, start_response)
