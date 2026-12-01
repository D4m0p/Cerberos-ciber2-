import os
import time
import secrets
import logging
import requests

from functools import wraps
from urllib.parse import urlencode

from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    session,
    request,
    flash
)

from flask_session import Session
from cachelib.file import FileSystemCache
from authlib.integrations.flask_client import OAuth

from config import Config, BASE_DIR, APP_CA_CERT
from database import init_db
from api import registrar_rutas
from authorization import validate_access_token, extract_roles


# ==========================================
# 1. INICIALIZAR LA APLICACION FLASK
# ==========================================

app = Flask(__name__)

# Cargar la configuracion de config.py
app.config.from_object(Config)


# ==========================================
# 2. CONFIGURAR SESIONES EN EL SERVIDOR
# ==========================================

app.config["SESSION_TYPE"] = "cachelib"

app.config["SESSION_CACHELIB"] = FileSystemCache(
    cache_dir=str(BASE_DIR / ".session_cache"),
    threshold=500,
    mode=0o600
)

# Activar Flask-Session
Session(app)


# ==========================================
# 3. CONFIGURAR CONFIANZA HTTPS
# ==========================================

# Permitir que Requests y Authlib verifiquen
# el certificado de Keycloak.

os.environ["REQUESTS_CA_BUNDLE"] = (
    Config.KEYCLOAK_CA_CERT
)


# ==========================================
# 4. CONFIGURAR REGISTROS DE SEGURIDAD
# ==========================================

logging.basicConfig(level=logging.INFO)

logger = logging.getLogger("cerberos")

# Evitar registrar URLs con codigos OIDC
logging.getLogger("werkzeug").setLevel(
    logging.ERROR
)


# ==========================================
# 5. REGISTRAR KEYCLOAK EN AUTHLIB
# ==========================================

oauth = OAuth(app)

oauth.register(
    name="keycloak",

    client_id=Config.KEYCLOAK_CLIENT_ID,

    client_secret=Config.KEYCLOAK_CLIENT_SECRET,

    server_metadata_url=Config.OIDC_DISCOVERY_URL,

    client_kwargs={
        "scope": Config.OIDC_SCOPE,

        "code_challenge_method": "S256",

        "token_endpoint_auth_method":
            "client_secret_basic"
    }
)
# ==========================================
# 6. PROTEGER RUTAS MEDIANTE AUTENTICACION
# ==========================================

def login_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        # Comprobar que existe una sesion autenticada
        if "user" not in session:
            return redirect(url_for("login"))

        # Comprobar que la sesion no ha expirado
        if time.time() >= session.get("session_until", 0):
            session.clear()
            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


# ==========================================
# 7. PAGINA PRINCIPAL
# ==========================================

@app.route("/")
def index():

    # Con sesion activa, la portada es el panel
    if "user" in session and time.time() < session.get("session_until", 0):
        return redirect(url_for("dashboard"))

    return render_template(
        "index.html",
        user=session.get("user")
    )


# ==========================================
# 8. INICIAR AUTENTICACION OIDC + PKCE
# ==========================================

@app.route("/login")
def login():

    # Eliminar cualquier sesion anterior
    session.clear()

    # Generar valores aleatorios de seguridad
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)

    # Conservar el nonce esperado en el servidor
    session["expected_nonce"] = nonce

    # Establecer la URI registrada en Keycloak
    redirect_uri = (
        Config.APP_BASE_URL + "/callback"
    )

    try:

        # Authlib genera el code_verifier
        # y el code_challenge mediante S256

        # «Mi cuenta» puede pedir que Keycloak abra directamente la
        # pantalla para registrar el TOTP (Application Initiated Action).
        # Solo se acepta este valor; cualquier otro se ignora.
        extra = {}
        if request.args.get("accion") == "totp":
            extra["kc_action"] = "CONFIGURE_TOTP"

        return oauth.keycloak.authorize_redirect(
            redirect_uri,
            state=state,
            nonce=nonce,
            **extra
        )

    except Exception as error:

        session.clear()

        logger.warning(
            "OIDC_START_FAILED: %s",
            type(error).__name__
        )

        return render_template(
            "error.html",
            message="No se pudo conectar con Keycloak."
        ), 503


# ==========================================
# 9. CALLBACK Y VALIDACION DEL ID TOKEN
# ==========================================

