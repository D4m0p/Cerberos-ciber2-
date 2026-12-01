from flask import Blueprint, request, jsonify, g

from database import get_db
import keycloak_admin as kca
from authorization import require_token, GROUP_ROLE_MAP
from config import (
    KEYCLOAK_ISSUER,
    KEYCLOAK_CLIENT_ID,
    CERBEROS_API_AUDIENCE,
    JWT_ALGORITHMS,
)

api = Blueprint("api", __name__, url_prefix="/api")

ESTADOS_TICKET = {"ABIERTO", "EN_PROCESO", "RESUELTO", "CERRADO"}
PRIORIDADES = {"BAJA", "MEDIA", "ALTA", "CRITICA"}

# Tipo de falla que elige quien reporta (el texto visible está en la interfaz)
TIPOS_TICKET = {"FALLA_SISTEMA", "SOLICITUD_NUEVA", "HARDWARE", "RED", "CUENTA", "OTRO"}

# Gestionan la mesa de ayuda: asignan técnico, priorizan y cambian el estado
ROLES_GESTORES = ("ROL_SUPERVISOR", "ROL_ADMIN")

# Todos los roles de Cerberos. Cualquier persona del dominio puede reportar
# una falla, sea cual sea su cargo; lo que cambia por rol es qué más puede
# hacer con los tickets de otros.
ROLES_CERBEROS = (
    "ROL_ADMIN", "ROL_TECNICO", "ROL_SUPERVISOR", "ROL_JEFE_AREA",
    "ROL_AUDITOR", "ROL_EMPLEADO", "ROL_INVITADO",
)

# SF-03: el auditor solo lee. Puede ver todos los tickets, pero no abre,
# no modifica ni comenta ninguno, ni siquiera propios.
ROLES_QUE_ESCRIBEN_TICKETS = tuple(
    r for r in ROLES_CERBEROS if r != "ROL_AUDITOR"
)

# Consultas base: agregan el nombre de usuario junto a cada sub.
# Son texto fijo; los valores siempre van como parámetros.
SQL_TICKETS = """
    SELECT t.*, u.usuario AS tecnico_usuario
    FROM tickets t
    LEFT JOIN usuarios u ON u.sub = t.tecnico_sub
"""

SQL_SOLICITUDES = """
    SELECT s.*, ua.usuario AS aprobador_usuario, ue.usuario AS ejecutor_usuario
    FROM solicitudes_acceso s
    LEFT JOIN usuarios ua ON ua.sub = s.aprobador_sub
    LEFT JOIN usuarios ue ON ue.sub = s.ejecutor_sub
"""


def tiene_rol(*roles):
    return bool(g.roles.intersection(roles))


def tiene_scope(scope):
    return scope in g.scopes


def respuesta_prohibida():
    return jsonify({
        "error": "forbidden",
        "message": "Su rol no permite esta operación."
    }), 403


def registrar_auditoria(accion, recurso, recurso_id=None,
                        resultado="EXITOSO", detalle=None):
    db = get_db()
    try:
        db.execute("""
            INSERT INTO auditoria
            (usuario_sub, accion, recurso, recurso_id, resultado, detalle)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            g.principal.get("sub"),
            accion,
            recurso,
            recurso_id,
            resultado,
            detalle
        ))
        db.commit()
    finally:
        db.close()


@api.after_request
def registrar_usuario(response):
    """Actualiza el registro del usuario cuyo token fue validado."""
    principal = getattr(g, "principal", None)
    if principal and response.status_code < 500:
        db = get_db()
        try:
            db.execute("""
                INSERT INTO usuarios (sub, usuario, roles, area, ultimo_acceso)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(sub) DO UPDATE SET
                    usuario = excluded.usuario,
                    roles = excluded.roles,
                    area = excluded.area,
                    ultimo_acceso = CURRENT_TIMESTAMP
            """, (
                principal["sub"],
                principal.get("preferred_username", "desconocido"),
                " ".join(sorted(r for r in g.roles if r.startswith("ROL_"))),
                g.area,
            ))
            db.commit()
        finally:
            db.close()
    return response


def es_tecnico(sub):
    """Comprueba que el sub pertenezca a un usuario con ROL_TECNICO."""
    db = get_db()
    try:
        fila = db.execute(
            "SELECT roles FROM usuarios WHERE sub = ?", (sub,)
        ).fetchone()
    finally:
        db.close()
    return bool(fila) and "ROL_TECNICO" in fila["roles"].split()


@api.after_request
def auditar_denegaciones(response):
    """Registra en la auditoría todo intento rechazado (401 o 403).

    Se hace en un solo lugar para que ningún endpoint quede sin registrar
    sus denegaciones. El token nunca se guarda: solo el sub del usuario.
    """
    if response.status_code in (401, 403):
        principal = getattr(g, "principal", None) or {}
        try:
            motivo = (response.get_json(silent=True) or {}).get("error")
        except Exception:
            motivo = None
        db = get_db()
        try:
            db.execute("""
                INSERT INTO auditoria
                (usuario_sub, accion, recurso, recurso_id, resultado, detalle)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                principal.get("sub", "anonimo"),
                request.method,
                request.path[:200],
                None,
                "DENEGADO",
                f"HTTP {response.status_code} {motivo or ''} "
                f"usuario={principal.get('preferred_username', '-')}".strip()
            ))
            db.commit()
        finally:
            db.close()
    return response


