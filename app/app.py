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
    request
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

        return oauth.keycloak.authorize_redirect(
            redirect_uri,
            state=state,
            nonce=nonce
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

    return render_template(
        "dashboard.html",
        user=session["user"],
        csrf_token=session["csrf_token"],
        realm=Config.KEYCLOAK_REALM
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

    return render_template(
        "panel_ti.html",
        user=session["user"],
        csrf_token=session["csrf_token"]
    )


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

    return render_template(
        "pruebas.html",
        user=session["user"],
        csrf_token=session["csrf_token"],
        resultados=resultados
    )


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

    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'"
    )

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
