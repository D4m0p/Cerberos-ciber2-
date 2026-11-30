# Cerberos

Mesa de ayuda de TI con solicitud de accesos. Proyecto final de Ciberseguridad II (UTP):
identificación, autenticación con OpenID Connect y autorización por roles sobre un directorio.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Diseño y nomenclatura (E1) | Hecha: `docs/E1-Diseno-Cerberos.docx`, secciones 1 a 3 |
| 2 | Directorio Samba AD DC | Hecha: `directorio/`, `docs/evidencias/fase2/` y sección 4 del documento |
| 3 | Keycloak (IdP) | Hecha: `keycloak/` (realm `proyecto-accesos`, federación LDAPS, TOTP por rol) |
| 4 | Login OIDC en la aplicación | Hecha: `app/` (Authorization Code + PKCE, HTTPS, logout con revocación) |
| 5 | Autorización en la API | Hecha: `app/api.py` (JWKS, scopes por rol, propiedad, auditoría) |
| 6 | Pruebas y evidencias | Pendiente |
| 7 | Informe y sustentación | Pendiente |

## Estructura

```
directorio/                    Samba AD DC en contenedor: imagen, compose, datos y scripts
  datos/                       ous.csv, grupos.csv y usuarios.csv (lo que se carga en el dominio)
keycloak/                      Keycloak en contenedor y configuración del realm
  configurar-realm.sh          Deja el realm como exige la guía (se puede correr varias veces)
app/                           Aplicación Flask: login OIDC (Fase 4) y API protegida (Fase 5)
  app.py                       Login, callback, sesión, logout, panel TI y página de pruebas
  api.py                       Endpoints de tickets, solicitudes de acceso, auditoría y estadísticas
  authorization.py             Validación del access token (JWKS, iss, aud, exp, typ, azp)
  database.py                  Esquema SQLite (tickets, solicitudes, comentarios, usuarios, auditoría)
docs/
  E1-Diseno-Cerberos.docx      Informe del proyecto (diseño y Fase 2)
  arquitectura.drawio / .png   Diagrama de arquitectura
  evidencias/fase2/            Salida de cada prueba del directorio (texto)
  evidencias/fase2/capturas/   Capturas de las pruebas (las figuras del informe)
  evidencias/fase5/            Matriz de autorización y validaciones de la API
```

## Documento del proyecto

`docs/E1-Diseno-Cerberos.docx` es el informe. Lo editamos a mano en Word, así que la versión
del repositorio es una copia del documento de trabajo del equipo.

El diagrama editable es `docs/arquitectura.drawio` (abrir con draw.io).

## Directorio (Fase 2)

Requisitos: Podman, podman-compose y el paquete `ldap-utils` (para `ldapsearch`).

```bash
cd directorio
cp .env.example .env            # y coloque contraseñas reales de 12 caracteres o más
podman compose --env-file .env up -d --build
./politica.sh                   # 12 caracteres, historial de 5, bloqueo tras 5 intentos
./cargar-directorio.sh          # OU, grupos GRP_*, usuarios y cuenta de servicio
./verificar.sh                  # pruebas; genera docs/evidencias/fase2/
```

### Dominio

| Elemento | Valor |
|---|---|
| Dominio | `cerberos.lab` (realm `CERBEROS.LAB`, NetBIOS `CERBEROS`) |
| Controlador | `dc1.cerberos.lab`, contenedor `cerberos-dc1` |
| Versión | Samba 4.19.5 sobre Ubuntu 24.04 |
| Acceso | Solo LDAPS, publicado en `127.0.0.1:1636`. El 389 (LDAP sin cifrar) no sale del contenedor |
| Red interna | `cerberos-net`; Keycloak usará `ldaps://dc1.cerberos.lab:636` |

### Qué hay en el directorio

Todo cuelga de `OU=CERBEROS,DC=cerberos,DC=lab`.

| OU | Grupo | Rol | Usuario |
|---|---|---|---|
| TI | `GRP_TI_ADMIN` | `ROL_ADMIN` | navarro.iliana |
| TI | `GRP_TI_TECNICO` | `ROL_TECNICO` | sanchez.andrea, ramos.luis |
| TI | `GRP_TI_SUPERVISOR` | `ROL_SUPERVISOR` | licona.hanna |
| RRHH | `GRP_RRHH_JEFE_AREA` | `ROL_JEFE_AREA` | moreno.david |
| RRHH | `GRP_RRHH_EMPLEADO` | `ROL_EMPLEADO` | hernandez.isnayana |
| FIN | `GRP_FIN_JEFE_AREA` | `ROL_JEFE_AREA` | rodriguez.carlos |
| FIN | `GRP_FIN_EMPLEADO` | `ROL_EMPLEADO` | gonzalez.maria |
| AUD | `GRP_AUD_AUDITOR` | `ROL_AUDITOR` | elizondro.erick |
| GEN | `GRP_GEN_INVITADO` | `ROL_INVITADO` | diaz.jorge |
| SERVICIOS | — | — | `svc-cerberos-ldap` (cuenta de servicio) |

