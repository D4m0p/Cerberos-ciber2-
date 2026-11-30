#!/bin/bash
# Lleva una instalación existente de Cerberos (por ejemplo la VM) al estado de main:
# código nuevo, nombres según la guía, segundo técnico y ajustes de Samba/Keycloak.
# Se puede ejecutar varias veces: cada paso comprueba antes de cambiar.
#
#   ./actualizar-vm.sh [carpeta]        (por defecto ~/Cerberos-ciber2--main)
#
# No borra nada: antes de empezar copia .env, secretos y base de datos a
# ~/respaldos_cerberos/antes-de-actualizar-<fecha>/.
set -euo pipefail

DIR="${1:-$HOME/Cerberos-ciber2--main}"
[ -d "$DIR/app" ] || { [ -d "$HOME/cerberos/app" ] && DIR="$HOME/cerberos"; }
[ -d "$DIR/app" ] || { echo "No encuentro la carpeta de Cerberos ($DIR)"; exit 1; }
cd "$DIR"
REPO="https://github.com/D4m0p/Cerberos-ciber2-"
REALM=proyecto-accesos
paso() { echo; echo "== $*"; }

paso "1. Respaldo"
RESP="$HOME/respaldos_cerberos/antes-de-actualizar-$(date +%F-%H%M)"
mkdir -p "$RESP"
for f in app/.env keycloak/.env directorio/.env app/cerberos.db directorio/secretos; do
  [ -e "$f" ] && cp -a "$f" "$RESP/$(echo "$f" | tr / _)"
done
echo "copiado en $RESP"

paso "2. Código"
if [ -d .git ]; then
  git pull --ff-only
else
  TMP=$(mktemp -d)
  python3 -c "import urllib.request,sys; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])" \
    "$REPO/archive/refs/heads/main.tar.gz" "$TMP/main.tar.gz"
  tar -xzf "$TMP/main.tar.gz" -C "$TMP"
  # El archivo de GitHub no trae .env, secretos ni la base de datos: no se pisan
  cp -a "$TMP"/Cerberos-ciber2--main/. "$DIR"/
  rm -rf "$TMP"
  echo "código actualizado desde $REPO (main)"
fi
chmod +x keycloak/configurar-realm.sh directorio/cargar-directorio.sh actualizar-vm.sh 2>/dev/null || true

paso "3. app/.env: cliente y scopes nuevos"
NUEVO_SCOPE=$(grep '^OIDC_SCOPE=' app/.env.example)
sed -i 's/^KEYCLOAK_CLIENT_ID=.*/KEYCLOAK_CLIENT_ID=cli-cerberos-dev/' app/.env
grep -q '^OIDC_SCOPE=' app/.env && sed -i "s|^OIDC_SCOPE=.*|$NUEVO_SCOPE|" app/.env || echo "$NUEVO_SCOPE" >> app/.env
grep -E '^(KEYCLOAK_CLIENT_ID|OIDC_SCOPE)=' app/.env

