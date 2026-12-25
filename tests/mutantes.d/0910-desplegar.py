"""0.9.10 · Mutantes de confirmar variables sobrantes y retirar."""
MUTANTES = [
    ('0910: export no es la misma variable', 'boveda/motor/desplegador.py',
     '    return EXPORT.sub("", linea.split("=", 1)[0].strip())',
     '    return linea.split("=", 1)[0].strip()',
     'tests/test_0910_auditoria_desplegar.py::test_export_es_la_misma_variable'),
    ('0910: confirmar vale para cualquier programa', 'boveda/motor/desplegador.py',
     'and f"{de.get(r)}:{v}" not in self.quitar]',
     'and not any(q.endswith(f":{v}") for q in self.quitar)]',
     'tests/test_0910_auditoria_desplegar.py::test_confirmar_para_un_programa_no_vale_para_otro'),
    ('0910: retirar quita en todas las máquinas', 'boveda/app.py',
     'for svc, var in suyas if desp[svc]["ct"] == ct) or None',
     'for svc, var in suyas) or None',
     'tests/test_0910_auditoria_desplegar.py::test_retirar_quita_cada_variable_solo_en_su_programa'),
    ('0910: repetir un retirar no acaba', 'boveda/app.py',
     '                | {(d["servicio"], d["var"]) for d in f["destinos"] if d.get("servicio") in desp and d.get("var")',
     '                | {(d["servicio"], d["var"]) for d in [] if d.get("servicio") in desp and d.get("var")',
     'tests/test_0910_auditoria_desplegar.py::test_retirar_se_puede_repetir_si_la_primera_entrega_fallo'),
]
