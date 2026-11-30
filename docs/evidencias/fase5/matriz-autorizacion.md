# Cerberos — Fase 5
## Matriz de autorización por roles

### 1. Principios de seguridad

- Denegar por defecto: una operación requiere rol y scope autorizados.
- Los permisos se validan en la API, no solamente en la interfaz.
- La identidad del usuario se obtiene del Access Token validado.
- Los recursos se filtran por propietario, asignación o área.
- Las operaciones sensibles generan registros de auditoría.
- La aprobación y ejecución de solicitudes son funciones separadas.

### 2. Matriz de permisos

| Rol | Consultar tickets | Crear tickets | Modificar tickets | Comentarios | Consultar accesos | Crear accesos | Aprobar/rechazar | Ejecutar accesos | Auditoría | Estadísticas |
|---|---|---|---|---|---|---|---|---|---|---|
| ROL_ADMIN | Todos | Sí (propios) | Propios (título y descripción) | Lectura; propios | Todos | No | No | No | Lectura | Globales |
| ROL_TECNICO | Asignados y propios | Sí (propios) | Asignados (estado); propios (título y descripción) | Asignados y propios | Todos | No | No | Aprobados | No | Globales |
| ROL_SUPERVISOR | Todos | Sí (propios) | Ajenos (estado, prioridad y técnico); propios (texto y técnico) | Todos | Todos | No | No | No | No | Globales |
| ROL_JEFE_AREA | Su área y propios | Sí (propios) | Propios (título y descripción) | Lectura según visibilidad; propios | Su área | No | Su área, excepto propias | No | No | Su área |
| ROL_AUDITOR | Todos | No | No | Lectura | Todos | No | No | No | Lectura | Globales |
| ROL_EMPLEADO | Propios | Sí (propios) | Propios (título y descripción) | Propios | Propios | Sí | No | No | No | Propias |
| ROL_INVITADO | Propios | Sí (propios) | Propios (título y descripción) | Propios | No | No | No | No | No | Agregadas públicas |

> **Cambio del 30-11-2026:** todos los roles pueden crear tickets, salvo el auditor, que solo lee (SF-03). Cualquier persona del dominio puede necesitar reportar una falla, sea cual sea su cargo. Cada rol ve, edita y comenta sus propios tickets además de lo que ya le permitía su cargo. Los scopes `tickets:crear`, `tickets:escribir` y `comentarios:escribir` se asignan a todos los roles menos ROL_AUDITOR; `tickets:leer`, a todos. La API sigue limitando cada operación al rol y a la propiedad del ticket. Las solicitudes de acceso no cambian.

### 3. Scopes de la API

| Scope | Operación protegida |
|---|---|
| tickets:crear | Crear tickets |
| tickets:leer | Consultar tickets y comentarios |
| tickets:escribir | Modificar tickets |
| comentarios:escribir | Crear comentarios |
| accesos:crear | Crear solicitudes de acceso |
| accesos:leer_propios | Consultar solicitudes propias |
| accesos:leer | Consultar solicitudes según rol y área |
| accesos:aprobar | Aprobar o rechazar solicitudes |
| accesos:escribir | Ejecutar solicitudes aprobadas |
| auditoria:leer | Consultar auditoría |
| estadisticas:leer | Consultar estadísticas según rol |
| estadisticas:publicas | Consultar estadísticas agregadas públicas (solo ROL_INVITADO) |
| config:admin | Consultar la configuración de seguridad (solo ROL_ADMIN) |

### 4. Restricciones y justificación por rol

**ROL_ADMIN**
Administra la operación y puede consultar información general y auditoría. Puede abrir tickets propios cuando necesita soporte. No aprueba solicitudes ni ejecuta solicitudes, para separar administración de autorización y ejecución.

**ROL_TECNICO**
Atiende tickets asignados y ejecuta solicitudes previamente aprobadas. Puede abrir tickets propios, pero no atenderlos (SF-05). No crea tickets en nombre de otros, no aprueba solicitudes y no consulta auditoría.

**ROL_SUPERVISOR**
Es el supervisor de la mesa de ayuda de TI: ve todos los tickets, define estado y prioridad y los asigna a un técnico. (El área de un ticket es la de quien lo abre; limitarlo a "su área" dejaba al supervisor de TI sin tickets y el flujo no avanzaba.) No aprueba solicitudes de acceso ni ejecuta solicitudes. En sus propios tickets solo puede asignarlos a un técnico (SF-05).

**ROL_JEFE_AREA**
Consulta información de su área y aprueba o rechaza solicitudes de esa misma área. No puede aprobar ni rechazar solicitudes propias y no puede ejecutar solicitudes. Puede abrir tickets propios.

**ROL_AUDITOR**
Tiene acceso de consulta y auditoría, sin operaciones de escritura: ve todos los tickets, pero no los crea, no los modifica ni los comenta. Esta separación protege la independencia de la revisión.

**ROL_EMPLEADO**
Puede crear tickets y solicitudes de acceso, consultar sus propios registros y actualizar los campos permitidos de sus tickets. No puede consultar ni modificar recursos ajenos.

**ROL_INVITADO**
Puede abrir tickets propios y consultar estadísticas agregadas. No ve tickets ajenos ni tiene acceso a solicitudes de acceso ni a auditoría.

### 5. Reglas de separación de funciones

- SF-01: el solicitante no puede aprobar ni rechazar su propia solicitud.
- SF-02: quien aprueba una solicitud no puede ejecutarla.
- SF-03: el auditor es de solo lectura: no crea, no modifica ni comenta tickets, ni siquiera propios. La API lo bloquea por rol aunque el token trajera un scope de escritura.
- SF-04: el administrador no tiene permisos de aprobación ni ejecución.
- SF-05: nadie atiende su propio ticket. El supervisor no asigna un ticket al técnico que lo abrió, el técnico no cambia el estado de un ticket propio y, en sus propios tickets, el supervisor solo puede asignarlos a un técnico (no cambia estado ni prioridad).
- SF-06: nadie ejecuta una solicitud de acceso que pidió (control adicional: hoy el técnico no puede crear solicitudes).
- Las solicitudes solo pueden ejecutarse cuando están en estado APROBADA.
- La ejecución y la decisión de aprobación usan actualizaciones condicionales para evitar operaciones duplicadas.

### 6. Alcance y observaciones pendientes

- `/api/salud` es una ruta pública destinada a comprobar disponibilidad; no expone información operativa.
- La asignación de `tecnico_sub` se valida contra la tabla `usuarios` (datos del último token validado de cada persona): solo se acepta a alguien con ROL_TECNICO. `GET /api/tecnicos` entrega la lista al supervisor.
- Nadie borra registros: `DELETE /api/tickets/<id>` y `DELETE /api/accesos/<id>` responden 403 y quedan en la auditoría (CP-05).
- `GET /api/config` solo para ROL_ADMIN con el scope `config:admin` (CP-08).
- La validación de propiedad entre dos cuentas diferentes requiere pruebas con usuarios separados. Esa prueba queda para la persona responsable de disponer de esas cuentas.
- La matriz describe las reglas del código revisado y no sustituye las pruebas de integración con todos los roles.
