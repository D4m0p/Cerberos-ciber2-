import sys
import time
import secrets

from pathlib import Path

# Permitir importar app.py desde la carpeta principal
sys.path.insert(
    0,
    str(Path(__file__).resolve().parent.parent)
)

from app import app


BASE_URL = "https://localhost:5000"

resultados = []


def comprobar(nombre, condicion):

    resultados.append(condicion)

    estado = "PASS" if condicion else "FAIL"

    print(f"{nombre}: {estado}")


print("=== PRUEBAS DE SESIONES Y CSRF ===")
print()


with app.test_client() as cliente:

    # Crear una sesion ficticia para pruebas

    csrf = secrets.token_urlsafe(32)

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        sesion["user"] = {
            "sub": "usuario-ficticio",
            "username": "usuario.prueba",
            "name": "Usuario de prueba",
            "email": "prueba@cerberos.lab",
            "area": "TI",
            "roles": ["ROL_USUARIO"]
        }

        sesion["csrf_token"] = csrf

        sesion["session_until"] = time.time() + 1800

        sesion.permanent = True


    # PRUEBA 1: Sesion vigente

    respuesta = cliente.get(
        "/dashboard",
        base_url=BASE_URL
    )

    comprobar(
        "SES-01 Sesion vigente",
        respuesta.status_code == 200
    )


    # PRUEBA 2: Logout sin token CSRF

    respuesta = cliente.post(
        "/logout",
        base_url=BASE_URL
    )

    comprobar(
        "SES-02 Logout sin CSRF",
        respuesta.status_code == 403
    )


    # PRUEBA 3: Logout con CSRF incorrecto

    respuesta = cliente.post(
        "/logout",
        base_url=BASE_URL,
        data={
            "csrf_token": "token-incorrecto"
        }
    )

    comprobar(
        "SES-03 Logout con CSRF incorrecto",
        respuesta.status_code == 403
    )


    # PRUEBA 4: Comprobar sesion con CSRF incorrecto

    respuesta = cliente.post(
        "/session/check",
        base_url=BASE_URL,
        data={
            "csrf_token": "token-incorrecto"
        }
    )

    comprobar(
        "SES-04 Comprobacion con CSRF incorrecto",
        respuesta.status_code == 403
    )


    # PRUEBA 5: Verificar atributos de la cookie

    cookie = cliente.get_cookie(
        "cerberos_session",
        domain="localhost"
    )

    comprobar(
        "SES-05 Cookie Secure",
        cookie is not None and cookie.secure
    )

    comprobar(
        "SES-06 Cookie HttpOnly",
        cookie is not None and cookie.http_only
    )

    comprobar(
        "SES-07 Cookie SameSite Lax",
        cookie is not None
        and cookie.same_site == "Lax"
    )


    # PRUEBA 8: Simular una sesion expirada

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        sesion["session_until"] = time.time() - 60


    respuesta = cliente.get(
        "/dashboard",
        base_url=BASE_URL
    )

    comprobar(
        "SES-08 Sesion expirada rechazada",
        respuesta.status_code == 302
        and respuesta.headers.get("Location") == "/login"
    )


    # PRUEBA 9: Verificar eliminacion de sesion

    with cliente.session_transaction(
        base_url=BASE_URL
    ) as sesion:

        comprobar(
            "SES-09 Identidad eliminada tras expirar",
            "user" not in sesion
        )

        sesion.clear()


print()
print("Pruebas superadas:", sum(resultados))
print("Total de pruebas:", len(resultados))

if all(resultados):

    print("TODAS LAS PRUEBAS SUPERADAS")

else:

    print("EXISTEN PRUEBAS PENDIENTES")
    raise SystemExit(1)

print("=== PRUEBAS FINALIZADAS ===")