@app.route("/callback")
def callback():

    try:

        # Recuperar el nonce original
        expected_nonce = session.pop(
            "expected_nonce", None
        )

        if not expected_nonce:
            raise ValueError("Nonce original ausente")

        # Intercambiar el codigo de autorizacion.
        # Authlib comprueba state, PKCE y la firma
        # del ID Token mediante las claves JWKS.

        token = oauth.keycloak.authorize_access_token(
            claims_options={
                "iss": {
                    "essential": True,
                    "value": Config.ISSUER
                },
                "aud": {
                    "essential": True
                },
                "exp": {
                    "essential": True
                },
                "nonce": {
                    "essential": True
                },
                "sub": {
                    "essential": True
                }
            },
            leeway=0
        )

        # Obtener los claims del ID Token validado
        claims = token.get("userinfo")

        if not token.get("id_token") or not claims:
            raise ValueError("ID Token no validado")

        # ------------------------------------------
        # VALIDACION DEL EMISOR (ISS)
        # ------------------------------------------

        if claims.get("iss") != Config.ISSUER:
            raise ValueError("Emisor incorrecto")

        # ------------------------------------------
        # VALIDACION DE LA AUDIENCIA (AUD)
        # ------------------------------------------

        audience = claims.get("aud", [])

        if isinstance(audience, str):
            audience = [audience]

        if Config.KEYCLOAK_CLIENT_ID not in audience:
            raise ValueError("Audiencia incorrecta")

        # Comprobar la parte autorizada
        azp = claims.get("azp")

        if azp is not None:
            if azp != Config.KEYCLOAK_CLIENT_ID:
                raise ValueError("AZP incorrecto")

        if len(audience) > 1:
            if azp != Config.KEYCLOAK_CLIENT_ID:
                raise ValueError("AZP requerido")

        # ------------------------------------------
        # VALIDACION DE LA EXPIRACION (EXP)
        # ------------------------------------------

        if float(claims["exp"]) <= time.time():
            raise ValueError("ID Token expirado")

        # ------------------------------------------
        # VALIDACION DEL NONCE
        # ------------------------------------------

        received_nonce = claims.get("nonce")

        if not isinstance(received_nonce, str):
            raise ValueError("Nonce ausente")

        if not secrets.compare_digest(
            received_nonce,
            expected_nonce
        ):
            raise ValueError("Nonce incorrecto")

        # ------------------------------------------
        # VALIDAR IDENTIFICADOR DEL USUARIO
        # ------------------------------------------

        if not claims.get("sub"):
            raise ValueError("Identidad ausente")

        if not token.get("access_token"):
            raise ValueError("Access Token ausente")

        # Los roles viajan en el access token (realm_access). Se valida
        # igual que en la API (firma JWKS, iss, aud, exp, typ, azp)
        # antes de mostrarlos.
        access_claims = validate_access_token(token["access_token"])

        if access_claims.get("sub") != claims["sub"]:
            raise ValueError("El access token no corresponde al usuario")

        roles = sorted(
            r for r in extract_roles(access_claims)
            if r.startswith("ROL_")
        )

        # ------------------------------------------
        # CREAR SESION AUTENTICADA
        # ------------------------------------------

        session.clear()

        session["user"] = {
            "sub": claims["sub"],

            "username": claims.get(
                "preferred_username",
                "Sin usuario"
            ),

            "name": claims.get(
                "name",
                "Usuario Cerberos"
            ),

            "email": claims.get(
                "email",
                "No disponible"
            ),

            "roles": roles,

            "area": claims.get(
                "area",
                "No asignada"
            )
        }

        # Almacenar tokens exclusivamente
        # en la sesion del servidor

        session["tokens"] = {
            "id_token": token["id_token"],

            "access_token": token["access_token"],

            "refresh_token": token.get(
                "refresh_token"
            ),

            "expires_at": token.get(
                "expires_at",
                time.time() + token.get(
                    "expires_in", 0
                )
            )
        }

        # Limite de sesion de 30 minutos
        session["session_until"] = (
            time.time() + 1800
        )

        # Proteccion CSRF para solicitudes POST
        session["csrf_token"] = (
            secrets.token_urlsafe(32)
        )

        # Regenerar identificador de sesion
        # para prevenir fijacion de sesion

        app.session_interface.regenerate(session)

        session.permanent = True

        # Registrar la autenticacion sin exponer tokens

        logger.info(
            "AUTH_SUCCESS: ID Token validado"
        )

        logger.info("Firma JWT: validada")
        logger.info("ISS: validado")
        logger.info("AUD: validado")
        logger.info("EXP: validado")
        logger.info("NONCE: validado")
        logger.info("Sesion segura creada")

        return redirect(url_for("dashboard"))

    except Exception as error:

        # Si falla cualquier validacion,
        # no permitir el acceso

        session.clear()

        logger.warning(
            "AUTH_FAILED: %s",
            type(error).__name__
        )

        return render_template(
            "error.html",
            message="Autenticacion no valida."
        ), 401


