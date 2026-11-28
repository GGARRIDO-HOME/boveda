# Mutantes de la 0.4, fase 2: modo personal (docs/PERSONAL.md). Pruebas en tests/test_040_personal.py.
T = "tests/test_040_personal.py::"
CF = "boveda/config.py"

MUTANTES = [
    ("041-01: personal admite BOVEDA_MOTOR", CF,
     '            if self.motor:\n                raise ErrorConfig("En modo personal',
     '            if False:\n                raise ErrorConfig("En modo personal',
     f"{T}test_personal_rechaza_lo_que_no_es_suyo"),
    ("041-02: personal arranca con BOVEDA_SIN_TAILSCALE", CF,
     '            if self.sin_tailscale:\n                raise ErrorConfig("El modo personal',
     '            if False:\n                raise ErrorConfig("El modo personal',
     f"{T}test_personal_rechaza_lo_que_no_es_suyo"),
    ("041-03: personal con tailscale y sin logins arranca", CF,
     '            if self.acceso == "tailscale" and not self.logins:\n                raise ErrorConfig("Modo personal',
     '            if False:\n                raise ErrorConfig("Modo personal',
     f"{T}test_personal_rechaza_lo_que_no_es_suyo"),
    ("041-04: personal mira la marca de /etc (entraría en /instalar sin ayudante)", CF,
     'marca=None if personal else _ruta(', 'marca=_ruta(',
     f"{T}test_personal_desde_el_entorno_pone_todo_bajo_el_estado"),
    ("041-05: sin bóveda, /entrar manda a /arranque (bucle)", "boveda/app.py",
     '                and request.blueprint != "acceso"):', "):",
     f"{T}test_sin_boveda_y_sin_entrar_no_hay_bucle_de_redirecciones"),
    ("041-06: la consola crea el estado también en producción", "boveda/acceso_cli.py",
     '        if cfg.modo != "produccion":\n            # personal', '        if True:\n            # personal',
     f"{T}test_la_consola_no_crea_el_estado_en_produccion"),
    ("041-07: el canal de agentes se abre fuera de producción", CF,
     '        if self.modo != "produccion":\n            raise ErrorConfig(f"El canal de agentes',
     '        if False:\n            raise ErrorConfig(f"El canal de agentes',
     f"{T}test_personal_no_abre_el_canal_de_agentes"),
]
