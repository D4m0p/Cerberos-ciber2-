"""Cliente mínimo de la API de administración de Keycloak.

Lo usa la API de Cerberos para «Mi cuenta» y el panel de identidades. Se
autentica con la cuenta de servicio cli-cerberosgestion-dev (client
credentials), que en Keycloak solo tiene view-users, view-events y
manage-users. Nunca recibe ni envía contraseñas de usuarios.

Quién puede pedir cada operación lo decide api.py (rol, scope y SF-07);
aquí solo se exponen las pocas operaciones que la app necesita.
"""

import re
import time
from threading import Lock

import requests

from config import Config, TLS_VERIFY

_BASE = f"{Config.KEYCLOAK_URL}/admin/realms/{Config.KEYCLOAK_REALM}"
_TOKEN_URL = f"{Config.ISSUER}/protocol/openid-connect/token"
_RE_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Eventos que interesan en pantalla (los demás son ruido técnico)
EVENTOS_LOGIN = (
    "LOGIN", "LOGIN_ERROR", "LOGOUT", "UPDATE_TOTP", "REMOVE_TOTP",
    "USER_DISABLED_BY_TEMPORARY_LOCKOUT",
)

_token = {"valor": None, "vence": 0}
_lock = Lock()


class KeycloakNoDisponible(Exception):
    """Keycloak no respondió o la cuenta de servicio no está configurada."""


def id_valido(user_id):
    """Los ids de Keycloak son UUID; cualquier otra cosa se rechaza antes
    de armar una URL de la API de administración."""
    return isinstance(user_id, str) and bool(_RE_ID.match(user_id))


def _token_servicio():
    with _lock:
        if _token["valor"] and time.time() < _token["vence"] - 30:
            return _token["valor"]
        if not (Config.KEYCLOAK_GESTION_CLIENT_ID and Config.KEYCLOAK_GESTION_SECRET):
            raise KeycloakNoDisponible("Falta KEYCLOAK_GESTION_SECRET en .env")
        try:
            r = requests.post(_TOKEN_URL, data={
                "grant_type": "client_credentials",
                "client_id": Config.KEYCLOAK_GESTION_CLIENT_ID,
                "client_secret": Config.KEYCLOAK_GESTION_SECRET,
            }, verify=TLS_VERIFY, timeout=10)
            r.raise_for_status()
        except requests.RequestException as error:
            raise KeycloakNoDisponible(type(error).__name__) from error
        datos = r.json()
        _token.update(valor=datos["access_token"],
                      vence=time.time() + datos.get("expires_in", 60))
        return _token["valor"]


def _pedir(metodo, ruta, **kwargs):
    try:
        r = requests.request(
            metodo, _BASE + ruta,
            headers={"Authorization": f"Bearer {_token_servicio()}"},
            verify=TLS_VERIFY, timeout=10, **kwargs,
        )
    except requests.RequestException as error:
        raise KeycloakNoDisponible(type(error).__name__) from error
    if r.status_code >= 500 or r.status_code in (401, 403):
        raise KeycloakNoDisponible(f"HTTP {r.status_code}")
    return r


def _ms_a_iso(ms):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ms / 1000)) if ms else None


# ---------- Lectura ----------

def usuario(user_id):
    r = _pedir("GET", f"/users/{user_id}")
    return r.json() if r.status_code == 200 else None


def tiene_totp(user_id):
    r = _pedir("GET", f"/users/{user_id}/credentials")
    return any(c.get("type") == "otp" for c in r.json())


def bloqueo(user_id):
    r = _pedir("GET", f"/attack-detection/brute-force/users/{user_id}")
    d = r.json() if r.status_code == 200 else {}
    return {"bloqueado": bool(d.get("disabled")), "fallos": d.get("numFailures", 0)}


def grupos(user_id):
    r = _pedir("GET", f"/users/{user_id}/groups")
    return [g["name"] for g in r.json()]


def sesiones(user_id):
    r = _pedir("GET", f"/users/{user_id}/sessions")
    return [{
        "id": s["id"],
        "ip": s.get("ipAddress"),
        "inicio": _ms_a_iso(s.get("start")),
        "ultimo_acceso": _ms_a_iso(s.get("lastAccess")),
    } for s in r.json()]


def eventos(user_id=None, maximo=15):
    params = [("max", maximo)] + [("type", t) for t in EVENTOS_LOGIN]
    if user_id:
        params.append(("user", user_id))
    r = _pedir("GET", "/events", params=params)
    return [{
        "tipo": e.get("type"),
        "fecha": _ms_a_iso(e.get("time")),
        "ip": e.get("ipAddress"),
        "error": e.get("error"),
        "usuario": (e.get("details") or {}).get("username"),
        "user_id": e.get("userId"),
    } for e in r.json()]


def personas():
    """Usuarios del directorio (federados). Excluye cuentas de servicio."""
    r = _pedir("GET", "/users", params={"max": 500, "briefRepresentation": "false"})
    return [u for u in r.json()
            if u.get("federationLink") and not u.get("serviceAccountClientId")]


# ---------- Acciones ----------

def cerrar_sesion(session_id):
    _pedir("DELETE", f"/sessions/{session_id}")


def desbloquear(user_id):
    _pedir("DELETE", f"/attack-detection/brute-force/users/{user_id}")


def reiniciar_totp(user_id):
    """Borra el TOTP registrado y obliga a registrar uno nuevo al entrar."""
    for c in _pedir("GET", f"/users/{user_id}/credentials").json():
        if c.get("type") == "otp":
            _pedir("DELETE", f"/users/{user_id}/credentials/{c['id']}")
    u = usuario(user_id)
    acciones = set(u.get("requiredActions") or []) | {"CONFIGURE_TOTP"}
    _pedir("PUT", f"/users/{user_id}", json={"requiredActions": sorted(acciones)})