# ==========================================
# 10. PANEL DEL USUARIO AUTENTICADO
# ==========================================

@app.route("/dashboard")
@login_required
def dashboard():

    # Las estadisticas tambien registran al usuario en la API
    # (asi los tecnicos aparecen disponibles para asignar).
    _, estadisticas = llamar_api("GET", "/estadisticas")

    # Aviso de alertas del auditor pendientes para quien las revisa
    alertas_abiertas = None
    if roles_usuario() & ROLES_VEN_ALERTAS:
        codigo_a, lista_a = llamar_api("GET", "/alertas", params={"estado": "ABIERTA"})
        if codigo_a == 200:
            alertas_abiertas = len(lista_a)

    return pagina(
        "dashboard.html",
        activo="panel",
        alertas_abiertas=alertas_abiertas,
        estadisticas=estadisticas if isinstance(estadisticas, dict) else None,
        # Todos reportan fallas salvo el auditor, que solo lee (SF-03)
        puede_reportar=bool(roles_usuario() - {"ROL_AUDITOR"})
    )
# ==========================================
# 11. RENOVACION DEL ACCESS TOKEN
# ==========================================

def obtener_access_token():

    tokens = session.get("tokens")

    if not tokens:
        return None

    # Comprobar la duracion de la sesion local

    if time.time() >= session.get("session_until", 0):
        session.clear()
        return None

    # Utilizar el token actual si sigue vigente

    if time.time() < float(tokens["expires_at"]) - 30:

        return tokens["access_token"]

    # Obtener el refresh token almacenado

    refresh_token = tokens.get("refresh_token")

    if not refresh_token:
        session.clear()
        return None

    try:

        # Consultar los endpoints de Keycloak

        metadata = oauth.keycloak.load_server_metadata()

        # Solicitar un nuevo access token

        respuesta = requests.post(

            metadata["token_endpoint"],

            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token
            },

            auth=(
                Config.KEYCLOAK_CLIENT_ID,
                Config.KEYCLOAK_CLIENT_SECRET
            ),

            verify=Config.KEYCLOAK_CA_CERT,

            timeout=10
        )

        respuesta.raise_for_status()

        nuevos_tokens = respuesta.json()

        # Actualizar el access token

        tokens["access_token"] = (
            nuevos_tokens["access_token"]
        )

        # Guardar el nuevo refresh token si fue emitido

        tokens["refresh_token"] = nuevos_tokens.get(
            "refresh_token",
            refresh_token
        )

        # Actualizar la fecha de expiracion

        tokens["expires_at"] = (
            time.time()
            + int(nuevos_tokens["expires_in"])
        )

        session["tokens"] = tokens

        logger.info("TOKEN_REFRESH_SUCCESS")

        return tokens["access_token"]

    except Exception as error:

        logger.warning(
            "TOKEN_REFRESH_FAILED: %s",
            type(error).__name__
        )

        session.clear()

        return None
# ==========================================
# 12. COMPROBAR SESION Y ACCESS TOKEN
# ==========================================

@app.route("/session/check", methods=["POST"])
@login_required
def check_session():

    # Comprobar el token CSRF del formulario

    received_csrf = request.form.get(
        "csrf_token", ""
    )

    expected_csrf = session.get(
        "csrf_token", ""
    )

    if not expected_csrf or not secrets.compare_digest(
        received_csrf,
        expected_csrf
    ):

        return "Solicitud no autorizada", 403

    # Comprobar o renovar el access token

    access_token = obtener_access_token()

    if access_token is None:

        return redirect(url_for("login"))

    logger.info("SESSION_CHECK_SUCCESS")

    return redirect(url_for("dashboard"))
# ==========================================
# 13. CIERRE DE SESION Y REVOCACION
# ==========================================

