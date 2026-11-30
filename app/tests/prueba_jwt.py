import time
import secrets

from joserfc import jwt
from joserfc.jwk import RSAKey, KeySet
from authlib.oidc.core import CodeIDToken


# ==========================================
# 1. CONFIGURACION DEL ENTORNO DE PRUEBA
# ==========================================

ISSUER = "https://localhost:8443/realms/Cerberos.lab"
CLIENT_ID = "cli-cerberos-dev"
NONCE = secrets.token_urlsafe(32)

ahora = int(time.time())


# ==========================================
# 2. GENERAR CLAVES RSA TEMPORALES
# ==========================================

clave_privada = RSAKey.generate_key(
    2048,
    parameters={"kid": "clave-prueba"},
    private=True
)

jwks = KeySet.import_key_set({
    "keys": [
        clave_privada.as_dict(private=False)
    ]
})

# Segunda clave para simular una firma incorrecta

clave_incorrecta = RSAKey.generate_key(
    2048,
    parameters={"kid": "clave-prueba"},
    private=True
)


# ==========================================
# 3. DEFINIR CLAIMS VALIDOS DE PRUEBA
# ==========================================

claims_validos = {
    "iss": ISSUER,
    "sub": "usuario-ficticio",
    "aud": CLIENT_ID,
    "iat": ahora,
    "exp": ahora + 300,
    "nonce": NONCE
}


# ==========================================
# 4. GENERAR TOKEN JWT FICTICIO
# ==========================================

def generar_token(claims, clave):

    return jwt.encode(
        {
            "alg": "RS256",
            "kid": "clave-prueba"
        },
        claims,
        clave
    )


# ==========================================
# 5. VALIDAR FIRMA Y CLAIMS
# ==========================================

def validar_token(token):

    # Validar firma usando el JWKS de prueba.
    # Aceptar exclusivamente RS256.

    resultado = jwt.decode(
        token,
        jwks,
        algorithms=["RS256"]
    )

    # Validar los claims mediante Authlib.

    claims = CodeIDToken(
        resultado.claims,
        resultado.header,
        options={
            "iss": {
                "essential": True,
                "value": ISSUER
            },
            "aud": {
                "essential": True
            },
            "exp": {
                "essential": True
            },
            "nonce": {
                "essential": True
            }
        },
        params={
            "client_id": CLIENT_ID,
            "nonce": NONCE
        }
    )

    claims.validate(leeway=0)

    return True


# ==========================================
# 6. EJECUTAR CASOS DE PRUEBA
# ==========================================

def ejecutar_prueba(nombre, token, esperado):

    try:
        resultado = validar_token(token)
        detalle = "Token aceptado"

    except Exception as error:
        resultado = False
        detalle = type(error).__name__

    correcta = resultado == esperado

    estado = "PASS" if correcta else "FAIL"

    print(f"{nombre}: {estado}")
    print(f"  Resultado: {detalle}")

    return correcta


print("=== PRUEBAS DE VALIDACION JWT ===")
print()

resultados = []


# Prueba 1: token completamente valido

resultados.append(ejecutar_prueba(
    "JWT-01 Token valido",
    generar_token(claims_validos, clave_privada),
    True
))


# Prueba 2: firma incorrecta

resultados.append(ejecutar_prueba(
    "JWT-02 Firma incorrecta",
    generar_token(claims_validos, clave_incorrecta),
    False
))


# Prueba 3: emisor incorrecto

claims = claims_validos.copy()
claims["iss"] = "https://emisor-invalido.example"

resultados.append(ejecutar_prueba(
    "JWT-03 Issuer incorrecto",
    generar_token(claims, clave_privada),
    False
))


# Prueba 4: audiencia incorrecta

claims = claims_validos.copy()
claims["aud"] = "cliente-incorrecto"

resultados.append(ejecutar_prueba(
    "JWT-04 Audiencia incorrecta",
    generar_token(claims, clave_privada),
    False
))


# Prueba 5: token expirado

claims = claims_validos.copy()
claims["iat"] = ahora - 600
claims["exp"] = ahora - 60

resultados.append(ejecutar_prueba(
    "JWT-05 Token expirado",
    generar_token(claims, clave_privada),
    False
))


# Prueba 6: nonce incorrecto

claims = claims_validos.copy()
claims["nonce"] = "nonce-incorrecto"

resultados.append(ejecutar_prueba(
    "JWT-06 Nonce incorrecto",
    generar_token(claims, clave_privada),
    False
))


# ==========================================
# 7. MOSTRAR RESULTADOS FINALES
# ==========================================

print()
print("Pruebas superadas:", sum(resultados))
print("Total de pruebas:", len(resultados))

if all(resultados):
    print("TODAS LAS PRUEBAS SUPERADAS")
else:
    print("EXISTEN PRUEBAS PENDIENTES DE CORRECCION")
    raise SystemExit(1)

print("=== PRUEBAS FINALIZADAS ===")