- Cada usuario tiene `department` con el código del área (se usará para el claim `area`),
  `title` con el cargo y `mail` con `usuario@cerberos.lab`.
- La descripción de cada grupo dice a qué rol se mapea en Keycloak.
- `svc-cerberos-ldap` es la cuenta con la que Keycloak lee el directorio. No tiene grupos
  de rol y su contraseña no vence.

### Política de contraseñas

| Requisito (guía 7.2) | Configuración | Prueba |
|---|---|---|
| Mínimo 12 caracteres | `min-pwd-length = 12` | Una de 11 se rechaza: `05-longitud-minima.txt` |
| No reutilizar las últimas 5 | `history-length = 5` | Volver a una anterior se rechaza: `06-historial.txt` |
| Bloqueo tras 5 intentos | `account-lockout-threshold = 5`, 15 min | Al sexto intento, cuenta bloqueada (`data 775`): `07-bloqueo-por-intentos.txt` |
| Sin reglas de composición | `complexity = off` | NIST SP 800-63B-4 |
| Sin vencimiento forzado | `max-pwd-age = 0` | NIST SP 800-63B-4 |

Las pruebas usan un usuario temporal (`prueba.politica`) que cambia su propia contraseña por
LDAPS con `unicodePwd`; al terminar, `verificar.sh` lo borra. Ninguna contraseña queda en las
evidencias.

### Secretos

- `directorio/.env`: contraseña del administrador del dominio y de la cuenta de servicio.
  No se sube; en el repositorio solo está `.env.example`.
- `directorio/secretos/usuarios.txt`: contraseñas iniciales de los usuarios (24 caracteres
  aleatorios, permisos 600). Tampoco se sube. El equipo las restableció después a una
  contraseña de prueba común, que está en la guía interna de la VM.

### Samba sin root

El contenedor corre sin root y eso dio dos problemas al aprovisionar el dominio:

1. El rango de idmap de Samba empieza en 3 000 000 y dentro del contenedor solo hay 65 536
   identificadores. La imagen lo baja a 30 000–60 000 (`Containerfile`).
2. No se pueden guardar las ACL en los atributos `security.*`. Se guardan en `user.NTACL`
   con la opción `acl_xattr:security_acl_name` (`entrypoint.sh`).

`samba-tool user password` no funciona dentro del contenedor; por eso las pruebas de la
política cambian la contraseña por LDAPS.

Consulta de ejemplo:

```bash
LDAPTLS_REQCERT=never ldapsearch -H ldaps://127.0.0.1:1636 \
  -D "svc-cerberos-ldap@cerberos.lab" -W \
  -b "OU=CERBEROS,DC=cerberos,DC=lab" "(objectClass=group)" cn member
```

`LDAPTLS_REQCERT=never` es solo porque el certificado de Samba es autofirmado; en la Fase 3
Keycloak lo va a validar con un truststore.

## Keycloak (Fase 3)

```bash
cd keycloak
cp .env.example .env            # usuario y contraseña del administrador de Keycloak
podman compose up -d
./configurar-realm.sh           # en la VM; en otra máquina: APP_URL=https://localhost:5443 ./configurar-realm.sh
```

Keycloak publica solo HTTPS en `127.0.0.1:8443`. El HTTP 8080 queda dentro del contenedor.

| Requisito (guía 7.2 y 8) | Cómo queda |
|---|---|
| Realm | `proyecto-accesos` |
| Federación | `ldaps://dc1.cerberos.lab:636` con `svc-cerberos-ldap`, solo lectura; el directorio es la única fuente de usuarios |
| Grupo → rol | Mapper de grupos: `GRP_<ÁREA>_<ROL>` → `ROL_<NOMBRE>` |
| Cliente | `cli-cerberos-dev`, confidencial; solo Authorization Code + PKCE S256; Implicit y ROPC apagados |
| redirect_uri | Exacta: `https://localhost:5000/callback` |
| Tokens | Access token de 5 min; refresh token de un solo uso (rotación) |
| TOTP | Obligatorio para `ROL_ADMIN`, `ROL_AUDITOR` y `ROL_JEFE_AREA` (flujo `browser-cerberos`); opcional para el resto |
| Scopes | Cada scope está ligado a los roles que lo necesitan: Keycloak no lo entrega a otro rol |
| Bloqueo | 5 intentos fallidos → 15 min (además de la política del directorio) |
| Eventos | Eventos de login y de administración guardados 30 días |

