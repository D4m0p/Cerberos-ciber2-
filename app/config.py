import os
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv

# Directorio principal del proyecto
BASE_DIR = Path(__file__).resolve().parent

# Cargar las variables de entorno
load_dotenv(BASE_DIR / ".env")


class Config:

    # Clave secreta de Flask
    SECRET_KEY = os.environ["FLASK_SECRET_KEY"]

    # Configuracion de Keycloak
    KEYCLOAK_URL = os.environ["KEYCLOAK_URL"].rstrip("/")
    KEYCLOAK_REALM = os.environ["KEYCLOAK_REALM"]

    # Credenciales del cliente confidencial
    KEYCLOAK_CLIENT_ID = os.environ["KEYCLOAK_CLIENT_ID"]
    KEYCLOAK_CLIENT_SECRET = os.environ["KEYCLOAK_CLIENT_SECRET"]

    # Certificado para verificar HTTPS
    KEYCLOAK_CA_CERT = os.environ["KEYCLOAK_CA_CERT"]

    # Cuenta de servicio para «Mi cuenta» y el panel de identidades.
    # Opcional: sin ella esas pantallas avisan que no están disponibles.
    KEYCLOAK_GESTION_CLIENT_ID = os.getenv("KEYCLOAK_GESTION_CLIENT_ID", "")
    KEYCLOAK_GESTION_SECRET = os.getenv("KEYCLOAK_GESTION_SECRET", "")

    # Emisor esperado del ID Token
    ISSUER = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}"

    # Documento de descubrimiento OIDC
    OIDC_DISCOVERY_URL = (
        f"{ISSUER}/.well-known/openid-configuration"
    )

    # Scopes solicitados a Keycloak
    OIDC_SCOPE = os.getenv(
        "OIDC_SCOPE",
        "openid profile email"
    )

    # Direccion HTTPS de la aplicacion Flask
    APP_BASE_URL = os.environ["APP_BASE_URL"].rstrip("/")

    # Configuracion de cookies seguras
    SESSION_COOKIE_NAME = "cerberos_session"

    SESSION_COOKIE_SECURE = True

    SESSION_COOKIE_HTTPONLY = True

    SESSION_COOKIE_SAMESITE = "Lax"

    # Configuracion de la duracion de la sesion
    SESSION_PERMANENT = True

    PERMANENT_SESSION_LIFETIME = timedelta(minutes=30)

    SESSION_REFRESH_EACH_REQUEST = False


# ==========================================
# VALIDACION DEL ACCESS TOKEN EN LA API (FASE 5)
# ==========================================

# Emisor y cliente esperados
KEYCLOAK_ISSUER = Config.ISSUER
KEYCLOAK_CLIENT_ID = Config.KEYCLOAK_CLIENT_ID

# Claves publicas de Keycloak para verificar la firma
KEYCLOAK_JWKS_URI = f"{Config.ISSUER}/protocol/openid-connect/certs"

# Audiencia que debe traer el access token
CERBEROS_API_AUDIENCE = os.getenv("CERBEROS_API_AUDIENCE", "cerberos-api")

# Solo se acepta RS256: impide tokens con alg "none" o HS256
JWT_ALGORITHMS = ["RS256"]

# Tiempo de cache de las claves publicas (segundos)
JWKS_CACHE_SECONDS = 300

# Certificado para verificar HTTPS hacia Keycloak
TLS_VERIFY = Config.KEYCLOAK_CA_CERT

# Certificado de la CA local que firmo el certificado de Flask,
# para que la pagina de pruebas llame a la API por HTTPS
APP_CA_CERT = os.getenv("APP_CA_CERT", str(BASE_DIR / "certs/cerberos-ca.crt"))
