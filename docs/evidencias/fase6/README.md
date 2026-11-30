# Cerberos — Fase 6: pruebas y evidencias

Fecha: 30-11-2026. Entorno: la computadora del equipo (`https://localhost:5443` para la app y
`https://localhost:8443` para Keycloak). Todas las pruebas usaron **usuarios temporales**, creados
solo para cada prueba y borrados al terminar. Los tokens aparecen redactados.

## 1. Escaneo con OWASP ZAP (antes y después)

Herramienta: OWASP ZAP 2.17.1 (versión oficial de GitHub, SHA-256 verificado), en modo automático
(`zap.sh -cmd -autorun`): spider, escaneo pasivo y escaneo activo de `https://localhost:5443`.

Se hicieron dos escaneos, cada uno antes y después de corregir:

- **Sin sesión:** lo que ve cualquiera sin iniciar sesión.
- **Con sesión:** con la cookie de un empleado temporal, para llegar a tickets, accesos y formularios
  (con su token anti-CSRF).

| Archivo | Escaneo |
|---|---|
| `zap/zap-antes.html` / `zap/zap-despues.html` | Sin sesión |
| `zap/zap-sesion-antes.html` / `zap/zap-sesion-despues.html` | Con sesión |

### Hallazgos y remediación

| ID ZAP | Riesgo | Hallazgo | Antes | Después | Remediación |
|---|---|---|---|---|---|
| 10055 | Medio | La CSP no define `form-action` (no hereda de `default-src`) | 4 | 0 | Se añadió `form-action 'self' https://localhost:8443` y `connect-src 'self'` a la CSP (`app/app.py`, `security_headers`) |
| 10035 | Bajo | Falta la cabecera HSTS | 5 | 0 | `Strict-Transport-Security: max-age=31536000; includeSubDomains` |
| 10036 | Bajo | La cabecera `Server` revela Werkzeug y la versión de Python | 5 | 0 | El servidor se identifica solo como `Cerberos` (`WSGIRequestHandler.server_version`) |
| 10044 | Bajo | La redirección de `/login` repite en el HTML la URL de Keycloak con `state` y `nonce` | 1 | 0 | Las redirecciones se envían sin cuerpo |
| 10096 | Bajo | Fecha Unix en la página (vencimiento de la sesión) | 5 | 0 | La página recibe los segundos que quedan, no la fecha absoluta (`base.html`, `static/app.js`) |

Además, como defensa adicional, se añadieron `Cross-Origin-Opener-Policy`,
`Cross-Origin-Resource-Policy` y `Permissions-Policy`.

### Hallazgos que se mantienen, con su justificación

| ID ZAP | Riesgo | Hallazgo | Justificación |
|---|---|---|---|
| 6 | Alto | Path Traversal en `POST /tickets/<id>/comentar` (parámetro `contenido`), solo en el escaneo con sesión "después" | **Falso positivo, comprobado.** El texto del comentario solo se guarda en SQLite y se muestra escapado; la app no abre archivos en ninguna parte. Se probaron cinco ataques (`../../etc/passwd`, `\comentar`, `..\..\windows\win.ini`, `/etc/passwd%00`, `file:///etc/passwd`): todos se guardaron como texto y nunca apareció el contenido de `/etc/passwd`. Evidencia: `zap/falso-positivo-path-traversal.txt`. Salió solo en este escaneo porque fue más profundo: el spider halló más rutas y el ataque activo usó los 20 minutos completos |
| 10031 | Informativo | Atributo HTML controlable por el usuario (`csrf_token` en `/pruebas`) | **Falso positivo.** El valor que ZAP ve repetido es el token CSRF, que la página siempre toma de la sesión del servidor, nunca de lo que envía el usuario |
| 10015 | Informativo | Revisar `Cache-Control` | La app ya envía `Cache-Control: no-store` en todas las respuestas; ZAP solo pide revisarlo |
| 10112 | Informativo | Respuesta de gestión de sesión identificada | Informativo: ZAP detecta la cookie de sesión, que es `Secure`, `HttpOnly` y `SameSite=Lax` |
| 10104 | Informativo | User Agent Fuzzer | Informativo: la app responde igual a distintos navegadores |

Los ataques activos (inyección SQL, XSS, inyección de comandos, CSRF, etc.) **no encontraron
vulnerabilidades**. El escaneo activo con sesión creó tickets y solicitudes de prueba; al terminar se
restauró la base de datos al respaldo de antes del escaneo.

## 2. Casos de prueba de aceptación (guía, sección 12)

| ID | Caso | Resultado | Evidencia |
|---|---|---|---|
| CP-01 | Login OIDC + TOTP | ✅ El primer login registra el TOTP (obligatorio para el auditor) y el segundo pide el código. El token trae `ROL_AUDITOR`, `aud=cerberos-api`, `azp=cli-cerberos-dev` y vida de 300 s | `cp01-cp03-cp04-tokens.txt` |
| CP-02 | Cinco contraseñas incorrectas | ✅ Al 6.º intento, incluso con la contraseña correcta, se rechaza el login. Keycloak muestra `disabled=true` por 15 min y Samba `badPwdCount=5`. Evento `USER_DISABLED_BY_TEMPORARY_LOCKOUT` | `../fase3/bloqueo-5-intentos.txt` |
| CP-03 | Access token expirado | ✅ El mismo token que antes daba 200 da **401** después de los 5 minutos | `cp01-cp03-cp04-tokens.txt` |
| CP-04 | Token con firma alterada | ✅ **401** con la firma alterada, con el rol cambiado a `ROL_ADMIN` sin volver a firmar, con `alg=none` y sin token | `cp01-cp03-cp04-tokens.txt` |
| CP-05 | Borrar un ticket | ✅ **403** para todos los roles | `app/tests/prueba_permisos.py` (`test_nadie_borra`) |
| CP-06 | Consultar un ticket ajeno | ✅ **403** sin mostrar el contenido | `prueba_permisos.py` (`TicketsAjenos`) |
| CP-07 | El auditor intenta modificar | ✅ **403** al crear, modificar o comentar, aunque el token trajera el scope | `prueba_permisos.py` (`test_auditor_solo_lee_aunque_tuviera_los_scopes`) |
| CP-08 | Un rol no admin entra a `/config` | ✅ **403** para todos menos `ROL_ADMIN` | `prueba_permisos.py` (`test_config_solo_admin`) |
| CP-09 | `redirect_uri` no registrada | ✅ Keycloak responde "Invalid parameter: redirect_uri" (400) para un dominio ajeno, `../`, `callbackX` y `http://`. No emite código | `cp09-redirect-uri.txt` |
| CP-10 | Tráfico del login con Wireshark | ✅ Ni contraseñas, ni secretos, ni tokens, ni cookies en texto plano (HTTPS y LDAPS) | `wireshark/cp10-analisis.txt` y las capturas |
| Extra | Rotación del refresh token | ✅ El segundo uso del mismo refresh token da `400 invalid_grant` | `cp01-cp03-cp04-tokens.txt` |
| Extra | «Mi cuenta» y panel de identidades | ✅ 15 de 15 comprobaciones con un empleado, un auditor y un admin reales | `identidades-mi-cuenta.txt` |

Además, las pruebas automáticas (`app/tests/prueba_permisos.py` y `prueba_consistencia.py`, 44 casos)
cubren cada rol contra cada operación y las reglas SF-01 a SF-07.
