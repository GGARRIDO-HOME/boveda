"""Rotación de secretos (paso 3c del plan de la bóveda completa).

Herramientas trasladadas tal cual de las herramientas de antes (`ops/`), cada una ejecutable con `python -m`:

  · `rotar`           — rota un secreto y lo propaga (`ops/rotar.py`)
  · `rotar_clave_bd`  — ALTER ROLE / SET PASSWORD de PostgreSQL y MariaDB (`ops/rotar-clave-bd.py`)
  · `boveda_cli`      — rotación línea a línea, con cerrojo, diario y `reanudar` (`ops/boveda.py`)
  · `menu`            — menú para las credenciales que rota una persona (`ops/rotar-menu.py`)
  · `pendientes`      — qué falta rotar, derivado del registro (`ops/pendientes-rotacion.py`)

Los textos que imprimen no cambian, aunque citen `ops/…`: son instrucciones para quien usa
las herramientas de antes, y esos nombres siguen existiendo como envoltorios después del corte.
"""
