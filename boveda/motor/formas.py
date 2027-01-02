"""La forma de las credenciales conocidas (un token de GitHub, una clave de OpenAI, un PEM…). Solo texto: ni lee ni ejecuta nada, así que
también lo usa la web (0.19.0), que no importa el motor. Estaba en `huellas.py`.
"""
from __future__ import annotations

import re

# Credenciales con FORMATO reconocible que pueden no estar en el vault.
# Por qué (2026-10-09): el informe de auditoría del 22-08 llevaba una
# CONTEXT7_API_KEY real que no estaba en el vault, y ningún detector la vio,
# porque todos comparaban contra el vault. Un ejemplo truncado de la
# documentación («github_pat_...») no casa: se exige el cuerpo entero.
FORMATOS = {
    "context7":        r"ctx7sk-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    "github_pat":      r"github_pat_[A-Za-z0-9_]{60,}",
    "github_token":    r"gh[pousr]_[A-Za-z0-9]{36,}",
    "openai_o_compat": r"sk-(?:proj-|or-v1-|ant-[a-z0-9]+-)?[A-Za-z0-9_-]{32,}",
    "google_api":      r"AIza[0-9A-Za-z_-]{35}",
    "slack":           r"xox[abposr]-[0-9A-Za-z-]{20,}",
    "telegram_bot":    r"\b[0-9]{8,10}:AA[0-9A-Za-z_-]{33}\b",
    "nvidia":          r"nvapi-[A-Za-z0-9_-]{40,}",
    "hashicorp_vault": r"\bhvs\.[A-Za-z0-9_-]{20,}",
    # La cabecera sola aparece como ejemplo en docs y pruebas: se exige el cuerpo.
    "clave_privada":   r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----(?:\s|\\n)*[A-Za-z0-9+/=]{64}",
}
_FORMATOS = re.compile("|".join(f"(?P<{n}>{p})" for n, p in FORMATOS.items()))


def buscar_formatos(texto: str) -> list:
    """-> [(formato, inicio, fin)] de credenciales reconocibles por su forma."""
    if not texto:
        return []
    return [(m.lastgroup, m.start(), m.end()) for m in _FORMATOS.finditer(texto)]


def tapar_formatos(texto: str) -> str:
    return _FORMATOS.sub(lambda m: f"‹credencial:{m.lastgroup}›", texto) if texto else texto