@app.route("/logout", methods=["POST"])
def logout():

    # Comprobar si existe una sesion
    if "user" not in session:
        return redirect(url_for("index"))

    # Validar el token CSRF
    received_csrf = request.form.get(
        "csrf_token", ""
    )

    expected_csrf = session.get(
        "csrf_token", ""
    )

    if not expected_csrf or not secrets.compare_digest(
        received_csrf,
        expected_csrf
    ):
        return "Solicitud no autorizada", 403

    # Recuperar los tokens almacenados
    tokens = session.get("tokens", {})

    id_token = tokens.get("id_token")
    refresh_token = tokens.get("refresh_token")

    # Eliminar la sesion local de Flask
    session.clear()

    logger.info("LOCAL_LOGOUT_SUCCESS")

    try:

        # Obtener los endpoints de Keycloak
        metadata = oauth.keycloak.load_server_metadata()

    except Exception as error:

        logger.warning(
            "KEYCLOAK_LOGOUT_FAILED: %s",
            type(error).__name__
        )

        return render_template(
            "error.html",
            message=(
                "Sesion local cerrada, pero no fue "
                "posible contactar con Keycloak."
            )
        ), 503

    # Obtener el endpoint de revocacion
    revoke_endpoint = metadata.get(
        "revocation_endpoint"
    )

    # Solicitar la revocacion del refresh token
    if refresh_token and revoke_endpoint:

        try:

            respuesta = requests.post(

                revoke_endpoint,

                data={
                    "token": refresh_token,

                    "token_type_hint": "refresh_token"
                },

                auth=(
                    Config.KEYCLOAK_CLIENT_ID,
                    Config.KEYCLOAK_CLIENT_SECRET
                ),

                verify=Config.KEYCLOAK_CA_CERT,

                timeout=10
            )

            respuesta.raise_for_status()

            logger.info(
                "REFRESH_REVOCATION_REQUEST_ACCEPTED"
            )

        except Exception as error:

            logger.warning(
                "TOKEN_REVOCATION_FAILED: %s",
                type(error).__name__
            )

    # Obtener el endpoint de cierre de sesion
    logout_endpoint = metadata.get(
        "end_session_endpoint"
    )

    if not logout_endpoint:

        return render_template(
            "error.html",
            message=(
                "Sesion local cerrada, pero no se "
                "encontro el endpoint de logout."
            )
        ), 503

    # Configurar los parametros del logout OIDC
    parametros = {

        "client_id": Config.KEYCLOAK_CLIENT_ID,

        "post_logout_redirect_uri":
            Config.APP_BASE_URL + "/"
    }

    if id_token:

        parametros["id_token_hint"] = id_token

    logger.info("KEYCLOAK_LOGOUT_REQUESTED")

    # Redirigir a Keycloak para finalizar la sesion
    return redirect(
        logout_endpoint
        + "?"
        + urlencode(parametros)
    )
# ==========================================
# 13b. PANEL TI Y PRUEBAS DE AUTORIZACION (FASE 5)
# ==========================================

@app.route("/panel-ti")
@login_required
def panel_ti():

    # La pagina solo se muestra al area TI. La proteccion real de los
    # datos esta en la API, que valida rol y scope en cada endpoint.
    if session["user"].get("area") != "TI":

        logger.warning("PANEL_TI_DENIED")

        return render_template(
            "error.html",
            message="Acceso denegado: se requiere pertenecer al área TI."
        ), 403

    return pagina("panel_ti.html", activo="panel")


# Llamadas que se prueban con el token del usuario conectado.
# Cada rol obtiene un resultado distinto segun la matriz.
PRUEBAS_API = [
    ("Consultar tickets", "GET", "/api/tickets", None),
    ("Crear ticket", "POST", "/api/tickets", {
        "titulo": "Prueba de permisos",
        "descripcion": "Ticket creado desde la página de pruebas"
    }),
    ("Consultar solicitudes de acceso", "GET", "/api/accesos", None),
    ("Crear solicitud de acceso", "POST", "/api/accesos", {
        "sistema": "Sistema de prueba",
        "motivo": "Solicitud creada desde la página de pruebas"
    }),
    ("Consultar auditoría", "GET", "/api/auditoria", None),
    ("Consultar estadísticas", "GET", "/api/estadisticas", None),
    ("Listar técnicos para asignar", "GET", "/api/tecnicos", None),
    ("Ver configuración del sistema (CP-08)", "GET", "/api/config", None),
    ("Borrar el ticket 1 (CP-05)", "DELETE", "/api/tickets/1", None),
]