def ticket_visible(ticket):
    roles = g.roles
    sub = g.principal.get("sub")

    if tiene_rol("ROL_ADMIN", "ROL_AUDITOR"):
        return True

    # El supervisor de TI reparte todos los tickets de la mesa de ayuda
    # (el área de un ticket es la de quien lo abre, no la de TI).
    if tiene_rol("ROL_SUPERVISOR"):
        return True

    # El jefe de área ve los tickets de su propia área
    if tiene_rol("ROL_JEFE_AREA"):
        if ticket["area"] == g.area:
            return True

    if ticket["creador_sub"] == sub:
        return True

    if tiene_rol("ROL_TECNICO") and ticket["tecnico_sub"] == sub:
        return True

    return False


def solicitud_visible(solicitud):
    roles = g.roles
    propia = solicitud["creador_sub"] == g.principal.get("sub")

    if tiene_rol("ROL_ADMIN", "ROL_AUDITOR",
                 "ROL_TECNICO", "ROL_SUPERVISOR"):
        return True

    if tiene_rol("ROL_JEFE_AREA"):
        return solicitud["area"] == g.area

    if tiene_rol("ROL_EMPLEADO"):
        return propia

    return False


@api.route("/salud", methods=["GET"])
def salud():
    return jsonify({
        "aplicacion": "Cerberos API",
        "estado": "activa"
    }), 200


# --------------------------------------------------
# TICKETS
# --------------------------------------------------

