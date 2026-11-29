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

### Pruebas pendientes

- Crear ticket con una cuenta ROL_EMPLEADO.
- Verificar que un empleado no pueda consultar ni modificar tickets de otra persona.
- Probar aprobación y rechazo con cuentas ROL_JEFE_AREA de distintas áreas.
- Probar ejecución con una cuenta ROL_TECNICO distinta de quien aprobó.
- Verificar que un auditor no pueda ejecutar operaciones de escritura.
- Validar que el usuario asignado a un ticket sea realmente ROL_TECNICO y pertenezca al área correspondiente.

Estas pruebas requieren cuentas de los roles correspondientes y/o un registro de usuarios para validar asignaciones. No se marcan como ejecutadas.
