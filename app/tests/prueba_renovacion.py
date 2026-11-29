import sys
import time

from pathlib import Path
from unittest.mock import patch, Mock

# Permitir importar la aplicacion principal

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent.parent)
)

from app import app, obtener_access_token
from flask import session


resultados = []


def comprobar(nombre, condicion):

    resultados.append(bool(condicion))

    estado = "PASS" if condicion else "FAIL"

    print(f"{nombre}: {estado}")


# Crear una sesion ficticia independiente

def preparar_sesion(expiracion):

    session.clear()

    session["user"] = {
        "sub": "usuario-ficticio",
        "username": "usuario.prueba"
    }

    session["session_until"] = time.time() + 1800

    session["tokens"] = {
        "access_token": "access-token-ficticio",
        "refresh_token": "refresh-token-ficticio",
        "expires_at": expiracion
    }


metadata = {
    "token_endpoint": (
        "https://localhost:8443/realms/Cerberos.lab/"
        "protocol/openid-connect/token"
    )
}


print("=== PRUEBAS DE RENOVACION DE TOKENS ===")
print()


with app.test_request_context(
    base_url="https://localhost:5000"
):

    # ==========================================
    # REN-01: ACCESS TOKEN VIGENTE
    # ==========================================

    preparar_sesion(time.time() + 300)

    with patch("app.requests.post") as peticion:

        token = obtener_access_token()

        comprobar(
            "REN-01 Token vigente conservado",
            token == "access-token-ficticio"
            and not peticion.called
        )


    # ==========================================
    # REN-02: RENOVACION EXITOSA
    # ==========================================

    preparar_sesion(time.time() - 60)

    respuesta = Mock()

    respuesta.json.return_value = {
        "access_token": "nuevo-access-token",
        "refresh_token": "nuevo-refresh-token",
        "expires_in": 300
    }

    with patch(
        "app.oauth.keycloak.load_server_metadata",
        return_value=metadata
    ), patch(
        "app.requests.post",
        return_value=respuesta
    ) as peticion:

        token = obtener_access_token()

        comprobar(
            "REN-02 Renovacion exitosa",
            token == "nuevo-access-token"
            and peticion.call_count == 1
        )

        # Comprobar almacenamiento del nuevo token

        comprobar(
            "REN-03 Nuevo access token almacenado",
            session["tokens"]["access_token"]
            == "nuevo-access-token"
        )

        # Comprobar actualizacion del refresh token

        comprobar(
            "REN-04 Nuevo refresh token almacenado",
            session["tokens"]["refresh_token"]
            == "nuevo-refresh-token"
        )

        # Comprobar nueva fecha de expiracion

        comprobar(
            "REN-05 Expiracion actualizada",
            session["tokens"]["expires_at"]
            > time.time()
        )


    # ==========================================
    # REN-06: RENOVACION RECHAZADA
    # ==========================================

    preparar_sesion(time.time() - 60)

    respuesta_error = Mock()

    respuesta_error.raise_for_status.side_effect = (
        Exception("Renovacion rechazada")
    )

    with patch(
        "app.oauth.keycloak.load_server_metadata",
        return_value=metadata
    ), patch(
        "app.requests.post",
        return_value=respuesta_error
    ):

        token = obtener_access_token()

        comprobar(
            "REN-06 Renovacion fallida rechazada",
            token is None
        )

        comprobar(
            "REN-07 Sesion eliminada tras fallo",
            "user" not in session
            and "tokens" not in session
        )


    # ==========================================
    # REN-08: REFRESH TOKEN AUSENTE
    # ==========================================

    preparar_sesion(time.time() - 60)

    session["tokens"]["refresh_token"] = None

    with patch("app.requests.post") as peticion:

        token = obtener_access_token()

        comprobar(
            "REN-08 Refresh token ausente",
            token is None
            and "user" not in session
            and not peticion.called
        )


    # ==========================================
    # REN-09: SESION LOCAL EXPIRADA
    # ==========================================

    preparar_sesion(time.time() + 300)

    session["session_until"] = time.time() - 60

    with patch("app.requests.post") as peticion:

        token = obtener_access_token()

        comprobar(
            "REN-09 Sesion expirada rechazada",
            token is None
            and "user" not in session
            and not peticion.called
        )

    session.clear()


# ==========================================
# RESULTADOS FINALES
# ==========================================

print()
print("Pruebas superadas:", sum(resultados))
print("Total de pruebas:", len(resultados))

if all(resultados):
    print("TODAS LAS PRUEBAS SUPERADAS")
else:
    print("EXISTEN PRUEBAS PENDIENTES")
    raise SystemExit(1)

print("=== PRUEBAS FINALIZADAS ===")
