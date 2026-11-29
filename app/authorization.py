
import time
from functools import wraps
from threading import Lock

import requests
from flask import request, jsonify, g
from joserfc import jwt
from joserfc.jwk import KeySet

from config import (
    KEYCLOAK_ISSUER,
    KEYCLOAK_CLIENT_ID,
    KEYCLOAK_JWKS_URI,
    CERBEROS_API_AUDIENCE,
    JWT_ALGORITHMS,
    JWKS_CACHE_SECONDS,
    TLS_VERIFY,
)


class TokenValidationError(Exception):
    """Error de validación del access token."""


# Caché de claves públicas de Keycloak
_jwks_cache = None
_jwks_loaded_at = 0
_jwks_lock = Lock()


# Mapeo de grupos Samba a roles Cerberos
GROUP_ROLE_MAP = {
    "GRP_TI_ADMIN": "ROL_ADMIN",
    "GRP_TI_TECNICO": "ROL_TECNICO",
    "GRP_TI_SUPERVISOR": "ROL_SUPERVISOR",
    "GRP_RRHH_JEFE_AREA": "ROL_JEFE_AREA",
    "GRP_RRHH_EMPLEADO": "ROL_EMPLEADO",
    "GRP_FIN_JEFE_AREA": "ROL_JEFE_AREA",
    "GRP_FIN_EMPLEADO": "ROL_EMPLEADO",
    "GRP_AUD_AUDITOR": "ROL_AUDITOR",
    "GRP_GEN_INVITADO": "ROL_INVITADO",
}


def get_jwks(force_refresh=False):
    """Obtiene y almacena temporalmente las claves públicas JWKS."""
    global _jwks_cache, _jwks_loaded_at

    with _jwks_lock:
        now = time.monotonic()

        if (
            not force_refresh
            and _jwks_cache is not None
            and now - _jwks_loaded_at < JWKS_CACHE_SECONDS
        ):
            return _jwks_cache

        response = requests.get(
            KEYCLOAK_JWKS_URI,
            verify=TLS_VERIFY,
            timeout=10,
        )
        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            raise TokenValidationError("Respuesta JWKS inválida.")

        _jwks_cache = KeySet.import_key_set(data)
        _jwks_loaded_at = now

        return _jwks_cache


def validate_access_token(token_string):
    """Verifica firma, emisor, audiencia y expiración del JWT."""

    if not token_string:
        raise TokenValidationError("Token vacío.")

    try:
        # Primero intenta con la caché actual.
        try:
            key_set = get_jwks()
            token = jwt.decode(
                token_string,
                key_set,
                algorithms=JWT_ALGORITHMS,
            )
        except Exception:
            # Actualiza las claves por si Keycloak rotó su firma.
            key_set = get_jwks(force_refresh=True)
            token = jwt.decode(
                token_string,
                key_set,
                algorithms=JWT_ALGORITHMS,
            )

        claims = dict(token.claims)

        # Validación del emisor
        if claims.get("iss") != KEYCLOAK_ISSUER:
            raise TokenValidationError("Emisor inválido.")

        # Validación de audiencia
        audience = claims.get("aud")

        if isinstance(audience, str):
            valid_audience = audience == CERBEROS_API_AUDIENCE
        elif isinstance(audience, list):
            valid_audience = CERBEROS_API_AUDIENCE in audience
        else:
            valid_audience = False

        if not valid_audience:
            raise TokenValidationError("Audiencia inválida.")

        # Validación de expiración
        exp = claims.get("exp")

        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise TokenValidationError("Expiración ausente o inválida.")

        if time.time() >= exp:
            raise TokenValidationError("Token expirado.")

        # Validación de inicio de validez
        nbf = claims.get("nbf")

        if nbf is not None:
            if isinstance(nbf, bool) or not isinstance(nbf, (int, float)):
                raise TokenValidationError("Claim nbf inválido.")

            if time.time() < nbf:
                raise TokenValidationError("Token todavía no válido.")

        # Identificador obligatorio del usuario
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise TokenValidationError("Identidad del usuario ausente.")

        # Solo access tokens: un ID token o un refresh token no sirven para la API
        if claims.get("typ") != "Bearer":
            raise TokenValidationError("Tipo de token no permitido.")

        # El token debe haber sido emitido para el cliente de Cerberos
        if claims.get("azp") != KEYCLOAK_CLIENT_ID:
            raise TokenValidationError("Cliente emisor no permitido.")

        return claims

    except TokenValidationError:
        raise
    except Exception as error:
        raise TokenValidationError("Token inválido o firma incorrecta.") from error


