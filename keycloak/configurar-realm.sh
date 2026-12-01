#!/bin/bash
# Deja el realm de Keycloak como exige la guía del proyecto (secciones 7.2 y 8).
# Se puede ejecutar varias veces: cada paso comprueba el estado antes de cambiarlo.
#
#   ./configurar-realm.sh
#
# Requiere el contenedor cerberos-keycloak en marcha y keycloak/.env con
# KC_BOOTSTRAP_ADMIN_USERNAME y KC_BOOTSTRAP_ADMIN_PASSWORD.
set -euo pipefail
cd "$(dirname "$0")"

REALM=proyecto-accesos
REALM_ANTERIOR=Cerberos.lab
CLIENTE=cli-cerberos-dev
# URL de la app Flask. En la laptop del desarrollador el 5000 está ocupado:
#   APP_URL=https://localhost:5443 ./configurar-realm.sh
APP_URL=${APP_URL:-https://localhost:5000}
CONTENEDOR=cerberos-keycloak
# Roles que deben usar TOTP siempre (guía 7.2 y diseño de Cerberos)
ROLES_MFA=(ROL_ADMIN ROL_AUDITOR ROL_JEFE_AREA)

set -a; . ./.env; set +a
kc() { podman exec "$CONTENEDOR" /opt/keycloak/bin/kcadm.sh "$@"; }
paso() { echo; echo "== $*"; }

kc config credentials --server http://localhost:8080 --realm master \
  --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null

# 1. Nombre del realm (guía, Fase 3)
paso "Realm $REALM"
if kc get "realms/$REALM" --fields realm >/dev/null 2>&1; then
  echo "ya existe"
else
  kc update "realms/$REALM_ANTERIOR" -s realm="$REALM" -s displayName="Cerberos - Mesa de ayuda TI"
  echo "renombrado desde $REALM_ANTERIOR"
fi

# 2. Tokens, eventos y bloqueo (guía 7.2)
paso "Rotación de refresh token, eventos y bloqueo por intentos"
kc update "realms/$REALM" \
  -s accessTokenLifespan=300 \
  -s revokeRefreshToken=true -s refreshTokenMaxReuse=0 \
  -s eventsEnabled=true -s eventsExpiration=2592000 \
  -s adminEventsEnabled=true -s adminEventsDetailsEnabled=true \
  -s bruteForceProtected=true -s failureFactor=5 -s permanentLockout=false \
  -s waitIncrementSeconds=900 -s maxFailureWaitSeconds=900 -s maxDeltaTimeSeconds=900
echo "access token 5 min; refresh token de un solo uso; eventos 30 días; bloqueo 15 min tras 5 fallos"

# 3. Cliente: solo Authorization Code + PKCE, URIs exactas sobre HTTPS
paso "Cliente $CLIENTE"
CID=$(kc get clients -r "$REALM" -q clientId="$CLIENTE" --fields id --format csv --noquotes)
kc update "clients/$CID" -r "$REALM" \
  -s standardFlowEnabled=true -s implicitFlowEnabled=false \
  -s directAccessGrantsEnabled=false -s serviceAccountsEnabled=false \
  -s "redirectUris=[\"$APP_URL/callback\"]" \
  -s "webOrigins=[\"$APP_URL\"]" \
  -s 'attributes."pkce.code.challenge.method"=S256' \
  -s "attributes.\"post.logout.redirect.uris\"=$APP_URL/"
echo "ROPC e Implicit apagados; PKCE S256; redirect_uri $APP_URL/callback"

# 4. Scopes ligados a roles (guía 8.2): Keycloak solo incluye el scope en el
#    token si el usuario tiene alguno de los roles asignados al scope.
paso "Scopes por rol"
# Los scopes de escritura de tickets van a todos los roles menos al auditor
# (SF-03: solo lee). La API limita a cada rol a sus propios tickets salvo lo
# que su cargo permite.
declare -A SCOPES=(
  ["tickets:crear"]="ROL_ADMIN ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  ["tickets:leer"]="ROL_ADMIN ROL_AUDITOR ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  ["tickets:escribir"]="ROL_ADMIN ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  ["comentarios:escribir"]="ROL_ADMIN ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  ["accesos:crear"]="ROL_EMPLEADO"
  ["accesos:leer_propios"]="ROL_EMPLEADO"
  ["accesos:leer"]="ROL_ADMIN ROL_AUDITOR ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA"
  ["accesos:aprobar"]="ROL_JEFE_AREA"
  ["accesos:escribir"]="ROL_TECNICO"
  ["auditoria:leer"]="ROL_ADMIN ROL_AUDITOR"
  ["config:admin"]="ROL_ADMIN"
  ["estadisticas:leer"]="ROL_ADMIN ROL_AUDITOR ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO"
  ["estadisticas:publicas"]="ROL_INVITADO"
  # Mi cuenta: cada uno ve y gestiona solo lo suyo
  ["cuenta:leer_propios"]="ROL_ADMIN ROL_AUDITOR ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  ["cuenta:escribir_propios"]="ROL_ADMIN ROL_AUDITOR ROL_TECNICO ROL_SUPERVISOR ROL_JEFE_AREA ROL_EMPLEADO ROL_INVITADO"
  # Panel de identidades: el auditor solo lee; acciones solo el admin
  ["identidades:leer"]="ROL_ADMIN ROL_AUDITOR"
  ["identidades:admin"]="ROL_ADMIN"
  # Alertas: el auditor avisa de algo extraño sin modificarlo (SF-03);
  # el admin y el supervisor las leen y las revisan (SF-09)
  ["alertas:crear"]="ROL_AUDITOR"
  ["alertas:leer"]="ROL_ADMIN ROL_SUPERVISOR ROL_AUDITOR"
  ["alertas:escribir"]="ROL_ADMIN ROL_SUPERVISOR"
)
for s in $(printf '%s\n' "${!SCOPES[@]}" | sort); do
  sid=$(kc get client-scopes -r "$REALM" --fields id,name --format csv --noquotes | awk -F, -v n="$s" '$2==n{print $1}')
  if [ -z "$sid" ]; then
    # Scope nuevo: se crea y se ofrece al cliente como scope opcional
    kc create client-scopes -r "$REALM" -s name="$s" -s protocol=openid-connect \
      -s 'attributes."include.in.token.scope"=true' \
      -s 'attributes."display.on.consent.screen"=false' >/dev/null
    sid=$(kc get client-scopes -r "$REALM" --fields id,name --format csv --noquotes | awk -F, -v n="$s" '$2==n{print $1}')
    kc update "clients/$CID/optional-client-scopes/$sid" -r "$REALM" >/dev/null
    echo "creado el client scope $s"
  fi
  sobran=$(kc get "client-scopes/$sid/scope-mappings/realm" -r "$REALM" --fields name --format csv --noquotes | \
    while read -r r; do [[ " ${SCOPES[$s]} " == *" $r "* ]] || echo "$r"; done)
  # Denegar por defecto: un rol que la matriz no da para este scope se quita
  for r in $sobran; do
    kc delete "client-scopes/$sid/scope-mappings/realm" -r "$REALM" \
      -b "[$(kc get "roles/$r" -r "$REALM" --fields id,name)]"
    echo "quitado $r de $s (no está en la matriz)"
  done
  ids_json=$(for r in ${SCOPES[$s]}; do kc get "roles/$r" -r "$REALM" --fields id,name; done | \
    python3 -c '
import sys,json
t=sys.stdin.read(); d=json.JSONDecoder(); i=0; out=[]
while True:
    while i<len(t) and t[i].isspace(): i+=1
    if i>=len(t): break
    o,i=d.raw_decode(t,i); out.append(o)
print(json.dumps(out))')
  kc create "client-scopes/$sid/scope-mappings/realm" -r "$REALM" -b "$ids_json" >/dev/null
  printf '%-22s %s\n' "$s" "${SCOPES[$s]}"
done

# 5. TOTP obligatorio por rol: flujo propio basado en el de navegador
#    - una rama por cada rol de ROLES_MFA: pide OTP siempre (y obliga a configurarlo)
#    - rama para el resto: pide OTP solo si el usuario ya lo configuró (recomendado)
paso "TOTP obligatorio para ${ROLES_MFA[*]}"
FLUJO=browser-cerberos
q() { python3 -c 'import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1],safe=""))' "$1"; }
ejecuciones() { kc get "authentication/flows/$(q "$1")/executions" -r "$REALM"; }
if ! kc get authentication/flows -r "$REALM" --fields alias --format csv --noquotes | grep -qx "$FLUJO"; then
  kc create authentication/flows/browser/copy -r "$REALM" -s newName="$FLUJO" >/dev/null
  # Subflujo del formulario de usuario y contraseña dentro de la copia
  FORMS=$(ejecuciones "$FLUJO" | python3 -c '
import json,sys
print([e["displayName"] for e in json.load(sys.stdin) if e["level"]==0 and e["displayName"].endswith("forms")][0])')
  # Quitar la rama de 2FA que trae la copia: se reemplaza por las de abajo
  ejecuciones "$FORMS" | python3 -c '
import json,sys
for e in json.load(sys.stdin):
    if e["level"]==0 and e.get("authenticationFlow"): print(e["id"])' | while read -r id; do
    kc delete "authentication/executions/$id" -r "$REALM"
  done
  rama() { # rama() <alias> <roles separados por espacio> <negar true|false> <también "usuario configuró OTP">
    kc create "authentication/flows/$(q "$FORMS")/executions/flow" -r "$REALM" \
      -s alias="$1" -s type=basic-flow -s provider=registration-page-form >/dev/null
    [ "$4" = si ] && kc create "authentication/flows/$(q "$1")/executions/execution" -r "$REALM" -s provider=conditional-user-configured >/dev/null
    for r in $2; do kc create "authentication/flows/$(q "$1")/executions/execution" -r "$REALM" -s provider=conditional-user-role >/dev/null; done
    kc create "authentication/flows/$(q "$1")/executions/execution" -r "$REALM" -s provider=auth-otp-form >/dev/null
    # Requisitos y configuración de las condiciones de rol, en orden
    local roles=($2) i=0
    ejecuciones "$1" | python3 -c '
import json,sys
for e in json.load(sys.stdin): print(e["id"], e.get("providerId"))' | while read -r id prov; do
      kc update "authentication/flows/$(q "$1")/executions" -r "$REALM" -b "{\"id\":\"$id\",\"requirement\":\"REQUIRED\"}"
      if [ "$prov" = conditional-user-role ]; then
        kc create "authentication/executions/$id/config" -r "$REALM" -s alias="$1 - ${roles[$i]}" \
          -s "config.condUserRole=${roles[$i]}" -s "config.negate=$3" >/dev/null
        i=$((i+1))
      fi
    done
    local rid; rid=$(ejecuciones "$FORMS" | python3 -c '
import json,sys
print([e["id"] for e in json.load(sys.stdin) if e["displayName"]==sys.argv[1]][0])' "$1")
    kc update "authentication/flows/$(q "$FORMS")/executions" -r "$REALM" -b "{\"id\":\"$rid\",\"requirement\":\"CONDITIONAL\"}"
  }
  for r in "${ROLES_MFA[@]}"; do rama "OTP obligatorio $r" "$r" false no; done
  rama "OTP si esta configurado" "${ROLES_MFA[*]}" true si
  # El formulario de usuario y contraseña debe ir primero: las condiciones de rol
  # necesitan saber quién es el usuario.
  for _ in 1 2 3 4 5 6; do
    primero=$(ejecuciones "$FORMS" | python3 -c '
import json,sys
e=[x for x in json.load(sys.stdin) if x["level"]==0]
print("ok" if e[0].get("providerId")=="auth-username-password-form" else [x["id"] for x in e if x.get("providerId")=="auth-username-password-form"][0])')
    [ "$primero" = ok ] && break
    kc create "authentication/executions/$primero/raise-priority" -r "$REALM" >/dev/null
  done
fi
kc update "realms/$REALM" -s browserFlow="$FLUJO"
kc update "authentication/required-actions/CONFIGURE_TOTP" -r "$REALM" -s enabled=true
echo "flujo de navegador: $FLUJO"

# 6. El directorio es la única fuente de usuarios: no debe haber usuarios locales
paso "Usuarios locales (sin federación)"
kc get users -r "$REALM" -q max=500 | python3 -c '
import json,sys
for u in json.load(sys.stdin):
    # Las cuentas de servicio de los clientes no son personas: se conservan
    if not u.get("federationLink") and not u.get("serviceAccountClientId"):
        print(u["id"], u["username"])' | while read -r id u; do
  kc delete "users/$id" -r "$REALM"; echo "eliminado usuario local: $u"
done

# 7. Cuenta de servicio para «Mi cuenta» y el panel de identidades de la app.
#    Solo client credentials; ningún usuario inicia sesión con este cliente.
#    Roles mínimos: ver usuarios, ver eventos y gestionar usuarios (desbloquear
#    cuentas y pedir un TOTP nuevo). La API de Cerberos limita qué acciones
#    usa y quién puede pedirlas (scopes identidades:* y SF-07).
GESTION=cli-cerberosgestion-dev
paso "Cuenta de servicio $GESTION"
GID=$(kc get clients -r "$REALM" -q clientId="$GESTION" --fields id --format csv --noquotes)
if [ -z "$GID" ]; then
  kc create clients -r "$REALM" -s clientId="$GESTION" -s enabled=true -s publicClient=false \
    -s serviceAccountsEnabled=true -s standardFlowEnabled=false -s implicitFlowEnabled=false \
    -s directAccessGrantsEnabled=false -s 'description=Cuenta de servicio de la app Cerberos (Mi cuenta y panel de identidades)' >/dev/null
  GID=$(kc get clients -r "$REALM" -q clientId="$GESTION" --fields id --format csv --noquotes)
  echo "creado el cliente $GESTION"
fi
SA=$(kc get "clients/$GID/service-account-user" -r "$REALM" --fields username --format csv --noquotes)
kc add-roles -r "$REALM" --uusername "$SA" --cclientid realm-management \
  --rolename view-users --rolename view-events --rolename manage-users
# Keycloak 26.8+ exige que el token traiga la audiencia de la API de
# administración, que agrega el client scope kc-admin-api
SID_ADMIN_API=$(kc get client-scopes -r "$REALM" --fields id,name --format csv --noquotes | awk -F, '$2=="kc-admin-api"{print $1}')
[ -n "$SID_ADMIN_API" ] && kc update "clients/$GID/default-client-scopes/$SID_ADMIN_API" -r "$REALM"
echo "roles de $SA: view-users, view-events, manage-users (realm-management)"
echo "El secreto va en app/.env como KEYCLOAK_GESTION_SECRET:"
echo "  kcadm.sh get clients/$GID/client-secret -r $REALM"

paso "Listo"