@app.route("/pruebas", methods=["POST"])
@login_required
def pruebas_api():

    received_csrf = request.form.get("csrf_token", "")
    expected_csrf = session.get("csrf_token", "")

    if not expected_csrf or not secrets.compare_digest(
        received_csrf,
        expected_csrf
    ):
        return "Solicitud no autorizada", 403

    access_token = obtener_access_token()

    if access_token is None:
        return redirect(url_for("login"))

    resultados = []

    for nombre, metodo, ruta, datos in PRUEBAS_API:

        try:

            respuesta = requests.request(
                metodo,
                Config.APP_BASE_URL + ruta,
                headers={"Authorization": f"Bearer {access_token}"},
                json=datos,
                verify=APP_CA_CERT,
                timeout=10
            )

            codigo = respuesta.status_code

            try:
                cuerpo = respuesta.json()
            except ValueError:
                cuerpo = None

        except requests.RequestException as error:

            codigo, cuerpo = None, {"error": type(error).__name__}

        # Resumen legible: cantidad de registros o el error de la API
        if isinstance(cuerpo, list):
            detalle = f"{len(cuerpo)} registro(s) visibles"
        elif isinstance(cuerpo, dict):
            detalle = (
                cuerpo.get("message")
                or cuerpo.get("mensaje")
                or cuerpo.get("error")
                or ", ".join(f"{k}: {v}" for k, v in cuerpo.items())
            )
        else:
            detalle = "-"

        resultados.append({
            "nombre": nombre,
            "metodo": metodo,
            "ruta": ruta,
            "codigo": codigo,
            "permitido": codigo is not None and codigo < 400,
            "detalle": detalle
        })

    logger.info("API_TESTS_RUN")

    return pagina("pruebas.html", activo="panel", resultados=resultados)


# ==========================================
# 13c. PANTALLAS DE LA MESA DE AYUDA
# ==========================================
# Todas las pantallas consultan la API con el access token del usuario.
# La autorizacion real ocurre en la API; aqui solo se decide que botones
# mostrar. Si alguien fuerza una accion, la API la niega y la audita.

ROLES_VEN_ALERTAS = {"ROL_ADMIN", "ROL_SUPERVISOR", "ROL_AUDITOR"}


def roles_usuario():
    return set(session.get("user", {}).get("roles", []))


def csrf_valido():
    recibido = request.form.get("csrf_token", "")
    esperado = session.get("csrf_token", "")
    return bool(esperado) and secrets.compare_digest(recibido, esperado)


def llamar_api(metodo, ruta, datos=None, params=None):
    """Llama a la API propia por HTTPS. Devuelve (codigo, cuerpo)."""
    access_token = obtener_access_token()

    if access_token is None:
        return None, None

    try:
        respuesta = requests.request(
            metodo,
            Config.APP_BASE_URL + "/api" + ruta,
            headers={"Authorization": f"Bearer {access_token}"},
            json=datos,
            params=params,
            verify=APP_CA_CERT,
            timeout=10
        )
    except requests.RequestException as error:
        logger.warning("API_CALL_FAILED: %s", type(error).__name__)
        return 503, {"message": "La API no respondió."}

    try:
        cuerpo = respuesta.json()
    except ValueError:
        cuerpo = None

    return respuesta.status_code, cuerpo


def mensaje_api(codigo, cuerpo, exito=None):
    """Guarda un aviso para la siguiente pantalla segun la respuesta.
    Sin texto de exito propio, se muestra el mensaje que devuelve la API."""
    if codigo is not None and codigo < 400:
        flash(exito or (cuerpo or {}).get("mensaje") or "Listo.", "ok")
    else:
        texto = (cuerpo or {}).get("message") or (cuerpo or {}).get("error") or "Error"
        flash(f"La API rechazó la operación (HTTP {codigo}): {texto}", "error")


def pagina(plantilla, **contexto):
    """Renderiza con los datos comunes de todas las pantallas."""
    roles = roles_usuario()

    return render_template(
        plantilla,
        user=session["user"],
        roles=roles,
        csrf_token=session["csrf_token"],
        realm=Config.KEYCLOAK_REALM,
        # Segundos que le quedan a la sesión, no la fecha absoluta (ZAP 10096)
        sesion_restante=max(0, int(session.get("session_until", 0) - time.time())),
        # Secciones visibles en la navegacion (la API decide de verdad)
        # Todos ven Tickets; Accesos sigue siendo solo para quien no es invitado
        nav_tickets=bool(roles),
        nav_mesa=bool(roles - {"ROL_INVITADO"}),
        nav_auditoria=bool(roles & {"ROL_ADMIN", "ROL_AUDITOR"}),
        nav_identidades=bool(roles & {"ROL_ADMIN", "ROL_AUDITOR"}),
        nav_alertas=bool(roles & ROLES_VEN_ALERTAS),
        **contexto
    )


def sin_sesion_o_error(codigo, cuerpo):
    """Respuesta comun cuando la API no entrega los datos."""
    if codigo is None:
        return redirect(url_for("login"))

    texto = (cuerpo or {}).get("message") or (cuerpo or {}).get("error") or "Error"
    return render_template(
        "error.html",
        message=f"La API respondió HTTP {codigo}: {texto}"
    ), codigo


# ---------- Tickets ----------