@api.route("/tickets", methods=["POST"])
@require_token
def crear_ticket():
    if tiene_rol("ROL_AUDITOR") or not tiene_rol(*ROLES_QUE_ESCRIBEN_TICKETS):
        return respuesta_prohibida()

    if not tiene_scope("tickets:crear"):
        return jsonify({"error": "insufficient_scope"}), 403

    data = request.get_json(silent=True) or {}
    titulo = data.get("titulo")
    descripcion = data.get("descripcion")
    tipo = data.get("tipo", "OTRO")

    if tipo not in TIPOS_TICKET:
        return jsonify({"error": "tipo_invalido"}), 400

    if not isinstance(titulo, str) or not titulo.strip():
        return jsonify({"error": "titulo_obligatorio"}), 400

    if not isinstance(descripcion, str) or not descripcion.strip():
        return jsonify({"error": "descripcion_obligatoria"}), 400

    if not g.area:
        return jsonify({"error": "missing_area"}), 400

    db = get_db()
    try:
        cursor = db.execute("""
            INSERT INTO tickets
            (titulo, descripcion, tipo, creador_sub, creador_usuario, area)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            titulo.strip(),
            descripcion.strip(),
            tipo,
            g.principal["sub"],
            g.principal.get("preferred_username", "desconocido"),
            g.area
        ))
        ticket_id = cursor.lastrowid
        db.commit()
    finally:
        db.close()

    registrar_auditoria("CREAR", "TICKET", ticket_id)

    return jsonify({
        "mensaje": "Ticket creado correctamente.",
        "ticket_id": ticket_id
    }), 201


@api.route("/tickets", methods=["GET"])
@require_token
def listar_tickets():
    if not tiene_scope("tickets:leer"):
        return jsonify({"error": "insufficient_scope"}), 403

    if not tiene_rol(*ROLES_CERBEROS):
        return respuesta_prohibida()

    db = get_db()
    try:
        tickets = db.execute(f"""
            {SQL_TICKETS}
            ORDER BY t.fecha_creacion DESC
        """).fetchall()
    finally:
        db.close()

    visibles = [
        dict(t) for t in tickets if ticket_visible(t)
    ]

    return jsonify(visibles), 200


@api.route("/tickets/<int:ticket_id>", methods=["GET"])
@require_token
def consultar_ticket(ticket_id):
    if not tiene_scope("tickets:leer"):
        return jsonify({"error": "insufficient_scope"}), 403

    if not tiene_rol(*ROLES_CERBEROS):
        return respuesta_prohibida()

    db = get_db()
    try:
        ticket = db.execute(
            f"{SQL_TICKETS} WHERE t.id = ?",
            (ticket_id,)
        ).fetchone()
    finally:
        db.close()

    if not ticket:
        return jsonify({"error": "not_found"}), 404

    if not ticket_visible(ticket):
        return respuesta_prohibida()

    return jsonify(dict(ticket)), 200


@api.route("/tickets/<int:ticket_id>", methods=["PATCH"])
@require_token
def actualizar_ticket(ticket_id):
    if not tiene_scope("tickets:escribir"):
        return jsonify({"error": "insufficient_scope"}), 403

    if tiene_rol("ROL_AUDITOR") or not tiene_rol(*ROLES_QUE_ESCRIBEN_TICKETS):
        return respuesta_prohibida()

    data = request.get_json(silent=True) or {}

    db = get_db()
    try:
        ticket = db.execute(
            "SELECT * FROM tickets WHERE id = ?",
            (ticket_id,)
        ).fetchone()

        if not ticket:
            return jsonify({"error": "not_found"}), 404

        roles = g.roles
        sub = g.principal.get("sub")

        # Cualquier rol que escribe tickets edita el texto de los que abrió.
        # Admin, jefe de área e invitado solo llegan por aquí.
        creador = ticket["creador_sub"] == sub
        # SF-05: nadie atiende su propio ticket. El técnico no cambia el
        # estado de un ticket que abrió él, y el supervisor, en los suyos,
        # solo puede asignarlos a un técnico (no repriorizar ni cerrar).
        tecnico = (
            tiene_rol("ROL_TECNICO")
            and ticket["tecnico_sub"] == sub
            and not creador
        )
        # Supervisor y admin gestionan la mesa de ayuda
        supervisor = tiene_rol(*ROLES_GESTORES)
        supervisor_ajeno = supervisor and not creador

        if not (creador or tecnico or supervisor):
            return respuesta_prohibida()

        # Un ticket cerrado es definitivo: nadie lo reabre ni lo modifica
        if ticket["estado"] == "CERRADO":
            return jsonify({
                "error": "ticket_cerrado",
                "message": "El ticket está cerrado y ya no se puede modificar."
            }), 409

        permitidos = {}

        if creador:
            if "titulo" in data:
                if not isinstance(data["titulo"], str) or not data["titulo"].strip():
                    return jsonify({"error": "titulo_invalido"}), 400
                permitidos["titulo"] = data["titulo"].strip()

            if "descripcion" in data:
                if not isinstance(data["descripcion"], str) or not data["descripcion"].strip():
                    return jsonify({"error": "descripcion_invalida"}), 400
                permitidos["descripcion"] = data["descripcion"].strip()

            if "tipo" in data:
                if data["tipo"] not in TIPOS_TICKET:
                    return jsonify({"error": "tipo_invalido"}), 400
                permitidos["tipo"] = data["tipo"]

        if tecnico or supervisor_ajeno:
            if "estado" in data:
                if data["estado"] not in ESTADOS_TICKET:
                    return jsonify({"error": "estado_invalido"}), 400
                permitidos["estado"] = data["estado"]

        if supervisor_ajeno:
            if "prioridad" in data:
                if data["prioridad"] not in PRIORIDADES:
                    return jsonify({"error": "prioridad_invalida"}), 400
                permitidos["prioridad"] = data["prioridad"]

        if supervisor:
            if "tecnico_sub" in data:
                valor = data["tecnico_sub"]
                if valor is not None and not isinstance(valor, str):
                    return jsonify({"error": "tecnico_invalido"}), 400
                # Solo se puede asignar a alguien que sea ROL_TECNICO
                if valor is not None and not es_tecnico(valor):
                    return jsonify({
                        "error": "tecnico_invalido",
                        "message": "La persona asignada no es un técnico registrado."
                    }), 400
                # SF-05: un ticket no se asigna a quien lo abrió
                if valor is not None and valor == ticket["creador_sub"]:
                    return jsonify({
                        "error": "tecnico_invalido",
                        "message": "No se puede asignar un ticket a quien lo abrió."
                    }), 400
                permitidos["tecnico_sub"] = valor

        if not permitidos:
            return jsonify({
                "error": "no_permitted_changes",
                "message": "Su rol no puede cambiar esos datos del ticket."
            }), 403

        asignaciones = ", ".join(
            f"{campo} = ?" for campo in permitidos
        )
        valores = list(permitidos.values()) + [ticket_id]

        cursor = db.execute(
            f"UPDATE tickets SET {asignaciones} WHERE id = ? AND estado != 'CERRADO'",
            valores
        )
        if cursor.rowcount != 1:
            return jsonify({
                "error": "ticket_cerrado",
                "message": "El ticket está cerrado y ya no se puede modificar."
            }), 409
        db.commit()
    finally:
        db.close()

    registrar_auditoria("ACTUALIZAR", "TICKET", ticket_id)

    return jsonify({
        "mensaje": "Ticket actualizado correctamente."
    }), 200


# --------------------------------------------------
# SOLICITUDES DE ACCESO
# --------------------------------------------------

@api.route("/accesos", methods=["POST"])
@require_token
def crear_solicitud_acceso():
    if not tiene_rol("ROL_EMPLEADO"):
        return respuesta_prohibida()

    if not tiene_scope("accesos:crear"):
        return jsonify({"error": "insufficient_scope"}), 403

    data = request.get_json(silent=True) or {}
    sistema = data.get("sistema")
    motivo = data.get("motivo")

    if not isinstance(sistema, str) or not sistema.strip():
        return jsonify({"error": "sistema_obligatorio"}), 400

    if not isinstance(motivo, str) or not motivo.strip():
        return jsonify({"error": "motivo_obligatorio"}), 400

    if not g.area:
        return jsonify({"error": "missing_area"}), 400

    db = get_db()
    try:
        cursor = db.execute("""
            INSERT INTO solicitudes_acceso
            (sistema, motivo, creador_sub, creador_usuario, area)
            VALUES (?, ?, ?, ?, ?)
        """, (
            sistema.strip(),
            motivo.strip(),
            g.principal["sub"],
            g.principal.get("preferred_username", "desconocido"),
            g.area
        ))
        solicitud_id = cursor.lastrowid
        db.commit()
    finally:
        db.close()

    registrar_auditoria(
        "CREAR", "SOLICITUD_ACCESO", solicitud_id
    )

    return jsonify({
        "mensaje": "Solicitud creada correctamente.",
        "solicitud_id": solicitud_id
    }), 201


@api.route("/accesos", methods=["GET"])
@require_token
def listar_solicitudes_acceso():
    if tiene_rol("ROL_EMPLEADO"):
        if not tiene_scope("accesos:leer_propios"):
            return jsonify({"error": "insufficient_scope"}), 403

    elif tiene_rol(
        "ROL_ADMIN", "ROL_AUDITOR", "ROL_TECNICO",
        "ROL_SUPERVISOR", "ROL_JEFE_AREA"
    ):
        if not tiene_scope("accesos:leer"):
            return jsonify({"error": "insufficient_scope"}), 403

    else:
        return respuesta_prohibida()

    db = get_db()
    try:
        solicitudes = db.execute(f"""
            {SQL_SOLICITUDES}
            ORDER BY s.fecha_creacion DESC
        """).fetchall()
    finally:
        db.close()

    visibles = [
        dict(s) for s in solicitudes if solicitud_visible(s)
    ]

    return jsonify(visibles), 200


def procesar_decision(solicitud_id, nuevo_estado):
    if not tiene_rol("ROL_JEFE_AREA"):
        return respuesta_prohibida()

    if not tiene_scope("accesos:aprobar"):
        return jsonify({"error": "insufficient_scope"}), 403

    db = get_db()
    try:
        solicitud = db.execute(
            "SELECT * FROM solicitudes_acceso WHERE id = ?",
            (solicitud_id,)
        ).fetchone()

        if not solicitud:
            return jsonify({"error": "not_found"}), 404

        if solicitud["creador_sub"] == g.principal.get("sub"):
            return jsonify({
                "error": "self_approval_forbidden",
                "message": "No puedes aprobar ni rechazar tu propia solicitud."
            }), 403

        if not g.area:
            return jsonify({"error": "missing_area"}), 400

        if solicitud["area"] != g.area:
            return respuesta_prohibida()

        if solicitud["estado"] != "PENDIENTE":
            return jsonify({"error": "invalid_status"}), 409

        cursor = db.execute("""
            UPDATE solicitudes_acceso
            SET estado = ?,
                aprobador_sub = ?,
                fecha_aprobacion = CURRENT_TIMESTAMP
            WHERE id = ? AND estado = 'PENDIENTE'
        """, (
            nuevo_estado,
            g.principal["sub"],
            solicitud_id
        ))

        if cursor.rowcount != 1:
            return jsonify({"error": "decision_conflict"}), 409

        db.commit()
    finally:
        db.close()

    accion = "APROBAR" if nuevo_estado == "APROBADA" else "RECHAZAR"
    registrar_auditoria(accion, "SOLICITUD_ACCESO", solicitud_id)

    return jsonify({
        "mensaje": f"Solicitud {nuevo_estado.lower()} correctamente."
    }), 200


@api.route("/accesos/<int:solicitud_id>/aprobar", methods=["POST"])
@require_token
def aprobar_solicitud_acceso(solicitud_id):
    return procesar_decision(solicitud_id, "APROBADA")


@api.route("/accesos/<int:solicitud_id>/rechazar", methods=["POST"])
@require_token
def rechazar_solicitud_acceso(solicitud_id):
    return procesar_decision(solicitud_id, "RECHAZADA")


@api.route("/accesos/<int:solicitud_id>/ejecutar", methods=["POST"])
@require_token
def ejecutar_solicitud_acceso(solicitud_id):
    if not tiene_rol("ROL_TECNICO"):
        return respuesta_prohibida()

    if not tiene_scope("accesos:escribir"):
        return jsonify({"error": "insufficient_scope"}), 403

    db = get_db()
    try:
        solicitud = db.execute(
            "SELECT * FROM solicitudes_acceso WHERE id = ?",
            (solicitud_id,)
        ).fetchone()

        if not solicitud:
            return jsonify({"error": "not_found"}), 404

        if solicitud["estado"] != "APROBADA":
            return jsonify({
                "error": "not_approved",
                "message": "Solo se pueden ejecutar solicitudes aprobadas."
            }), 409

        # SF-06: nadie se otorga a sí mismo un acceso. Hoy un técnico no
        # puede crear solicitudes, pero se comprueba igual por si cambia.
        if solicitud["creador_sub"] == g.principal.get("sub"):
            return jsonify({
                "error": "self_execution_forbidden",
                "message": "No puede ejecutar una solicitud que usted pidió."
            }), 403

        # Separación de funciones: quien aprueba no puede ejecutar.
        if solicitud["aprobador_sub"] == g.principal.get("sub"):
            return jsonify({
                "error": "approver_cannot_execute",
                "message": "Quien aprueba una solicitud no puede ejecutarla."
            }), 403

        cursor = db.execute("""
            UPDATE solicitudes_acceso
            SET estado = 'EJECUTADA',
                ejecutor_sub = ?,
                fecha_ejecucion = CURRENT_TIMESTAMP
            WHERE id = ? AND estado = 'APROBADA'
        """, (g.principal["sub"], solicitud_id))

        if cursor.rowcount != 1:
            return jsonify({"error": "execution_conflict"}), 409

        db.commit()
    finally:
        db.close()

    registrar_auditoria(
        "EJECUTAR", "SOLICITUD_ACCESO", solicitud_id
    )

    return jsonify({
        "mensaje": "Solicitud ejecutada correctamente."
    }), 200


# --------------------------------------------------
# COMENTARIOS
# --------------------------------------------------

@api.route("/tickets/<int:ticket_id>/comentarios", methods=["GET"])
@require_token
def listar_comentarios(ticket_id):
    if not tiene_scope("tickets:leer"):
        return jsonify({"error": "insufficient_scope"}), 403

    if not tiene_rol(*ROLES_CERBEROS):
        return respuesta_prohibida()

    db = get_db()
    try:
        ticket = db.execute(
            "SELECT * FROM tickets WHERE id = ?",
            (ticket_id,)
        ).fetchone()

        if not ticket:
            return jsonify({"error": "not_found"}), 404

        if not ticket_visible(ticket):
            return respuesta_prohibida()

        comentarios = db.execute("""
            SELECT c.*, u.usuario AS autor_usuario
            FROM comentarios c
            LEFT JOIN usuarios u ON u.sub = c.autor_sub
            WHERE c.ticket_id = ?
            ORDER BY c.fecha_creacion ASC
        """, (ticket_id,)).fetchall()
    finally:
        db.close()

    return jsonify([dict(c) for c in comentarios]), 200


@api.route("/tickets/<int:ticket_id>/comentarios", methods=["POST"])
@require_token
def crear_comentario(ticket_id):
    if not tiene_scope("comentarios:escribir"):
        return jsonify({"error": "insufficient_scope"}), 403

    if tiene_rol("ROL_AUDITOR") or not tiene_rol(*ROLES_QUE_ESCRIBEN_TICKETS):
        return respuesta_prohibida()

    db = get_db()
    try:
        ticket = db.execute(
            "SELECT * FROM tickets WHERE id = ?",
            (ticket_id,)
        ).fetchone()

        if not ticket:
            return jsonify({"error": "not_found"}), 404

        roles = g.roles
        sub = g.principal.get("sub")

        permitido = (
            ticket["creador_sub"] == sub
            or (
                "ROL_TECNICO" in roles
                and ticket["tecnico_sub"] == sub
            )
            or bool(roles.intersection(ROLES_GESTORES))
        )

        if not permitido:
            return respuesta_prohibida()

        if ticket["estado"] == "CERRADO":
            return jsonify({
                "error": "ticket_cerrado",
                "message": "El ticket está cerrado y ya no admite comentarios."
            }), 409

        data = request.get_json(silent=True) or {}
        contenido = data.get("contenido")

        if not isinstance(contenido, str) or not contenido.strip():
            return jsonify({"error": "missing_content"}), 400

        cursor = db.execute("""
            INSERT INTO comentarios (ticket_id, autor_sub, contenido)
            VALUES (?, ?, ?)
        """, (ticket_id, sub, contenido.strip()))

        comentario_id = cursor.lastrowid
        db.commit()
    finally:
        db.close()

    registrar_auditoria("CREAR", "COMENTARIO", comentario_id)

    return jsonify({
        "mensaje": "Comentario creado correctamente.",
        "comentario_id": comentario_id
    }), 201


# --------------------------------------------------
# AUDITORÍA
# --------------------------------------------------

@api.route("/auditoria", methods=["GET"])
@require_token
def consultar_auditoria():
    if not tiene_rol("ROL_ADMIN", "ROL_AUDITOR"):
        return respuesta_prohibida()

    if not tiene_scope("auditoria:leer"):
        return jsonify({"error": "insufficient_scope"}), 403

    db = get_db()
    try:
        resultado = request.args.get("resultado", "").upper()
        filtro = "WHERE a.resultado = ?" if resultado in ("EXITOSO", "DENEGADO") else ""
        parametros = (resultado,) if filtro else ()
        registros = db.execute(f"""
            SELECT a.*, u.usuario AS usuario
            FROM auditoria a
            LEFT JOIN usuarios u ON u.sub = a.usuario_sub
            {filtro}
            ORDER BY a.id DESC
            LIMIT 200
        """, parametros).fetchall()
    finally:
        db.close()

    return jsonify([dict(r) for r in registros]), 200


# --------------------------------------------------
# ESTADÍSTICAS
# --------------------------------------------------

@api.route("/estadisticas", methods=["GET"])
@require_token
def consultar_estadisticas():
    # El invitado usa su propio scope (estadisticas:publicas) y solo recibe
    # cifras agregadas; el resto de los roles necesita estadisticas:leer.
    scope_necesario = (
        "estadisticas:publicas" if tiene_rol("ROL_INVITADO")
        else "estadisticas:leer"
    )
    if not tiene_scope(scope_necesario):
        return jsonify({"error": "insufficient_scope"}), 403

    roles = g.roles
    sub = g.principal.get("sub")

    # Invitados: únicamente estadísticas agregadas públicas.
    if tiene_rol("ROL_INVITADO"):
        filtro_tickets = ""
        filtro_accesos = ""
        parametros_tickets = ()
        parametros_accesos = ()

    elif tiene_rol(
        "ROL_ADMIN", "ROL_AUDITOR", "ROL_TECNICO", "ROL_SUPERVISOR"
    ):
        filtro_tickets = ""
        filtro_accesos = ""
        parametros_tickets = ()
        parametros_accesos = ()

    elif tiene_rol("ROL_JEFE_AREA"):
        if not g.area:
            return jsonify({"error": "missing_area"}), 400

        filtro_tickets = "WHERE area = ?"
        filtro_accesos = "WHERE area = ?"
        parametros_tickets = (g.area,)
        parametros_accesos = (g.area,)

    elif tiene_rol("ROL_EMPLEADO"):
        filtro_tickets = "WHERE creador_sub = ?"
        filtro_accesos = "WHERE creador_sub = ?"
        parametros_tickets = (sub,)
        parametros_accesos = (sub,)

    else:
        return respuesta_prohibida()

    db = get_db()
    try:
        total_tickets = db.execute(
            f"SELECT COUNT(*) FROM tickets {filtro_tickets}",
            parametros_tickets
        ).fetchone()[0]

        total_accesos = db.execute(
            f"SELECT COUNT(*) FROM solicitudes_acceso {filtro_accesos}",
            parametros_accesos
        ).fetchone()[0]

        filtro_abiertos = (
            f"{filtro_tickets} "
            f"{'AND' if filtro_tickets else 'WHERE'} estado = 'ABIERTO'"
        )

        tickets_abiertos = db.execute(
            f"SELECT COUNT(*) FROM tickets {filtro_abiertos}",
            parametros_tickets
        ).fetchone()[0]
    finally:
        db.close()

    return jsonify({
        "total_tickets": total_tickets,
        "total_solicitudes_acceso": total_accesos,
        "tickets_abiertos": tickets_abiertos
    }), 200


# --------------------------------------------------
# DETALLE DE UNA SOLICITUD DE ACCESO
# --------------------------------------------------

@api.route("/accesos/<int:solicitud_id>", methods=["GET"])
@require_token
def consultar_solicitud_acceso(solicitud_id):
    if tiene_rol("ROL_EMPLEADO"):
        if not tiene_scope("accesos:leer_propios"):
            return jsonify({"error": "insufficient_scope"}), 403
    elif tiene_rol(
        "ROL_ADMIN", "ROL_AUDITOR", "ROL_TECNICO",
        "ROL_SUPERVISOR", "ROL_JEFE_AREA"
    ):
        if not tiene_scope("accesos:leer"):
            return jsonify({"error": "insufficient_scope"}), 403
    else:
        return respuesta_prohibida()

    db = get_db()
    try:
        solicitud = db.execute(
            f"{SQL_SOLICITUDES} WHERE s.id = ?",
            (solicitud_id,)
        ).fetchone()
    finally:
        db.close()

    if not solicitud:
        return jsonify({"error": "not_found"}), 404

    # Ajena: 403 sin revelar el contenido (CP-06)
    if not solicitud_visible(solicitud):
        return respuesta_prohibida()

    return jsonify(dict(solicitud)), 200


# --------------------------------------------------
# TÉCNICOS DISPONIBLES PARA ASIGNAR
# --------------------------------------------------

@api.route("/tecnicos", methods=["GET"])
@require_token
def listar_tecnicos():
    # Solo quien asigna tickets necesita la lista
    if not tiene_rol(*ROLES_GESTORES):
        return respuesta_prohibida()

    if not tiene_scope("tickets:escribir"):
        return jsonify({"error": "insufficient_scope"}), 403

    db = get_db()
    try:
        filas = db.execute("""
            SELECT sub, usuario, area FROM usuarios
            ORDER BY usuario
        """).fetchall()
    finally:
        db.close()

    tecnicos = [
        {"sub": f["sub"], "usuario": f["usuario"], "area": f["area"]}
        for f in filas if es_tecnico(f["sub"])
    ]

    return jsonify(tecnicos), 200


# --------------------------------------------------
# CONFIGURACIÓN DEL SISTEMA (solo ROL_ADMIN) – CP-08
# --------------------------------------------------

@api.route("/config", methods=["GET"])
@require_token
def consultar_config():
    if not tiene_rol("ROL_ADMIN"):
        return respuesta_prohibida()

    if not tiene_scope("config:admin"):
        return jsonify({"error": "insufficient_scope"}), 403

    registrar_auditoria("CONSULTAR", "CONFIGURACION")

    # Parámetros de seguridad vigentes. Ningún secreto sale de aquí.
    return jsonify({
        "emisor": KEYCLOAK_ISSUER,
        "cliente": KEYCLOAK_CLIENT_ID,
        "audiencia_api": CERBEROS_API_AUDIENCE,
        "algoritmos_jwt": JWT_ALGORITHMS,
        "estados_ticket": sorted(ESTADOS_TICKET),
        "prioridades": sorted(PRIORIDADES),
        "roles_con_totp_obligatorio": [
            "ROL_ADMIN", "ROL_AUDITOR", "ROL_JEFE_AREA"
        ],
        "separacion_de_funciones": [
            "Quien pide un acceso no lo aprueba",
            "El jefe de área solo aprueba solicitudes de su área",
            "Quien aprueba no ejecuta",
            "Nadie ejecuta un acceso que pidió",
            "El auditor solo lee",
            "Nadie atiende su propio ticket",
            "El administrador no se desbloquea ni reinicia su propio TOTP"
        ]
    }), 200


# --------------------------------------------------
# MI CUENTA (todos los roles, solo lo propio)
# --------------------------------------------------

def _keycloak_caido():
    return jsonify({
        "error": "keycloak_unavailable",
        "message": "No se pudo consultar Keycloak. Intente más tarde."
    }), 503


@api.route("/cuenta", methods=["GET"])
@require_token
def mi_cuenta():
    if not tiene_scope("cuenta:leer_propios"):
        return jsonify({"error": "insufficient_scope"}), 403
    if not tiene_rol(*ROLES_CERBEROS):
        return respuesta_prohibida()

    # El id de Keycloak es el sub del token: nadie puede pedir otra cuenta
    sub = g.principal["sub"]
    if not kca.id_valido(sub):
        return respuesta_prohibida()
    try:
        actual = g.principal.get("sid")
        sesiones = kca.sesiones(sub)
        for s in sesiones:
            s["actual"] = s["id"] == actual
        return jsonify({
            "usuario": g.principal.get("preferred_username"),
            "nombre": g.principal.get("name"),
            "area": g.area,
            "roles": sorted(r for r in g.roles if r.startswith("ROL_")),
            "totp_activo": kca.tiene_totp(sub),
            "acciones_pendientes": (kca.usuario(sub) or {}).get("requiredActions", []),
            "sesiones": sesiones,
            "eventos": kca.eventos(sub, maximo=10),
        }), 200
    except kca.KeycloakNoDisponible:
        return _keycloak_caido()


@api.route("/cuenta/cerrar-otras-sesiones", methods=["POST"])
@require_token
def cerrar_otras_sesiones():
    if not tiene_scope("cuenta:escribir_propios"):
        return jsonify({"error": "insufficient_scope"}), 403
    if not tiene_rol(*ROLES_CERBEROS):
        return respuesta_prohibida()

    sub = g.principal["sub"]
    actual = g.principal.get("sid")
    if not kca.id_valido(sub):
        return respuesta_prohibida()
    try:
        # Solo sesiones del propio usuario; la actual se conserva
        otras = [s["id"] for s in kca.sesiones(sub) if s["id"] != actual]
        for sid in otras:
            kca.cerrar_sesion(sid)
    except kca.KeycloakNoDisponible:
        return _keycloak_caido()

    registrar_auditoria("CERRAR_SESIONES", "CUENTA", None,
                        detalle=f"{len(otras)} sesiones cerradas")
    return jsonify({"mensaje": f"Se cerraron {len(otras)} sesiones.",
                    "cerradas": len(otras)}), 200


# --------------------------------------------------
# PANEL DE IDENTIDADES (admin y auditor leen; solo el admin actúa)
# --------------------------------------------------

ROLES_LEEN_IDENTIDADES = ("ROL_ADMIN", "ROL_AUDITOR")
# Roles que exigen TOTP (keycloak/configurar-realm.sh, ROLES_MFA)
ROLES_MFA = {"ROL_ADMIN", "ROL_AUDITOR", "ROL_JEFE_AREA"}


@api.route("/identidades", methods=["GET"])
@require_token
def listar_identidades():
    if not tiene_rol(*ROLES_LEEN_IDENTIDADES):
        return respuesta_prohibida()
    if not tiene_scope("identidades:leer"):
        return jsonify({"error": "insufficient_scope"}), 403
    try:
        filas = []
        for u in kca.personas():
            grupos = kca.grupos(u["id"])
            roles = sorted({GROUP_ROLE_MAP[gr] for gr in grupos if gr in GROUP_ROLE_MAP})
            totp = kca.tiene_totp(u["id"])
            filas.append({
                "id": u["id"],
                "usuario": u["username"],
                "nombre": " ".join(x for x in (u.get("firstName"), u.get("lastName")) if x),
                "area": ((u.get("attributes") or {}).get("area") or [None])[0],
                "grupos": grupos,
                "roles": roles,
                "habilitado": u.get("enabled", False),
                "totp_activo": totp,
                "totp_obligatorio": bool(ROLES_MFA.intersection(roles)),
                "acciones_pendientes": u.get("requiredActions") or [],
                **kca.bloqueo(u["id"]),
            })
        eventos = kca.eventos(maximo=30)
    except kca.KeycloakNoDisponible:
        return _keycloak_caido()

    registrar_auditoria("CONSULTAR", "IDENTIDADES")
    return jsonify({"usuarios": sorted(filas, key=lambda f: f["usuario"]),
                    "eventos": eventos}), 200


def _accion_identidad(user_id, accion, funcion, descripcion):
    if not tiene_rol("ROL_ADMIN"):
        return respuesta_prohibida()
    if not tiene_scope("identidades:admin"):
        return jsonify({"error": "insufficient_scope"}), 403
    if not kca.id_valido(user_id):
        return jsonify({"error": "not_found"}), 404
    # SF-07: el administrador no se aplica acciones a sí mismo
    if user_id == g.principal.get("sub"):
        return jsonify({
            "error": "self_action_forbidden",
            "message": "No puede aplicarse esta acción a su propia cuenta."
        }), 403
    try:
        objetivo = kca.usuario(user_id)
        # Solo personas del directorio: nunca cuentas de servicio
        if not objetivo or not objetivo.get("federationLink") \
                or objetivo.get("serviceAccountClientId"):
            return jsonify({"error": "not_found"}), 404
        funcion(user_id)
    except kca.KeycloakNoDisponible:
        return _keycloak_caido()

    registrar_auditoria(accion, "IDENTIDAD", None,
                        detalle=f"usuario={objetivo['username']}")
    return jsonify({"mensaje": f"{descripcion}: {objetivo['username']}."}), 200


@api.route("/identidades/<user_id>/desbloquear", methods=["POST"])
@require_token
def desbloquear_identidad(user_id):
    return _accion_identidad(user_id, "DESBLOQUEAR", kca.desbloquear,
                             "Cuenta desbloqueada")


@api.route("/identidades/<user_id>/reiniciar-totp", methods=["POST"])
@require_token
def reiniciar_totp_identidad(user_id):
    return _accion_identidad(user_id, "REINICIAR_TOTP", kca.reiniciar_totp,
                             "Deberá registrar un TOTP nuevo al entrar")


# --------------------------------------------------
# ALERTAS DEL AUDITOR
# --------------------------------------------------
# El auditor sigue sin tocar tickets ni solicitudes (SF-03): una alerta es un
# registro aparte que avisa a quien gestiona la mesa de ayuda. Solo el
# auditor las crea; solo el admin o el supervisor las revisan, y nunca una
# alerta sobre algo en lo que participaron (SF-09).

MOTIVOS_ALERTA = {
    "SIN_JUSTIFICACION", "FUERA_DE_HORARIO", "CONFLICTO_DE_INTERES",
    "DUPLICADO", "POSIBLE_FRAUDE", "ACCESO_EXCESIVO", "OTRO",
}
ROLES_VEN_ALERTAS = ("ROL_ADMIN", "ROL_SUPERVISOR", "ROL_AUDITOR")

SQL_ALERTAS = """
    SELECT a.*, ua.usuario AS autor_usuario, ur.usuario AS revisor_usuario
    FROM alertas a
    LEFT JOIN usuarios ua ON ua.sub = a.autor_sub
    LEFT JOIN usuarios ur ON ur.sub = a.revisor_sub
"""


def _recurso_alertado(db, recurso, recurso_id):
    """Devuelve el ticket o la solicitud a la que apunta una alerta."""
    if recurso == "TICKET":
        return db.execute("SELECT * FROM tickets WHERE id = ?",
                          (recurso_id,)).fetchone()
    return db.execute("SELECT * FROM solicitudes_acceso WHERE id = ?",
                      (recurso_id,)).fetchone()


def _participantes(recurso, fila):
    """Personas que intervinieron en el recurso alertado (SF-09)."""
    if recurso == "TICKET":
        campos = ("creador_sub", "tecnico_sub")
    else:
        campos = ("creador_sub", "aprobador_sub", "ejecutor_sub")
    return {fila[c] for c in campos if fila[c]}


@api.route("/alertas", methods=["POST"])
@require_token
def crear_alerta():
    # Solo el auditor levanta alertas: es su forma de actuar sin modificar
    if not tiene_rol("ROL_AUDITOR"):
        return respuesta_prohibida()

    if not tiene_scope("alertas:crear"):
        return jsonify({"error": "insufficient_scope"}), 403

    datos = request.get_json(silent=True) or {}
    recurso = str(datos.get("recurso", "")).upper()
    motivo = str(datos.get("motivo", "")).upper()
    detalle = str(datos.get("detalle", "")).strip()
    try:
        recurso_id = int(datos.get("recurso_id"))
    except (TypeError, ValueError):
        recurso_id = 0

    if recurso not in ("TICKET", "ACCESO") or recurso_id <= 0:
        return jsonify({"error": "invalid_request",
                        "message": "Indique un ticket o una solicitud válida."}), 400
    if motivo not in MOTIVOS_ALERTA:
        return jsonify({"error": "invalid_request",
                        "message": "Motivo de alerta no válido."}), 400
    if not 5 <= len(detalle) <= 1000:
        return jsonify({"error": "invalid_request",
                        "message": "Explique en 5 a 1000 caracteres qué es lo extraño."}), 400

    sub = g.principal.get("sub")
    db = get_db()
    try:
        if not _recurso_alertado(db, recurso, recurso_id):
            return jsonify({"error": "not_found",
                            "message": "No existe ese ticket o solicitud."}), 404

        repetida = db.execute("""
            SELECT 1 FROM alertas
            WHERE recurso = ? AND recurso_id = ? AND autor_sub = ? AND estado = 'ABIERTA'
        """, (recurso, recurso_id, sub)).fetchone()
        if repetida:
            return jsonify({"error": "conflict",
                            "message": "Ya tiene una alerta abierta sobre este registro."}), 409

        cursor = db.execute("""
            INSERT INTO alertas (recurso, recurso_id, motivo, detalle, autor_sub)
            VALUES (?, ?, ?, ?, ?)
        """, (recurso, recurso_id, motivo, detalle, sub))
        db.commit()
        alerta_id = cursor.lastrowid
    finally:
        db.close()

    registrar_auditoria("CREAR", "ALERTA", alerta_id,
                        detalle=f"{motivo} sobre {recurso} {recurso_id}")
    return jsonify({"mensaje": "Alerta enviada al administrador y al supervisor.",
                    "alerta_id": alerta_id}), 201


@api.route("/alertas", methods=["GET"])
@require_token
def listar_alertas():
    if not tiene_rol(*ROLES_VEN_ALERTAS):
        return respuesta_prohibida()

    if not tiene_scope("alertas:leer"):
        return jsonify({"error": "insufficient_scope"}), 403

    estado = request.args.get("estado", "").upper()
    filtro = "WHERE a.estado = ?" if estado in ("ABIERTA", "REVISADA", "DESCARTADA") else ""
    db = get_db()
    try:
        filas = db.execute(
            f"{SQL_ALERTAS} {filtro} ORDER BY a.estado = 'ABIERTA' DESC, a.id DESC LIMIT 200",
            (estado,) if filtro else ()
        ).fetchall()
    finally:
        db.close()

    return jsonify([dict(f) for f in filas]), 200


@api.route("/alertas/<int:alerta_id>/revisar", methods=["POST"])
@require_token
def revisar_alerta(alerta_id):
    if not tiene_rol(*ROLES_GESTORES):
        return respuesta_prohibida()

    if not tiene_scope("alertas:escribir"):
        return jsonify({"error": "insufficient_scope"}), 403

    datos = request.get_json(silent=True) or {}
    decision = str(datos.get("decision", "")).upper()
    respuesta = str(datos.get("respuesta", "")).strip()

    if decision not in ("REVISADA", "DESCARTADA"):
        return jsonify({"error": "invalid_request",
                        "message": "La decisión debe ser REVISADA o DESCARTADA."}), 400
    if not 3 <= len(respuesta) <= 1000:
        return jsonify({"error": "invalid_request",
                        "message": "Escriba qué se hizo con la alerta (3 a 1000 caracteres)."}), 400

    sub = g.principal.get("sub")
    db = get_db()
    try:
        alerta = db.execute("SELECT * FROM alertas WHERE id = ?", (alerta_id,)).fetchone()
        if not alerta:
            return jsonify({"error": "not_found"}), 404

        recurso = _recurso_alertado(db, alerta["recurso"], alerta["recurso_id"])
        # SF-09: nadie revisa una alerta sobre algo en lo que participó
        if recurso and sub in _participantes(alerta["recurso"], recurso):
            return jsonify({"error": "conflict_of_interest",
                            "message": "No puede revisar una alerta sobre un registro en el que participó."}), 403

        cursor = db.execute("""
            UPDATE alertas
            SET estado = ?, respuesta = ?, revisor_sub = ?, fecha_revision = CURRENT_TIMESTAMP
            WHERE id = ? AND estado = 'ABIERTA'
        """, (decision, respuesta, sub, alerta_id))
        db.commit()
    finally:
        db.close()

    if cursor.rowcount == 0:
        return jsonify({"error": "conflict",
                        "message": "La alerta ya fue revisada."}), 409

    registrar_auditoria("REVISAR", "ALERTA", alerta_id, detalle=decision)
    texto = "Alerta marcada como revisada." if decision == "REVISADA" else "Alerta descartada."
    return jsonify({"mensaje": texto}), 200


# --------------------------------------------------
# BORRADO: NADIE BORRA (trazabilidad) – CP-05
# --------------------------------------------------

@api.route("/tickets/<int:ticket_id>", methods=["DELETE"])
@api.route("/accesos/<int:ticket_id>", methods=["DELETE"])
@require_token
def borrar_no_permitido(ticket_id):
    # La matriz no da permiso de borrado a ningún rol: los registros se
    # cierran, no se eliminan. El intento queda en la auditoría.
    return jsonify({
        "error": "forbidden",
        "message": "Los registros no se borran: se cierran o se rechazan."
    }), 403


def registrar_rutas(app):
    app.register_blueprint(api)
