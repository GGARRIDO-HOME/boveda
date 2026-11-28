"""Verificación del motor (paso 3a del plan de la bóveda completa).

Tres herramientas trasladadas tal cual de las herramientas de antes (`ops/`), cada una ejecutable
con `python -m`:

  · `vivo`      — ¿el PROCESO VIVO usa lo que dice el vault? (`ops/verificar-vivo.py`)
  · `coherencia` — ¿cuadran las listas del sistema de secretos? (`ops/comprobar-coherencia.py`)
  · `ensayo`    — .env renderado frente al .env vivo, en seco (`ops/vault-ensayo.py`)

Ninguna escribe nada: son lecturas, y así se miden en seco en el arnés de paridad.
"""
