#!/bin/bash
# Cuentas de demostración: una por rol, para que alguien ajeno al grupo
# recorra el flujo completo de Cerberos cambiando de cuenta.
#
# Son cuentas separadas a propósito: un solo usuario con todos los roles
# podría pedir, aprobar y otorgar su propio acceso, y eso es justo lo que
# prohíben SF-01, SF-02 y SF-06.
#
#   ./demo.sh activar      habilita las cuentas, les pone una contraseña nueva
#                          (la misma para todas) y borra su TOTP y sus bloqueos
#                          en Keycloak para que el próximo visitante empiece limpio
#   ./demo.sh desactivar   las deshabilita (después de la presentación)
#   ./demo.sh estado
#
# La contraseña queda en secretos/demo.txt (no se sube al repositorio).
set -euo pipefail
cd "$(dirname "$0")"
DC="${DC_CONTAINER:-cerberos-dc1}"
KC_CONTENEDOR=cerberos-keycloak
REALM=proyecto-accesos
USUARIOS=(demo.estudiante demo.jefe demo.tecnico demo.supervisor demo.admin demo.auditor demo.invitado)
st() { podman exec "$DC" samba-tool "$@"; }
kc() { podman exec "$KC_CONTENEDOR" /opt/keycloak/bin/kcadm.sh "$@"; }

limpiar_keycloak() {
    # Credenciales del administrador de Keycloak (no se muestran)
    set -a; . ../keycloak/.env; set +a
    kc config credentials --server http://localhost:8080 --realm master \
        --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null
    for u in "${USUARIOS[@]}"; do
        id=$(kc get users -r "$REALM" -q "username=$u" -q exact=true --fields id --format csv --noquotes || true)
        [ -n "$id" ] || continue            # aún no ha entrado nunca: nada que limpiar
        for cred in $(kc get "users/$id/credentials" -r "$REALM" --fields id,type --format csv --noquotes | awk -F, '$2=="otp"{print $1}'); do
            kc delete "users/$id/credentials/$cred" -r "$REALM"
        done
        kc delete "attack-detection/brute-force/users/$id" -r "$REALM" >/dev/null 2>&1 || true
        kc delete "users/$id/sessions" -r "$REALM" >/dev/null 2>&1 || true
    done
    echo "TOTP, bloqueos y sesiones de las cuentas demo borrados en Keycloak."
}

case "${1:-estado}" in
  activar)
    clave=$(python3 -c "
import secrets
p=['Tigre','Volcan','Puente','Canal','Selva','Ola','Faro','Rio','Monte','Isla','Luna','Cacao']
print('-'.join(secrets.choice(p) for _ in range(3))+'-'+str(secrets.randbelow(90)+10))")
    umask 077
    for u in "${USUARIOS[@]}"; do
        st user enable "$u" >/dev/null
        st user setpassword "$u" --newpassword="$clave" >/dev/null
        sed -i "/^$u /d" secretos/usuarios.txt
        echo "$u $clave" >> secretos/usuarios.txt
    done
    limpiar_keycloak
    sed -i "s/^  Contraseña:.*/  Contraseña:  $clave   (la misma para todas las cuentas demo)/" secretos/demo.txt
    echo "Cuentas demo activas. Datos para compartir en secretos/demo.txt"
    ;;
  desactivar)
    for u in "${USUARIOS[@]}"; do st user disable "$u" >/dev/null; done
    echo "Cuentas demo deshabilitadas: ya no pueden iniciar sesión."
    ;;
  estado)
    for u in "${USUARIOS[@]}"; do
      uac=$(st user show "$u" --attributes=userAccountControl | awk '/userAccountControl/{print $2}')
      (( uac & 2 )) && echo "$u: deshabilitada" || echo "$u: habilitada"
    done
    ;;
  *) echo "Uso: $0 activar|desactivar|estado"; exit 1 ;;
esac