@app.route("/tickets")
@login_required
def tickets():
    codigo, lista = llamar_api("GET", "/tickets")

    if codigo != 200:
        return sin_sesion_o_error(codigo, lista)

    return pagina(
        "tickets.html",
        activo="tickets",
        tickets=lista,
        # Todos reportan fallas salvo el auditor, que solo lee (SF-03).
        # La API lo vuelve a comprobar.
        puede_crear=bool(roles_usuario() - {"ROL_AUDITOR"})
    )


@app.route("/tickets/nuevo", methods=["POST"])
@login_required
def ticket_nuevo():
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api("POST", "/tickets", {
        "tipo": request.form.get("tipo", "OTRO"),
        "titulo": request.form.get("titulo", ""),
        "descripcion": request.form.get("descripcion", "")
    })
    mensaje_api(codigo, cuerpo, "Ticket creado.")

    if codigo == 201:
        return redirect(url_for("ticket_detalle", ticket_id=cuerpo["ticket_id"]))

    return redirect(url_for("tickets"))


@app.route("/tickets/<int:ticket_id>")
@login_required
def ticket_detalle(ticket_id):
    codigo, ticket = llamar_api("GET", f"/tickets/{ticket_id}")

    if codigo != 200:
        return sin_sesion_o_error(codigo, ticket)

    _, comentarios = llamar_api("GET", f"/tickets/{ticket_id}/comentarios")

    roles = roles_usuario()
    sub = session["user"]["sub"]

    # Mismas reglas que la API (SF-03: el auditor solo lee;
    # SF-05: nadie atiende su propio ticket)
    es_creador = ticket["creador_sub"] == sub and "ROL_AUDITOR" not in roles
    es_tecnico = (
        "ROL_TECNICO" in roles
        and ticket.get("tecnico_sub") == sub
        and not es_creador
    )
    # Supervisor y admin gestionan la mesa de ayuda
    es_supervisor = bool(roles & {"ROL_SUPERVISOR", "ROL_ADMIN"})
    # Un ticket cerrado es definitivo: no se muestra ningún formulario
    if ticket.get("estado") == "CERRADO":
        es_creador = es_tecnico = es_supervisor = False

    tecnicos = []
    if es_supervisor:
        codigo_t, lista_t = llamar_api("GET", "/tecnicos")
        tecnicos = lista_t if codigo_t == 200 else []

    return pagina(
        "ticket.html",
        activo="tickets",
        ticket=ticket,
        comentarios=comentarios if isinstance(comentarios, list) else [],
        tecnicos=tecnicos,
        estados=["ABIERTO", "EN_PROCESO", "RESUELTO", "CERRADO"],
        prioridades=["BAJA", "MEDIA", "ALTA", "CRITICA"],
        puede_editar_texto=es_creador,
        puede_cambiar_estado=es_tecnico or (es_supervisor and not es_creador),
        puede_priorizar=es_supervisor and not es_creador,
        puede_asignar=es_supervisor,
        puede_comentar=es_creador or es_tecnico or es_supervisor
    )


@app.route("/tickets/<int:ticket_id>/actualizar", methods=["POST"])
@login_required
def ticket_actualizar(ticket_id):
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    # Solo se envian los campos que el formulario trae
    cambios = {}
    for campo in ("tipo", "titulo", "descripcion", "estado", "prioridad"):
        valor = request.form.get(campo)
        if valor:
            cambios[campo] = valor

    if "tecnico_sub" in request.form:
        cambios["tecnico_sub"] = request.form["tecnico_sub"] or None

    codigo, cuerpo = llamar_api("PATCH", f"/tickets/{ticket_id}", cambios)
    mensaje_api(codigo, cuerpo, "Ticket actualizado.")

    return redirect(url_for("ticket_detalle", ticket_id=ticket_id))


@app.route("/tickets/<int:ticket_id>/comentar", methods=["POST"])
@login_required
def ticket_comentar(ticket_id):
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api(
        "POST",
        f"/tickets/{ticket_id}/comentarios",
        {"contenido": request.form.get("contenido", "")}
    )
    mensaje_api(codigo, cuerpo, "Comentario agregado.")

    return redirect(url_for("ticket_detalle", ticket_id=ticket_id))


# ---------- Mi cuenta ----------

@app.route("/cuenta")
@login_required
def cuenta():
    codigo, datos = llamar_api("GET", "/cuenta")

    if codigo != 200:
        return sin_sesion_o_error(codigo, datos)

    return pagina("cuenta.html", activo="cuenta", cuenta=datos)


