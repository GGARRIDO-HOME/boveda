# Mutantes de la 0.8.6: el autor de los commits en un repo de datos sin autor (boveda/motor/paquete.py `_autor`).
T = "tests/test_086_autor.py::"
MP = "boveda/motor/paquete.py"

MUTANTES = [
    ("086: sin autor, git se niega", MP,
     '        r = self._correr(["git", *self._git_cfg(hooks=True), *self._autor(), "commit", "-m", mensaje, "--", *ficheros],',
     '        r = self._correr(["git", *self._git_cfg(hooks=True), "commit", "-m", mensaje, "--", *ficheros],',
     f"{T}test_sin_autor_firma_como_la_boveda"),
    ("086: el autor del repo se pisa", MP,
     '        return [] if nombre and correo else ["-c", f"user.name={nombre or \'boveda\'}",',
     '        return ["-c", "user.name=boveda", "-c", "user.email=boveda@localhost"] if True else ["-c", f"user.name={nombre or \'boveda\'}",',
     f"{T}test_con_autor_se_respeta"),
    ("086: los hooks no reciben el intérprete del motor", MP,
     '        env["BOVEDA_PYTHON"] = self.python\n', "",
     f"{T}test_los_hooks_reciben_el_interprete_del_motor {T}test_un_hook_que_usa_el_motor_deja_publicar"),
]