def extract_roles(claims):
    """Obtiene roles desde los claims habituales de Keycloak."""

    roles = set()

    # Roles del realm
    realm_access = claims.get("realm_access", {})
    if isinstance(realm_access, dict):
        roles.update(realm_access.get("roles", []))

    # Roles del cliente
    resource_access = claims.get("resource_access", {})
    if isinstance(resource_access, dict):
        client_roles = resource_access.get(KEYCLOAK_CLIENT_ID, {})
        if isinstance(client_roles, dict):
            roles.update(client_roles.get("roles", []))

    # Claim personalizado
    custom_roles = claims.get("roles", [])
    if isinstance(custom_roles, list):
        roles.update(custom_roles)

    # Conversión de grupos Samba a roles Cerberos
    groups = claims.get("groups", [])

    if isinstance(groups, list):
        for group in groups:
            group_name = str(group).rstrip("/").split("/")[-1]
            role = GROUP_ROLE_MAP.get(group_name)

            if role:
                roles.add(role)

    return roles


def extract_area(claims):
    """Obtiene el área del usuario."""

    area = claims.get("area") or claims.get("department")

    if isinstance(area, str):
        return area.upper()

    return None


def extract_scopes(claims):
    """Obtiene los scopes estándar y personalizados del access token."""

    scopes = set()

    scope_claim = claims.get("scope", "")
    custom_scopes = claims.get("cerberos_scopes", [])

    if isinstance(scope_claim, str):
        scopes.update(scope_claim.split())
    elif isinstance(scope_claim, list):
        scopes.update(scope_claim)

    if isinstance(custom_scopes, str):
        scopes.update(custom_scopes.split())
    elif isinstance(custom_scopes, list):
        scopes.update(custom_scopes)

    return scopes


def require_token(f):
    """Exige un access token válido en Authorization: Bearer."""

    @wraps(f)
    def decorated(*args, **kwargs):

        auth_header = request.headers.get("Authorization", "")

        parts = auth_header.split()

        if len(parts) != 2 or parts[0].lower() != "bearer":
            return jsonify({
                "error": "unauthorized",
                "message": "Se requiere un Bearer Token válido."
            }), 401

        try:
            claims = validate_access_token(parts[1])

        except TokenValidationError:
            return jsonify({
                "error": "invalid_token",
                "message": "El access token no es válido."
            }), 401

        g.principal = claims
        g.roles = extract_roles(claims)
        g.area = extract_area(claims)
        g.scopes = extract_scopes(claims)

        return f(*args, **kwargs)

    return decorated


def require_role(*allowed_roles, area=None):
    """Exige al menos uno de los roles indicados."""

    def decorator(f):

        @wraps(f)
        def decorated(*args, **kwargs):

            if not hasattr(g, "principal"):
                return jsonify({"error": "unauthorized"}), 401

            if not g.roles.intersection(allowed_roles):
                return jsonify({
                    "error": "forbidden",
                    "message": "No tienes el rol necesario."
                }), 403

            if area is not None and g.area != area:
                return jsonify({
                    "error": "forbidden",
                    "message": "No tienes autorización para esta área."
                }), 403

            return f(*args, **kwargs)

        return decorated

    return decorator


def require_scope(*required_scopes):
    """Exige todos los scopes indicados."""

    def decorator(f):

        @wraps(f)
        def decorated(*args, **kwargs):

            if not hasattr(g, "principal"):
                return jsonify({"error": "unauthorized"}), 401

            missing = set(required_scopes) - g.scopes

            if missing:
                return jsonify({
                    "error": "insufficient_scope",
                    "message": "Faltan permisos de acceso."
                }), 403

            return f(*args, **kwargs)

        return decorated

    return decorator


def require_owner(owner_field="creador_sub"):
    """Comprueba que el usuario autenticado sea propietario del registro."""

    def decorator(f):

        @wraps(f)
        def decorated(*args, **kwargs):

            if not hasattr(g, "principal"):
                return jsonify({
                    "error": "unauthorized",
                    "message": "Se requiere autenticación."
                }), 401

            owner_sub = kwargs.get(owner_field)

            if not owner_sub:
                return jsonify({
                    "error": "forbidden",
                    "message": "No se pudo comprobar la propiedad del recurso."
                }), 403

            if owner_sub != g.principal.get("sub"):
                return jsonify({
                    "error": "forbidden",
                    "message": "No tienes autorización sobre este registro."
                }), 403

            return f(*args, **kwargs)

        return decorated

    return decorator