## Aplicación y API (Fases 4 y 5)

```bash
cd app
cp .env.example .env            # secreto del cliente, rutas de certificados y APP_BASE_URL
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py         # https://localhost:5000
```

En la VM la aplicación corre como servicio (`systemctl --user status cerberos-app`) y arranca
sola junto con los contenedores.

- **Login:** Authorization Code + PKCE (S256), `state` y `nonce`; el ID token se valida
  (firma, `iss`, `aud`, `azp`, `exp`, `nonce`) y la sesión queda en el servidor con cookie
  `Secure`, `HttpOnly` y `SameSite=Lax`. Logout por POST con CSRF: revoca el refresh token y
  cierra la sesión en Keycloak.
- **API (`/api/...`):** cada petición exige `Authorization: Bearer`; se valida firma (JWKS,
  solo RS256), `iss`, `aud` (`cerberos-api`), `exp`, `nbf`, `typ` y `azp`. Cada endpoint
  comprueba rol y scope y deniega por defecto. El empleado solo ve y modifica lo suyo; quien
  pide no aprueba, el jefe solo aprueba su área y quien aprueba no ejecuta.
- **Auditoría:** las operaciones correctas y **todos los intentos denegados (401/403)** se
  guardan en la tabla `auditoria`, que solo leen `ROL_ADMIN` y `ROL_AUDITOR`.
- **Página de pruebas:** desde el panel, «Probar permisos de la API» llama a la API con el
  token del usuario y muestra qué le permite y qué le niega su rol.

| Rol | Ver tickets | Crear ticket | Ver solicitudes | Crear solicitud | Auditoría | Estadísticas |
|---|---|---|---|---|---|---|
| ROL_EMPLEADO | propios | sí | propias | sí | no | propias |
| ROL_TECNICO | asignados y propios | sí | todas | no | no | globales |
| ROL_SUPERVISOR | todos (los asigna) | sí | todas | no | no | globales |
| ROL_JEFE_AREA | su área y propios | sí | su área | no | no | su área |
| ROL_AUDITOR | todos (solo lectura) | no | todas | no | sí | globales |
| ROL_ADMIN | todos (los asigna) | sí | todas | no | sí | globales |
| ROL_INVITADO | propios | sí | no | no | no | agregadas |

Todos pueden reportar una falla menos el auditor, que solo lee (SF-03), y eligen el tipo de
falla. Supervisor y admin asignan, priorizan y cambian el estado. Nadie atiende su propio ticket
(SF-05): por eso hay dos técnicos. Un ticket cerrado es definitivo (SF-08).

La matriz completa, con aprobación, ejecución y comentarios, está en
`docs/evidencias/fase5/matriz-autorizacion.md`.

### Mi cuenta y panel de identidades

- **Mi cuenta** (todos los roles): rol, área, si el TOTP está activo, sesiones abiertas y actividad
  reciente. Permite registrar de nuevo el TOTP (lo abre Keycloak con `kc_action=CONFIGURE_TOTP`) y
  cerrar las otras sesiones propias.
- **Identidades** (`ROL_ADMIN` y `ROL_AUDITOR`): personas del directorio con su grupo y rol, TOTP
  pendiente, cuentas bloqueadas e inicios de sesión recientes. Solo el admin puede desbloquear una
  cuenta o pedir un TOTP nuevo, y nunca sobre la suya (SF-07).
- La app nunca recibe contraseñas: consulta Keycloak con la cuenta de servicio
  `cli-cerberosgestion-dev` (client credentials; `view-users`, `view-events`, `manage-users` y el scope
  `kc-admin-api` que exige Keycloak 26.8). Su secreto va en `app/.env` como `KEYCLOAK_GESTION_SECRET`.

### Pruebas automáticas

```bash
cd app
.venv/bin/python -m unittest tests.prueba_permisos tests.prueba_consistencia -v
```

- `prueba_permisos`: cada rol contra cada operación de la API, incluidas SF-01 a SF-06, sobre
  una base de datos temporal (no toca `cerberos.db` ni necesita Keycloak).
- `prueba_consistencia`: falla si la API, `configurar-realm.sh`, `.env.example`, la matriz o el
  directorio dejan de coincidir, o si un nombre no sigue la nomenclatura de la guía.

Correrlas antes de cada commit.

## Pruebas de seguridad (Fase 6)

`docs/evidencias/fase6/README.md`: escaneo OWASP ZAP antes y después (sin sesión y con sesión), los
hallazgos corregidos y los falsos positivos justificados, los casos CP-01 a CP-10 y el análisis de las
capturas de Wireshark.
