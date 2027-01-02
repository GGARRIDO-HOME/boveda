"""0.13.0: qué puede hacer cada persona en la web. Hasta la 0.12.0 quien entraba y sabía la frase lo podía todo.

Tres papeles, cada uno con lo del anterior:
  proponer      ve los nombres de secretos y servicios y manda propuestas. No desbloquea: su sesión nunca tiene la identidad.
  aprobar       desbloquea con SU frase (boveda/llaves.py) y trabaja: secretos, servicios, entregas, y revisar propuestas.
  administrar   además, las personas, los agentes, las máquinas, el repositorio, las versiones, los avisos y la firma.

Se decide AQUÍ y en un solo sitio (`antes()` de app.py), por la vista a la que va la petición. Una vista que no esté en la tabla es de
quien administra: olvidarse de ponerla la cierra, no la abre. tests/test_0130_roles.py recorre todas las rutas.

Sin usuarios propios (`BOVEDA_ACCESO=tailscale`, taller, demo) no hay papeles: quien entra administra, como antes.
"""
from __future__ import annotations

PROPONER, APROBAR, ADMINISTRAR = ROLES = ("proponer", "aprobar", "administrar")
NOMBRE = {PROPONER: "Proponer", APROBAR: "Aprobar", ADMINISTRAR: "Administrar"}
QUE = {
    PROPONER: "Ve los nombres de los secretos y los servicios y manda propuestas. No puede abrir la bóveda ni ver un valor.",
    APROBAR: "Abre la bóveda con su propia frase: guarda, cambia, ve y entrega secretos, y revisa las propuestas.",
    ADMINISTRAR: "Lo anterior, y además las personas, los agentes, las máquinas, el repositorio, las versiones y los avisos.",
}


def puede(rol: str | None, hace_falta: str) -> bool:
    """Un papel que no se conoce no puede nada (ni proponer)."""
    return rol in ROLES and ROLES.index(rol) >= ROLES.index(hace_falta)