@app.route("/cuenta/cerrar-otras-sesiones", methods=["POST"])
@login_required
def cuenta_cerrar_otras():
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api("POST", "/cuenta/cerrar-otras-sesiones")
    mensaje_api(codigo, cuerpo)

    return redirect(url_for("cuenta"))


# ---------- Panel de identidades (admin y auditor) ----------

@app.route("/identidades")
@login_required
def identidades():
    codigo, datos = llamar_api("GET", "/identidades")

    if codigo != 200:
        return sin_sesion_o_error(codigo, datos)

    return pagina(
        "identidades.html",
        activo="identidades",
        usuarios=datos["usuarios"],
        eventos=datos["eventos"],
        # Solo el admin ve los botones; la API vuelve a comprobarlo
        puede_actuar="ROL_ADMIN" in roles_usuario(),
        mi_sub=session["user"]["sub"]
    )


@app.route("/identidades/<user_id>/<accion>", methods=["POST"])
@login_required
def identidad_accion(user_id, accion):
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    if accion not in ("desbloquear", "reiniciar-totp"):
        return "Acción no válida", 404

    codigo, cuerpo = llamar_api("POST", f"/identidades/{user_id}/{accion}")
    mensaje_api(codigo, cuerpo)

    return redirect(url_for("identidades"))


# ---------- Solicitudes de acceso ----------

@app.route("/accesos")
@login_required
def accesos():
    codigo, lista = llamar_api("GET", "/accesos")

    if codigo != 200:
        return sin_sesion_o_error(codigo, lista)

    roles = roles_usuario()
    sub = session["user"]["sub"]
    area = session["user"].get("area")

    # Acciones que se muestran en cada fila (la API vuelve a comprobarlas)
    for s in lista:
        s["puede_decidir"] = (
            "ROL_JEFE_AREA" in roles
            and s["estado"] == "PENDIENTE"
            and s["area"] == area
            and s["creador_sub"] != sub
        )
        s["puede_ejecutar"] = (
            "ROL_TECNICO" in roles
            and s["estado"] == "APROBADA"
            and s.get("aprobador_sub") != sub
        )

    return pagina(
        "accesos.html",
        activo="accesos",
        solicitudes=lista,
        puede_crear="ROL_EMPLEADO" in roles
    )


@app.route("/accesos/nueva", methods=["POST"])
@login_required
def acceso_nuevo():
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api("POST", "/accesos", {
        "sistema": request.form.get("sistema", ""),
        "motivo": request.form.get("motivo", "")
    })
    mensaje_api(codigo, cuerpo, "Solicitud enviada a su jefe de área.")

    return redirect(url_for("accesos"))


@app.route("/accesos/<int:solicitud_id>/<accion>", methods=["POST"])
@login_required
def acceso_accion(solicitud_id, accion):
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    textos = {
        "aprobar": "Solicitud aprobada.",
        "rechazar": "Solicitud rechazada.",
        "ejecutar": "Acceso otorgado: solicitud ejecutada."
    }

    if accion not in textos:
        return "Acción no válida", 404

    codigo, cuerpo = llamar_api("POST", f"/accesos/{solicitud_id}/{accion}")
    mensaje_api(codigo, cuerpo, textos[accion])

    return redirect(url_for("accesos"))


# ---------- Alertas del auditor ----------

@app.route("/alertas")
@login_required
def alertas():
    filtro = request.args.get("estado", "")
    codigo, lista = llamar_api(
        "GET", "/alertas", params={"estado": filtro} if filtro else None
    )

    if codigo != 200:
        return sin_sesion_o_error(codigo, lista)

    roles = roles_usuario()
    sub = session["user"]["sub"]
    return pagina(
        "alertas.html",
        activo="alertas",
        alertas=lista,
        filtro=filtro,
        mi_sub=sub,
        puede_alertar="ROL_AUDITOR" in roles,
        puede_revisar=bool(roles & {"ROL_ADMIN", "ROL_SUPERVISOR"}),
        # Si llega desde un ticket o una solicitud, el formulario ya viene lleno
        recurso=request.args.get("recurso", "TICKET").upper(),
        recurso_id=request.args.get("id", type=int) or "",
    )


@app.route("/alertas/nueva", methods=["POST"])
@login_required
def alerta_nueva():
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api("POST", "/alertas", {
        "recurso": request.form.get("recurso", ""),
        "recurso_id": request.form.get("recurso_id", ""),
        "motivo": request.form.get("motivo", ""),
        "detalle": request.form.get("detalle", ""),
    })
    mensaje_api(codigo, cuerpo)

    return redirect(url_for("alertas"))


