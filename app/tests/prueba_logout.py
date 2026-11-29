import sys
import time
import secrets

from pathlib import Path
from unittest.mock import patch, Mock
from urllib.parse import urlparse, parse_qs

# Permitir importar la aplicacion principal

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent.parent)
)

from app import app
from config import Config


BASE_URL = "https://localhost:5000"

resultados = []

metadata = {
    "revocation_endpoint": (
        Config.ISSUER
        + "/protocol/openid-connect/revoke"
    ),

    "end_session_endpoint": (
        Config.ISSUER
        + "/protocol/openid-connect/logout"
    )
}


def comprobar(nombre, condicion):

    resultados.append(bool(condicion))

    estado = "PASS" if condicion else "FAIL"

    print(f"{nombre}: {estado}")


# ==========================================
# CREAR UNA SESION FICTICIA
# ==========================================

def preparar_sesion(cliente):

    csrf = secrets.token_urlsafe(32)

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        sesion.clear()

        sesion["user"] = {
            "sub": "usuario-ficticio",
            "username": "usuario.prueba"
        }

        sesion["tokens"] = {
            "id_token": "id-token-ficticio",
            "access_token": "access-token-ficticio",
            "refresh_token": "refresh-token-ficticio",
            "expires_at": time.time() + 300
        }

        sesion["csrf_token"] = csrf

        sesion["session_until"] = time.time() + 1800

        sesion.permanent = True

    return csrf


print("=== PRUEBAS DE LOGOUT Y REVOCACION ===")
print()


# ==========================================
# CIERRE DE SESION EXITOSO
# ==========================================

with app.test_client() as cliente:

    csrf = preparar_sesion(cliente)

    respuesta_simulada = Mock()
    respuesta_simulada.status_code = 200

    with patch(
        "app.oauth.keycloak.load_server_metadata",
        return_value=metadata
    ), patch(
        "app.requests.post",
        return_value=respuesta_simulada
    ) as peticion:

        respuesta = cliente.post(
            "/logout",
            base_url=BASE_URL,
            data={"csrf_token": csrf}
        )

        comprobar(
            "LOG-01 Logout aceptado",
            respuesta.status_code == 302
        )

        comprobar(
            "LOG-02 Solicitud de revocacion enviada",
            peticion.call_count == 1
        )

        # Comprobar el endpoint utilizado

        comprobar(
            "LOG-03 Endpoint de revocacion correcto",
            peticion.called
            and peticion.call_args.args[0]
            == metadata["revocation_endpoint"]
        )

        # Comprobar los datos enviados

        datos = (
            peticion.call_args.kwargs.get("data", {})
            if peticion.called else {}
        )

        comprobar(
            "LOG-04 Refresh token enviado a revocacion",
            datos.get("token")
            == "refresh-token-ficticio"
            and datos.get("token_type_hint")
            == "refresh_token"
        )

        # Comprobar redireccion hacia Keycloak

        destino = urlparse(
            respuesta.headers.get("Location", "")
        )

        comprobar(
            "LOG-05 Redireccion a Keycloak logout",
            destino.scheme == "https"
            and destino.netloc == "localhost:8443"
            and destino.path
            == urlparse(
                metadata["end_session_endpoint"]
            ).path
        )

        parametros = parse_qs(destino.query)

        comprobar(
            "LOG-06 URI de retorno correcta",
            parametros.get(
                "post_logout_redirect_uri", []
            ) == [BASE_URL + "/"]
        )

        comprobar(
            "LOG-07 ID Token Hint presente",
            parametros.get("id_token_hint", [])
            == ["id-token-ficticio"]
        )

        comprobar(
            "LOG-08 Verificacion TLS habilitada",
            peticion.called
            and peticion.call_args.kwargs.get("verify")
            == Config.KEYCLOAK_CA_CERT
        )

    # Comprobar que la sesion local fue eliminada

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        comprobar(
            "LOG-09 Sesion local eliminada",
            "user" not in sesion
            and "tokens" not in sesion
        )

    # Intentar volver al dashboard

    respuesta = cliente.get(
        "/dashboard",
        base_url=BASE_URL
    )

    comprobar(
        "LOG-10 Dashboard protegido tras logout",
        respuesta.status_code == 302
        and respuesta.headers.get("Location")
        == "/login"
    )


# ==========================================
# SIMULAR UN FALLO DE REVOCACION
# ==========================================

with app.test_client() as cliente:

    csrf = preparar_sesion(cliente)

    respuesta_error = Mock()

    respuesta_error.raise_for_status.side_effect = (
        Exception("Revocacion rechazada")
    )

    with patch(
        "app.oauth.keycloak.load_server_metadata",
        return_value=metadata
    ), patch(
        "app.requests.post",
        return_value=respuesta_error
    ):

        respuesta = cliente.post(
            "/logout",
            base_url=BASE_URL,
            data={"csrf_token": csrf}
        )

        comprobar(
            "LOG-11 Logout continua tras fallo de revocacion",
            respuesta.status_code == 302
        )

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        comprobar(
            "LOG-12 Sesion eliminada incluso ante fallo",
            "user" not in sesion
            and "tokens" not in sesion
        )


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