paso "4. Keycloak: renombrar cliente y scopes"
set -a; . keycloak/.env; . directorio/.env; set +a
kc() { podman exec -i cerberos-keycloak /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master \
  --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null
sid() { kc get client-scopes -r $REALM --fields id,name --format csv --noquotes | awk -F, -v n="$1" '$2==n{print $1}'; }
CID=$(kc get clients -r $REALM -q clientId=cli-mesa-it-dev --fields id --format csv --noquotes)
if [ -n "$CID" ]; then kc update "clients/$CID" -r $REALM -s clientId=cli-cerberos-dev; echo "cli-mesa-it-dev -> cli-cerberos-dev"
else echo "cliente ya renombrado"; fi
for par in tickets:actualizar=tickets:escribir tickets:comentar=comentarios:escribir; do
  viejo=${par%%=*}; nuevo=${par#*=}; id=$(sid "$viejo")
  if [ -n "$id" ] && [ -z "$(sid "$nuevo")" ]; then kc update "client-scopes/$id" -r $REALM -s name="$nuevo"; echo "$viejo -> $nuevo"
  else echo "$nuevo ya existe"; fi
done

paso "5. Keycloak: scopes por rol (configurar-realm.sh)"
APP_URL=$(grep '^APP_BASE_URL=' app/.env | cut -d= -f2- | tr -d '"' | sed 's:/*$::')
APP_URL="${APP_URL:-https://localhost:5000}" ./keycloak/configurar-realm.sh
# El invitado pasa de estadisticas:leer a estadisticas:publicas
INV=$(kc get roles/ROL_INVITADO -r $REALM --fields id,name)
kc delete "client-scopes/$(sid estadisticas:leer)/scope-mappings/realm" -r $REALM -b "[$INV]" 2>/dev/null || true

paso "6. Samba: cuenta de servicio svc-cerberos-ldap (máx. 20 caracteres)"
st() { podman exec cerberos-dc1 samba-tool "$@"; }
if st user show svc-cerberos-ldapbind >/dev/null 2>&1; then
  st user rename svc-cerberos-ldapbind --samaccountname=svc-cerberos-ldap \
    --upn=svc-cerberos-ldap@cerberos.lab --force-new-cn=svc-cerberos-ldap
else echo "ya se llama svc-cerberos-ldap"; fi
LID=$(kc get components -r $REALM -q providerId=ldap --fields id --format csv --noquotes | head -1)
# Keycloak exige volver a dar la contraseña cuando cambia el Bind DN
kc get "components/$LID" -r $REALM | python3 -c '
import json, os, sys
c = json.load(sys.stdin)
c["config"]["bindDn"] = ["CN=svc-cerberos-ldap,OU=SERVICIOS,OU=CERBEROS,DC=cerberos,DC=lab"]
c["config"]["bindCredential"] = [os.environ["SVC_LDAP_PASSWORD"]]
print(json.dumps(c))' | kc update "components/$LID" -r $REALM -f -
echo "Keycloak lee el directorio con svc-cerberos-ldap"
kc create "user-storage/$LID/sync?action=triggerFullSync" -r $REALM -o | grep status

paso "7. Directorio: segundo técnico y contraseñas que no vencen"
./directorio/cargar-directorio.sh | grep -v "ya existe"
tail -n +2 directorio/datos/usuarios.csv | cut -d, -f1 | while read -r u; do
  st user setexpiry "$u" --noexpiry >/dev/null </dev/null
done
kc create "user-storage/$LID/sync?action=triggerFullSync" -r $REALM -o | grep status

paso "8. TOTP pendiente de jefes de área, admin y auditor"
for u in $(tail -n +2 directorio/datos/usuarios.csv | awk -F, '$6 ~ /ADMIN|AUDITOR|JEFE_AREA/ {print $1}'); do
  id=$(kc get users -r $REALM -q username="$u" -q exact=true --fields id --format csv --noquotes)
  [ -z "$id" ] && continue
  if ! kc get "users/$id/credentials" -r $REALM --fields type --format csv --noquotes | grep -q otp; then
    kc update "users/$id" -r $REALM -s 'requiredActions=["CONFIGURE_TOTP"]'; echo "$u deberá configurar TOTP al entrar"
  fi
done

paso "9. Técnicos disponibles para asignar tickets"
for u in $(tail -n +2 directorio/datos/usuarios.csv | awk -F, '$6 ~ /GRP_TI_TECNICO/ {print $1}'); do
  id=$(kc get users -r $REALM -q username="$u" -q exact=true --fields id --format csv --noquotes)
  python3 - "$id" "$u" <<'EOF'
import sqlite3, sys
db = sqlite3.connect("app/cerberos.db")
db.execute("INSERT INTO usuarios (sub, usuario, roles, area, ultimo_acceso) VALUES (?,?,?,?,NULL) "
           "ON CONFLICT(sub) DO NOTHING", (sys.argv[1], sys.argv[2], "ROL_TECNICO", "TI"))
db.commit()
print("técnico registrado:", sys.argv[2])
EOF
done

paso "10. Pruebas y reinicio de la aplicación"
(cd app && .venv/bin/python -m unittest tests.prueba_permisos tests.prueba_consistencia 2>&1 | tail -1)
if systemctl --user list-unit-files cerberos-app.service >/dev/null 2>&1; then
  systemctl --user restart cerberos-app && echo "servicio cerberos-app reiniciado"
else
  echo "Reinicie la aplicación a mano (cd app && .venv/bin/python app.py)"
fi

echo
echo "Listo. Cierre sesión en Cerberos y vuelva a entrar: el cliente cambió de nombre."