def _tabla() -> dict:
    t = {}
    for v in ("static", "ayuda", "bloquear", "sesion_estado", "sesion_seguir",
              "acceso.cuenta", "acceso.contrasena", "acceso.passkey_borrar", "acceso.passkey_opciones_registro",
              "acceso.passkey_registrar", "acceso.cerrar_otras", "acceso.salir",
              "proponer_web.inicio", "proponer_web.que_hay", "proponer_web.nueva", "proponer_web.nueva_post", "proponer_web.retirar",
              # antes de entrar no hay papel que mirar; ya dentro, no hacen nada que no pueda cualquiera
              "acceso.entrar", "acceso.entrar_post", "acceso.enlace", "acceso.enlace_post", "acceso.passkey_opciones_entrada",
              "acceso.passkey_entrar"):
        t[v] = PROPONER
    for v in ("inicio", "actividad", "salud", "verificar", "regenerar_huellas_post", "simular_pendientes", "buscar_novedades", "comparar_una", "comparar_todas",
              "acceso.frase", "desbloquear", "desbloquear_post",
              "lista_secretos", "ver_secreto", "nuevo_secreto", "nuevo_secreto_post", "copias", "bd_marcar",
              "cambiar_valor", "cambiar_valor_ensayo", "cambiar_valor_aplicar", "revelar", "revelar_post",
              "rotar", "rotar_ensayo", "rotar_entregar", "rotar_aplicar", "rotar_cancelar", "retirar", "retirar_ensayo", "retirar_aplicar",
              "vault_sobrantes", "duplicados_ensayo", "duplicados_aplicar", "sobrante_ensayo", "sobrante_aplicar",
              "lista_programas", "ver_programa", "nuevo_programa", "nuevo_programa_post", "asignar", "variable", "variable_nueva", "programa_editar", "programa_mover",
              "programa_datos_ensayo", "programa_datos_aplicar", "programa_destino_nuevo", "programa_destino_editar",
              "programa_destino_ensayo", "programa_destino_aplicar", "programa_mover_ensayo", "programa_mover_aplicar",
              "programa_retirar_ensayo", "programa_retirar_aplicar", "programa_valor_ensayo", "programa_valores_aplicar",
              "infraestructura", "maquina", "maquina_buscar", "cambiados", "cambiados_post", "ajuste_de_la_maquina", "importar_env", "importar_env_post",
              "adoptar_lista", "adoptar", "adoptar_post", "entornos", "revelar_entorno", "revelar_entorno_post",
              "entregar_ensayo", "entregar_aplicar", "poner_al_dia", "poner_al_dia_post", "reanudar", "cerrar_operacion",
              "guardar", "guardar_commit", "guardar_subir", "guardar_publicar",
              "agentes_web.propuestas_lista", "agentes_web.propuesta_ver", "agentes_web.propuesta_aprobar",
              "agentes_web.propuesta_rechazar", "agentes_web.propuesta_ensayo", "agentes_web.propuesta_aplicar",
              "agentes_web.propuesta_cerrar_rotacion", "agentes_web.propuesta_valor", "agentes_web.propuesta_valor_post",
              "vistas_web.buscar", "vistas_web.claves_ssh", "vistas_web.claves_ssh_mirar", "vistas_web.clave_conocida", "vistas_web.configuracion",
              "proveedores_web.pagina", "proveedores_web.poner", "proveedores_web.editar",
              "vistas_web.dependencias", "vistas_web.miembros", "vistas_web.operaciones", "nodos_web.nodo"):
        t[v] = APROBAR
    for v in ("aceptar", "aceptar_motor", "arranque", "arranque_post", "conectar",
              "miembros_web.invitar", "miembros_web.enlace", "miembros_web.papel", "miembros_web.quitar", "miembros_web.quitar_post",
              "agentes_web.agentes_lista", "agentes_web.testigo_crear", "agentes_web.testigo_revocar", "agentes_web.conectar",
              "agentes_web.codigo_crear", "agentes_web.codigo_anular", "agentes_web.canal_abrir", "agentes_web.canal_cerrar",
              "agentes_web.cliente",
              "avisos_web.pagina", "avisos_web.alta", "avisos_web.codigo", "avisos_web.comprobar", "avisos_web.hora",
              "avisos_web.nocturna_ahora", "avisos_web.probar", "avisos_web.quitar",
              "firma_web.pagina", "firma_web.opciones_registro", "firma_web.quitar", "firma_web.registrar", "firma_web.firmar",
              "firma_web.firmar_enviar", "firma_web.firmar_opciones",
              "destinos_web.pagina", "destinos_web.comprobar", "destinos_web.configurar", "destinos_web.quitar",
              "destinos_web.acceso_directo", "destinos_web.acceso_resultado", "destinos_web.clave_entrada",
              "destinos_web.clave_entrada_pagina", "destinos_web.clave_entrada_firmar", "destinos_web.crear_firma",
              "destinos_web.confirmar", "destinos_web.descargar", "destinos_web.escanear", "destinos_web.preparar",
              "nodos_web.pagina", "nodos_web.configurar_todos", "nodos_web.comprobar", "nodos_web.configurar", "nodos_web.inventario",
              "nodos_web.quitar", "nodos_web.confirmar", "nodos_web.escanear", "nodos_web.conectar_ofrecido",
              "nodos_web.descartar_ofrecido",
              "repositorio_web.pagina", "repositorio_web.clave", "repositorio_web.conectar", "repositorio_web.escanear",
              "repositorio_web.probar", "repositorio_web.quitar", "repositorio_web.traer",
              "root_web.preparar", "root_web.resultado", "root_web.renunciar",
              "versiones_web.pagina", "versiones_web.actualizar", "versiones_web.instalar", "versiones_web.volver"):
        t[v] = ADMINISTRAR
    return t


TABLA = _tabla()
# Las que no son de una persona: el testigo del agente o el código de un solo uso hacen de puerta (antes() no llega a mirarlas).
SIN_PAPEL = ("api_agentes.", "destinos_web.alta_programa")


def de_la_vista(vista: str) -> str:
    return TABLA.get(vista, ADMINISTRAR)
