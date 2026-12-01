#!/bin/bash
# Cuenta de demostración para que alguien ajeno al grupo pruebe Cerberos.
# Es un ROL_EMPLEADO de RRHH (sin TOTP): reporta fallas y pide accesos.
#
#   ./demo.sh activar      habilita la cuenta y le pone una contraseña nueva
#   ./demo.sh desactivar   la deshabilita (después de la presentación)
#   ./demo.sh estado
#
# La contraseña queda en secretos/demo.txt (no se sube al repositorio).
set -euo pipefail
cd "$(dirname "$0")"
DC="${DC_CONTAINER:-cerberos-dc1}"
USUARIO=demo.estudiante
st() { podman exec "$DC" samba-tool "$@"; }

case "${1:-estado}" in
  activar)
    clave=$(python3 -c "
import secrets
p=['Tigre','Volcan','Puente','Canal','Selva','Ola','Faro','Rio','Monte','Isla','Luna','Cacao']
print('-'.join(secrets.choice(p) for _ in range(3))+'-'+str(secrets.randbelow(90)+10))")
    st user enable "$USUARIO" >/dev/null
    st user setpassword "$USUARIO" --newpassword="$clave" >/dev/null
    umask 077
    sed -i "/^$USUARIO /d" secretos/usuarios.txt
    echo "$USUARIO $clave" >> secretos/usuarios.txt
    sed -i "s/^  Contraseña:.*/  Contraseña:  $clave/" secretos/demo.txt
    echo "Cuenta $USUARIO activa. Datos para compartir en secretos/demo.txt"
    ;;
  desactivar)
    st user disable "$USUARIO" >/dev/null
    echo "Cuenta $USUARIO deshabilitada: ya no puede iniciar sesión."
    ;;
  estado)
    st user show "$USUARIO" --attributes=userAccountControl | grep -q 'userAccountControl: 66050\|userAccountControl: 514' \
      && echo "$USUARIO: deshabilitada" || echo "$USUARIO: habilitada"
    ;;
  *) echo "Uso: $0 activar|desactivar|estado"; exit 1 ;;
esac