@app.route("/alertas/<int:alerta_id>/revisar", methods=["POST"])
@login_required
def alerta_revisar(alerta_id):
    if not csrf_valido():
        return "Solicitud no autorizada", 403

    codigo, cuerpo = llamar_api("POST", f"/alertas/{alerta_id}/revisar", {
        "decision": request.form.get("decision", ""),
        "respuesta": request.form.get("respuesta", ""),
    })
    mensaje_api(codigo, cuerpo)

    return redirect(url_for("alertas"))


# ---------- Auditoria y configuracion ----------

@app.route("/auditoria")
@login_required
def auditoria():
    filtro = request.args.get("resultado", "")
    codigo, registros = llamar_api(
        "GET", "/auditoria",
        params={"resultado": filtro} if filtro else None
    )

    if codigo != 200:
        return sin_sesion_o_error(codigo, registros)

    return pagina("auditoria.html", activo="auditoria", registros=registros, filtro=filtro)


@app.route("/configuracion")
@login_required
def configuracion():
    codigo, datos = llamar_api("GET", "/config")

    if codigo != 200:
        return sin_sesion_o_error(codigo, datos)

    return pagina("configuracion.html", activo="panel", config=datos)


# ==========================================
# 14. CABECERAS DE SEGURIDAD HTTP
# ==========================================

@app.after_request
def security_headers(response):

    # Evitar almacenar informacion sensible
    # en la cache del navegador

    response.headers["Cache-Control"] = "no-store"

    # Impedir la interpretacion incorrecta
    # del tipo de contenido

    response.headers["X-Content-Type-Options"] = (
        "nosniff"
    )

    # Proteger contra ataques de clickjacking

    response.headers["X-Frame-Options"] = "DENY"

    # Evitar enviar informacion de las URLs
    # a otros sitios web

    response.headers["Referrer-Policy"] = (
        "no-referrer"
    )

    # Restringir los recursos que puede
    # cargar la aplicacion

    # form-action no hereda de default-src (hallazgo ZAP 10055): se limita a
    # la propia app y a Keycloak, adonde redirige el cierre de sesión.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        f"form-action 'self' {Config.KEYCLOAK_URL}; "
        "frame-ancestors 'none'"
    )

    # Fase 6 (OWASP ZAP): obligar HTTPS en visitas futuras (10035)
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains"
    )

    # Aislar la ventana y los recursos de otros sitios y apagar APIs
    # del navegador que la aplicación no usa
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    )

    # Las redirecciones no necesitan cuerpo; así la URL de Keycloak con
    # state y nonce no se repite en el HTML (10044)
    if 300 <= response.status_code < 400 and not response.direct_passthrough:
        response.set_data(b"")

    return response
# ==========================================
# 14b. API PROTEGIDA Y BASE DE DATOS
# ==========================================

init_db()

registrar_rutas(app)


# ==========================================
# 15. EJECUTAR FLASK MEDIANTE HTTPS
# ==========================================

if __name__ == "__main__":

    # No revelar el servidor ni su versión (ZAP 10036): Werkzeug escribe
    # la cabecera Server por su cuenta, así que se cambia en el servidor.
    from werkzeug.serving import WSGIRequestHandler
    WSGIRequestHandler.server_version = "Cerberos"
    WSGIRequestHandler.sys_version = ""

    # Ubicacion del certificado y clave privada

    certificado = BASE_DIR / "certs/flask.crt"

    clave_privada = BASE_DIR / "certs/flask.key"

    # Comprobar que existen los certificados

    if not certificado.is_file():
        raise FileNotFoundError(
            "No se encontro el certificado HTTPS"
        )

    if not clave_privada.is_file():
        raise FileNotFoundError(
            "No se encontro la clave privada HTTPS"
        )

    print("====================================")
    print(" CERBEROS - Mesa de ayuda TI")
    print(" Fases 4 y 5 - Autenticacion y autorizacion")
    print("====================================")
    # El puerto sale de APP_BASE_URL (5000 en la VM; otro si esta ocupado)
    from urllib.parse import urlsplit
    puerto = urlsplit(Config.APP_BASE_URL).port or 5000

    print(f"Servidor: {Config.APP_BASE_URL}")
    print("Protocolo: HTTPS")
    print("Autenticacion: OIDC + PKCE S256")
    print(f"API protegida: {Config.APP_BASE_URL}/api")
    print("Modo depuracion: Desactivado")
    print("====================================")

    app.run(
        host="127.0.0.1",
        port=puerto,
        debug=False,
        ssl_context=(
            str(certificado),
            str(clave_privada)
        )
    )
