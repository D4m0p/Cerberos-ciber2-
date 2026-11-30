# Cerberos — Fase 5
## Registro de validación

### Validaciones realizadas

| Validación | Resultado | Evidencia |
|---|---|---|
| Compilación de app.py, api.py, authorization.py y database.py | Correcta | Comando `python -m py_compile` |
| Validación del Access Token | Correcta | Diagnóstico del Panel TI: `valido: true` |
| Issuer del realm | Correcto | `https://localhost:8443/realms/Cerberos.lab` |
| Audience de API | Presente | `cerberos-api` |
| Roles en token | Presentes | `ROL_TECNICO` en prueba con demo-ti-local |
| Scopes solicitados | Presentes | Diagnóstico `scope_claim` |
| Scopes combinados | Presentes | Diagnóstico `scopes_combinados` |
| Consultar tickets como técnico | HTTP 200 | Prueba del Panel TI |
| Consultar accesos como técnico | HTTP 200 | Prueba del Panel TI |
| Consultar estadísticas como técnico | HTTP 200 | Prueba del Panel TI |
| Consultar auditoría como técnico | HTTP 403 | Denegación esperada |
| Crear ticket como técnico | HTTP 403 | Denegación esperada |
| Compilación tras reforzar aprobación | Correcta | `python -m py_compile` |

> **Actualización 30-11-2026:** este registro es de la primera validación de la Fase 5, cuando el
> técnico todavía no podía crear tickets (fila "Crear ticket como técnico → 403"). Desde el 30-11 todos
> los roles menos el auditor crean tickets.

### Pruebas que estaban pendientes (resueltas el 30-11-2026)

Todas se ejecutan ahora en `app/tests/prueba_permisos.py`, con un usuario por rol:

| Prueba pendiente | Dónde se cubre |
|---|---|
| Crear ticket con una cuenta ROL_EMPLEADO | `test_todos_crean_ven_editan_y_comentan_lo_propio` |
| Un empleado no consulta ni modifica tickets de otra persona | `TicketsAjenos.test_quien_no_debe_verlo_no_lo_ve` |
| Aprobación y rechazo con jefes de distintas áreas | `SolicitudesDeAcceso.test_flujo_completo_y_separacion` |
| Ejecución por un técnico distinto de quien aprobó | `test_flujo_completo_y_separacion` y `test_sf06_nadie_ejecuta_lo_que_pidio` |
| El auditor no hace operaciones de escritura | `test_auditor_solo_lee_aunque_tuviera_los_scopes` |
| El asignado a un ticket es realmente ROL_TECNICO | `test_solo_se_asigna_a_tecnicos` |

Las pruebas de la Fase 6 (OWASP ZAP, CP-01 a CP-10, Wireshark) están en `docs/evidencias/fase6/`.
