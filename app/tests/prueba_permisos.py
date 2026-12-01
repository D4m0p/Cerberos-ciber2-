"""Pruebas de autorización por rol de la API de Cerberos.

Simula un access token ya validado para cada rol y comprueba, sobre una base
de datos temporal, lo que la matriz de autorización permite y lo que prohíbe,
incluidas las reglas de separación de funciones SF-01 a SF-06.

No necesita Keycloak ni Samba. Ejecutar desde app/:

    .venv/bin/python -m unittest tests.prueba_permisos -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database  # noqa: E402

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
database.DATABASE = Path(_tmp.name)
database.init_db()

import api as api_mod  # noqa: E402
import authorization  # noqa: E402
from flask import Flask  # noqa: E402

# Scopes que Keycloak entrega a cada rol (keycloak/configurar-realm.sh)
T = "tickets:crear tickets:leer tickets:escribir comentarios:escribir"
C = "cuenta:leer_propios cuenta:escribir_propios"
SCOPES = {
    "ROL_ADMIN": f"{T} {C} accesos:leer auditoria:leer config:admin estadisticas:leer "
                 "identidades:leer identidades:admin alertas:leer alertas:escribir",
    "ROL_TECNICO": f"{T} {C} accesos:leer accesos:escribir estadisticas:leer",
    "ROL_SUPERVISOR": f"{T} {C} accesos:leer estadisticas:leer alertas:leer alertas:escribir",
    "ROL_JEFE_AREA": f"{T} {C} accesos:leer accesos:aprobar estadisticas:leer",
    "ROL_AUDITOR": f"tickets:leer {C} accesos:leer auditoria:leer estadisticas:leer "
                   "identidades:leer alertas:crear alertas:leer",
    "ROL_EMPLEADO": f"{T} {C} accesos:crear accesos:leer_propios estadisticas:leer",
    "ROL_INVITADO": f"{T} {C} estadisticas:publicas",
}

# usuario: (sub, rol, area)
def _uuid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


USUARIOS = {
    "admin": (_uuid(1), "ROL_ADMIN", "TI"),
    "tecnico": (_uuid(2), "ROL_TECNICO", "TI"),
    "tecnico2": (_uuid(3), "ROL_TECNICO", "TI"),
    "supervisor": (_uuid(4), "ROL_SUPERVISOR", "TI"),
    "jefe_rrhh": (_uuid(5), "ROL_JEFE_AREA", "RRHH"),
    "jefe_fin": (_uuid(6), "ROL_JEFE_AREA", "FIN"),
    "auditor": (_uuid(7), "ROL_AUDITOR", "AUD"),
    "empleado_rrhh": (_uuid(8), "ROL_EMPLEADO", "RRHH"),
    "empleado_fin": (_uuid(9), "ROL_EMPLEADO", "FIN"),
    "invitado": (_uuid(10), "ROL_INVITADO", "GEN"),
}

_claims = {}
authorization.validate_access_token = lambda token: dict(_claims)
api_mod.validate_access_token = authorization.validate_access_token

app = Flask(__name__)
app.register_blueprint(api_mod.api)
H = {"Authorization": "Bearer prueba"}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = app.test_client()
        # Registra a los técnicos en la tabla usuarios (lo hace la API al
        # recibir su primer token), para poder asignarles tickets.
        for u in ("tecnico", "tecnico2"):
            cls.como(u)
            cls.c.get("/api/tickets", headers=H)

    @staticmethod
    def como(usuario, scopes=None):
        sub, rol, area = USUARIOS[usuario]
        _claims.clear()
        _claims.update(
            sub=sub, preferred_username=usuario, roles=[rol], area=area,
            scope=SCOPES[rol] if scopes is None else scopes, typ="Bearer",
        )

    def ticket(self, usuario):
        self.como(usuario)
        r = self.c.post("/api/tickets", json={"titulo": f"falla de {usuario}",
                                              "descripcion": "detalle"}, headers=H)
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["ticket_id"]

    def solicitud(self, usuario="empleado_rrhh"):
        self.como(usuario)
        r = self.c.post("/api/accesos", json={"sistema": "SAP", "motivo": "trabajo"},
                        headers=H)
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["solicitud_id"] if "solicitud_id" in r.get_json() \
            else max(s["id"] for s in self.c.get("/api/accesos", headers=H).get_json())

    def estado(self, metodo, url, usuario, esperado, json=None, scopes=None):
        self.como(usuario, scopes)
        r = getattr(self.c, metodo)(url, json=json, headers=H)
        self.assertEqual(r.status_code, esperado,
                         f"{usuario} {metodo.upper()} {url} -> {r.get_json()}")
        return r


class TicketsTodosLosRoles(Base):
    def test_todos_crean_ven_editan_y_comentan_lo_propio(self):
        for u in USUARIOS:
            if USUARIOS[u][1] == "ROL_AUDITOR":
                continue  # SF-03: el auditor solo lee
            with self.subTest(usuario=u):
                tid = self.ticket(u)
                self.estado("get", f"/api/tickets/{tid}", u, 200)
                self.estado("patch", f"/api/tickets/{tid}", u, 200, {"titulo": "otro"})
                self.estado("post", f"/api/tickets/{tid}/comentarios", u, 201,
                            {"contenido": "hola"})
                ids = [t["id"] for t in self.estado("get", "/api/tickets", u, 200).get_json()]
                self.assertIn(tid, ids)

    def test_auditor_solo_lee_aunque_tuviera_los_scopes(self):
        # SF-03: la API lo bloquea por rol, no solo por scope
        tid = self.ticket("empleado_rrhh")
        self.estado("get", f"/api/tickets/{tid}", "auditor", 200)
        self.estado("get", f"/api/tickets/{tid}/comentarios", "auditor", 200)
        for scopes in (SCOPES["ROL_AUDITOR"], T):
            with self.subTest(scopes=scopes):
                self.estado("post", "/api/tickets", "auditor", 403,
                            {"titulo": "x", "descripcion": "y"}, scopes=scopes)
                self.estado("patch", f"/api/tickets/{tid}", "auditor", 403,
                            {"titulo": "x"}, scopes=scopes)
                self.estado("post", f"/api/tickets/{tid}/comentarios", "auditor", 403,
                            {"contenido": "x"}, scopes=scopes)

    def test_sin_scope_no_crea(self):
        self.estado("post", "/api/tickets", "admin", 403,
                    {"titulo": "x", "descripcion": "y"}, scopes="tickets:leer")


class TicketsAjenos(Base):
    def setUp(self):
        self.tid = self.ticket("empleado_rrhh")

    def test_quien_no_debe_verlo_no_lo_ve(self):
        for u in ("empleado_fin", "invitado", "jefe_fin", "tecnico"):
            with self.subTest(usuario=u):
                self.estado("get", f"/api/tickets/{self.tid}", u, 403)

    def test_quien_debe_verlo_lo_ve(self):
        for u in ("admin", "auditor", "supervisor", "jefe_rrhh"):
            with self.subTest(usuario=u):
                self.estado("get", f"/api/tickets/{self.tid}", u, 200)

    def test_roles_de_lectura_no_modifican_ni_comentan(self):
        for u in ("auditor", "jefe_rrhh"):
            with self.subTest(usuario=u):
                self.estado("patch", f"/api/tickets/{self.tid}", u, 403, {"titulo": "x"})
                self.estado("post", f"/api/tickets/{self.tid}/comentarios", u, 403,
                            {"contenido": "x"})

    def test_creador_no_cambia_estado_ni_prioridad(self):
        self.estado("patch", f"/api/tickets/{self.tid}", "empleado_rrhh", 403,
                    {"estado": "CERRADO", "prioridad": "CRITICA"})

    def test_flujo_normal_supervisor_y_tecnico(self):
        sub_tec = USUARIOS["tecnico"][0]
        self.estado("patch", f"/api/tickets/{self.tid}", "supervisor", 200,
                    {"prioridad": "ALTA", "tecnico_sub": sub_tec})
        self.estado("patch", f"/api/tickets/{self.tid}", "tecnico", 200,
                    {"estado": "EN_PROCESO"})
        self.estado("patch", f"/api/tickets/{self.tid}", "tecnico2", 403,
                    {"estado": "CERRADO"})

    def test_solo_se_asigna_a_tecnicos(self):
        self.estado("patch", f"/api/tickets/{self.tid}", "supervisor", 400,
                    {"tecnico_sub": USUARIOS["auditor"][0]})

    def test_nadie_borra(self):
        for u in USUARIOS:
            with self.subTest(usuario=u):
                self.estado("delete", f"/api/tickets/{self.tid}", u, 403)


class AdminGestionaTickets(Base):
    def test_admin_asigna_prioriza_y_cambia_estado(self):
        tid = self.ticket("empleado_rrhh")
        self.estado("patch", f"/api/tickets/{tid}", "admin", 200,
                    {"prioridad": "CRITICA", "tecnico_sub": USUARIOS["tecnico"][0],
                     "estado": "EN_PROCESO"})
        t = self.estado("get", f"/api/tickets/{tid}", "admin", 200).get_json()
        self.assertEqual((t["prioridad"], t["estado"], t["tecnico_sub"]),
                         ("CRITICA", "EN_PROCESO", USUARIOS["tecnico"][0]))
        self.estado("get", "/api/tecnicos", "admin", 200)
        self.estado("post", f"/api/tickets/{tid}/comentarios", "admin", 201,
                    {"contenido": "lo vemos hoy"})

    def test_admin_no_cambia_texto_ajeno(self):
        tid = self.ticket("empleado_rrhh")
        self.estado("patch", f"/api/tickets/{tid}", "admin", 403, {"titulo": "otro"})

    def test_sf05_admin_en_lo_propio_solo_asigna(self):
        tid = self.ticket("admin")
        self.estado("patch", f"/api/tickets/{tid}", "admin", 403, {"estado": "CERRADO"})
        self.estado("patch", f"/api/tickets/{tid}", "admin", 403, {"prioridad": "ALTA"})
        self.estado("patch", f"/api/tickets/{tid}", "admin", 200,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})

    def test_admin_sigue_sin_decidir_ni_ejecutar_accesos(self):
        sid = self.solicitud("empleado_rrhh")
        self.estado("post", f"/api/accesos/{sid}/aprobar", "admin", 403)
        self.estado("post", f"/api/accesos/{sid}/ejecutar", "admin", 403)


class TicketCerradoEsDefinitivo(Base):
    def setUp(self):
        self.tid = self.ticket("empleado_rrhh")
        self.estado("patch", f"/api/tickets/{self.tid}", "supervisor", 200,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})
        self.estado("patch", f"/api/tickets/{self.tid}", "tecnico", 200, {"estado": "CERRADO"})

    def test_nadie_lo_reabre_ni_lo_modifica(self):
        cambios = {"supervisor": {"estado": "ABIERTO"}, "admin": {"estado": "EN_PROCESO"},
                   "tecnico": {"estado": "ABIERTO"}, "empleado_rrhh": {"titulo": "reabrir"}}
        for u, datos in cambios.items():
            with self.subTest(usuario=u):
                self.estado("patch", f"/api/tickets/{self.tid}", u, 409, datos)
        self.estado("patch", f"/api/tickets/{self.tid}", "supervisor", 409,
                    {"tecnico_sub": USUARIOS["tecnico2"][0], "prioridad": "ALTA"})
        t = self.estado("get", f"/api/tickets/{self.tid}", "admin", 200).get_json()
        self.assertEqual(t["estado"], "CERRADO")

    def test_no_admite_comentarios(self):
        for u in ("empleado_rrhh", "tecnico", "supervisor", "admin"):
            with self.subTest(usuario=u):
                self.estado("post", f"/api/tickets/{self.tid}/comentarios", u, 409,
                            {"contenido": "x"})

    def test_quien_no_lo_ve_recibe_403_no_409(self):
        # No se revela el estado a quien no tiene permiso sobre el ticket
        self.estado("patch", f"/api/tickets/{self.tid}", "empleado_fin", 403, {"titulo": "x"})

    def test_mientras_no_este_cerrado_se_puede_cambiar_el_estado(self):
        tid = self.ticket("empleado_fin")
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 200,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})
        for e in ("EN_PROCESO", "RESUELTO", "ABIERTO", "EN_PROCESO"):
            with self.subTest(estado=e):
                self.estado("patch", f"/api/tickets/{tid}", "tecnico", 200, {"estado": e})


class TipoDeFalla(Base):
    def test_se_guarda_el_tipo_elegido(self):
        self.como("empleado_rrhh")
        r = self.c.post("/api/tickets", json={"titulo": "sin internet", "descripcion": "d",
                                              "tipo": "RED"}, headers=H)
        self.assertEqual(r.status_code, 201)
        t = self.c.get(f"/api/tickets/{r.get_json()['ticket_id']}", headers=H).get_json()
        self.assertEqual(t["tipo"], "RED")

    def test_sin_tipo_queda_otro(self):
        tid = self.ticket("empleado_rrhh")
        self.assertEqual(self.estado("get", f"/api/tickets/{tid}", "empleado_rrhh", 200)
                         .get_json()["tipo"], "OTRO")

    def test_tipo_inventado_se_rechaza(self):
        self.estado("post", "/api/tickets", "empleado_rrhh", 400,
                    {"titulo": "x", "descripcion": "y", "tipo": "'; DROP TABLE tickets;--"})

    def test_el_creador_puede_corregir_el_tipo(self):
        tid = self.ticket("empleado_rrhh")
        self.estado("patch", f"/api/tickets/{tid}", "empleado_rrhh", 200, {"tipo": "HARDWARE"})
        self.estado("patch", f"/api/tickets/{tid}", "empleado_rrhh", 400, {"tipo": "NADA"})


class SF05NadieAtiendeSuPropioTicket(Base):
    def test_supervisor_no_asigna_al_tecnico_que_lo_abrio(self):
        tid = self.ticket("tecnico")
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 400,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})
        # Pero sí a otro técnico
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 200,
                    {"tecnico_sub": USUARIOS["tecnico2"][0]})
        self.estado("patch", f"/api/tickets/{tid}", "tecnico2", 200,
                    {"estado": "RESUELTO"})

    def test_tecnico_no_se_asigna_ni_cierra_lo_propio(self):
        tid = self.ticket("tecnico")
        self.estado("patch", f"/api/tickets/{tid}", "tecnico", 403,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})
        self.estado("patch", f"/api/tickets/{tid}", "tecnico", 403,
                    {"estado": "CERRADO"})

    def test_tecnico_no_atiende_lo_propio_aunque_quede_asignado(self):
        tid = self.ticket("tecnico")
        db = database.get_db()
        db.execute("UPDATE tickets SET tecnico_sub = ? WHERE id = ?",
                   (USUARIOS["tecnico"][0], tid))
        db.commit()
        db.close()
        self.estado("patch", f"/api/tickets/{tid}", "tecnico", 403,
                    {"estado": "CERRADO"})

    def test_supervisor_en_lo_propio_solo_asigna(self):
        tid = self.ticket("supervisor")
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 403,
                    {"prioridad": "CRITICA"})
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 403,
                    {"estado": "CERRADO"})
        self.estado("patch", f"/api/tickets/{tid}", "supervisor", 200,
                    {"tecnico_sub": USUARIOS["tecnico"][0]})


class SolicitudesDeAcceso(Base):
    def test_solo_el_empleado_crea_solicitudes(self):
        for u in USUARIOS:
            esperado = 201 if USUARIOS[u][1] == "ROL_EMPLEADO" else 403
            with self.subTest(usuario=u):
                self.estado("post", "/api/accesos", u, esperado,
                            {"sistema": "SAP", "motivo": "trabajo"})

    def test_flujo_completo_y_separacion(self):
        sid = self.solicitud("empleado_rrhh")
        # SF-02/área: el jefe de otra área no decide; el técnico no ejecuta sin aprobación
        self.estado("post", f"/api/accesos/{sid}/aprobar", "jefe_fin", 403)
        self.estado("post", f"/api/accesos/{sid}/ejecutar", "tecnico", 409)
        for u in ("admin", "auditor", "supervisor", "tecnico", "empleado_rrhh"):
            with self.subTest(usuario=u):
                self.estado("post", f"/api/accesos/{sid}/aprobar", u, 403)
        self.estado("post", f"/api/accesos/{sid}/aprobar", "jefe_rrhh", 200)
        self.estado("post", f"/api/accesos/{sid}/aprobar", "jefe_rrhh", 409)
        for u in ("admin", "auditor", "supervisor", "jefe_rrhh", "empleado_rrhh"):
            with self.subTest(usuario=u):
                self.estado("post", f"/api/accesos/{sid}/ejecutar", u, 403)
        self.estado("post", f"/api/accesos/{sid}/ejecutar", "tecnico", 200)
        self.estado("post", f"/api/accesos/{sid}/ejecutar", "tecnico2", 409)

    def test_empleado_solo_ve_las_suyas(self):
        sid = self.solicitud("empleado_rrhh")
        self.estado("get", f"/api/accesos/{sid}", "empleado_fin", 403)
        self.estado("get", f"/api/accesos/{sid}", "jefe_fin", 403)
        self.estado("get", f"/api/accesos/{sid}", "invitado", 403)
        self.estado("get", f"/api/accesos/{sid}", "empleado_rrhh", 200)

    def test_sf06_nadie_ejecuta_lo_que_pidio(self):
        sid = self.solicitud("empleado_rrhh")
        self.estado("post", f"/api/accesos/{sid}/aprobar", "jefe_rrhh", 200)
        db = database.get_db()
        db.execute("UPDATE solicitudes_acceso SET creador_sub = ? WHERE id = ?",
                   (USUARIOS["tecnico"][0], sid))
        db.commit()
        db.close()
        self.estado("post", f"/api/accesos/{sid}/ejecutar", "tecnico", 403)


class AuditoriaEstadisticasConfig(Base):
    def test_auditoria_solo_admin_y_auditor(self):
        for u in USUARIOS:
            esperado = 200 if USUARIOS[u][1] in ("ROL_ADMIN", "ROL_AUDITOR") else 403
            with self.subTest(usuario=u):
                self.estado("get", "/api/auditoria", u, esperado)

    def test_config_solo_admin(self):
        for u in USUARIOS:
            esperado = 200 if USUARIOS[u][1] == "ROL_ADMIN" else 403
            with self.subTest(usuario=u):
                self.estado("get", "/api/config", u, esperado)

    def test_estadisticas_invitado_usa_scope_publico(self):
        self.estado("get", "/api/estadisticas", "invitado", 200)
        self.estado("get", "/api/estadisticas", "invitado", 403,
                    scopes="estadisticas:leer")
        self.estado("get", "/api/estadisticas", "empleado_rrhh", 403,
                    scopes="estadisticas:publicas")


class KeycloakSimulado:
    """Reemplaza keycloak_admin: registra qué acciones se pidieron."""
    def __init__(self):
        self.acciones = []
        self.sesiones_de = {}

    def instalar(self):
        k = api_mod.kca
        self._original = {n: getattr(k, n) for n in (
            "sesiones", "tiene_totp", "usuario", "eventos", "personas", "grupos",
            "bloqueo", "cerrar_sesion", "desbloquear", "reiniciar_totp")}
        k.sesiones = lambda uid: [dict(s) for s in self.sesiones_de.get(uid, [])]
        k.tiene_totp = lambda uid: True
        k.usuario = lambda uid: ({"id": uid, "username": "persona", "federationLink": "ldap",
                                  "requiredActions": []}
                                 if uid != SERVICIO else
                                 {"id": uid, "username": "svc", "serviceAccountClientId": "x"})
        k.eventos = lambda uid=None, maximo=15: []
        k.personas = lambda: [{"id": USUARIOS["empleado_rrhh"][0], "username": "empleado_rrhh",
                               "federationLink": "ldap", "enabled": True}]
        k.grupos = lambda uid: ["GRP_RRHH_EMPLEADO"]
        k.bloqueo = lambda uid: {"bloqueado": True, "fallos": 5}
        k.cerrar_sesion = lambda sid: self.acciones.append(("cerrar", sid))
        k.desbloquear = lambda uid: self.acciones.append(("desbloquear", uid))
        k.reiniciar_totp = lambda uid: self.acciones.append(("totp", uid))

    def quitar(self):
        for n, f in self._original.items():
            setattr(api_mod.kca, n, f)


SERVICIO = _uuid(999)


class CuentaEIdentidades(Base):
    def setUp(self):
        self.kc = KeycloakSimulado()
        self.kc.instalar()

    def tearDown(self):
        self.kc.quitar()

    def test_todos_ven_su_cuenta(self):
        for u in USUARIOS:
            with self.subTest(usuario=u):
                r = self.estado("get", "/api/cuenta", u, 200)
                self.assertEqual(r.get_json()["usuario"], u)

    def test_cerrar_otras_sesiones_solo_las_propias_y_no_la_actual(self):
        sub = USUARIOS["empleado_rrhh"][0]
        self.kc.sesiones_de[sub] = [{"id": "actual"}, {"id": "vieja"}]
        _claims_sid = {"sid": "actual"}
        self.como("empleado_rrhh")
        _claims.update(_claims_sid)
        r = self.c.post("/api/cuenta/cerrar-otras-sesiones", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.kc.acciones, [("cerrar", "vieja")])

    def test_panel_solo_admin_y_auditor(self):
        for u in USUARIOS:
            esperado = 200 if USUARIOS[u][1] in ("ROL_ADMIN", "ROL_AUDITOR") else 403
            with self.subTest(usuario=u):
                self.estado("get", "/api/identidades", u, esperado)

    def test_acciones_solo_admin(self):
        objetivo = USUARIOS["empleado_rrhh"][0]
        for u in USUARIOS:
            if USUARIOS[u][1] == "ROL_ADMIN":
                continue
            with self.subTest(usuario=u):
                self.estado("post", f"/api/identidades/{objetivo}/desbloquear", u, 403)
                self.estado("post", f"/api/identidades/{objetivo}/reiniciar-totp", u, 403)
        self.assertEqual(self.kc.acciones, [])
        self.estado("post", f"/api/identidades/{objetivo}/desbloquear", "admin", 200)
        self.estado("post", f"/api/identidades/{objetivo}/reiniciar-totp", "admin", 200)
        self.assertEqual(self.kc.acciones, [("desbloquear", objetivo), ("totp", objetivo)])

    def test_auditor_lee_pero_no_actua_aunque_tenga_scope(self):
        objetivo = USUARIOS["empleado_rrhh"][0]
        self.estado("post", f"/api/identidades/{objetivo}/desbloquear", "auditor", 403,
                    scopes=SCOPES["ROL_AUDITOR"] + " identidades:admin")
        self.assertEqual(self.kc.acciones, [])

    def test_sf07_admin_no_actua_sobre_si_mismo(self):
        propio = USUARIOS["admin"][0]
        self.estado("post", f"/api/identidades/{propio}/desbloquear", "admin", 403)
        self.estado("post", f"/api/identidades/{propio}/reiniciar-totp", "admin", 403)
        self.assertEqual(self.kc.acciones, [])

    def test_no_se_actua_sobre_cuentas_de_servicio_ni_ids_raros(self):
        self.estado("post", f"/api/identidades/{SERVICIO}/reiniciar-totp", "admin", 404)
        for raro in ("..%2Fusers", "abc", "00000000-0000-4000-8000-00000000000Z"):
            with self.subTest(id=raro):
                r = self.c.post(f"/api/identidades/{raro}/desbloquear", headers=H)
                self.assertIn(r.status_code, (403, 404))
        self.assertEqual(self.kc.acciones, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)


class AlertasDelAuditor(Base):
    def alerta(self, recurso, recurso_id, esperado=201):
        r = self.estado("post", "/api/alertas", "auditor", esperado, json={
            "recurso": recurso, "recurso_id": recurso_id,
            "motivo": "SIN_JUSTIFICACION", "detalle": "pide demasiado sin motivo"})
        return r.get_json().get("alerta_id")

    def revisar(self, usuario, alerta_id, esperado, decision="REVISADA"):
        return self.estado("post", f"/api/alertas/{alerta_id}/revisar", usuario, esperado,
                           json={"decision": decision, "respuesta": "se habló con el área"})

    def test_solo_el_auditor_crea_alertas(self):
        tid = self.ticket("empleado_rrhh")
        for u in USUARIOS:
            if u == "auditor":
                continue
            with self.subTest(usuario=u):
                # Aunque el token trajera el scope, el rol no alcanza
                self.estado("post", "/api/alertas", u, 403, scopes=SCOPES[USUARIOS[u][1]] +
                            " alertas:crear", json={"recurso": "TICKET", "recurso_id": tid,
                                                    "motivo": "OTRO", "detalle": "prueba"})

    def test_la_alerta_no_modifica_el_ticket(self):
        tid = self.ticket("empleado_rrhh")
        self.como("auditor")
        antes = self.c.get(f"/api/tickets/{tid}", headers=H).get_json()
        self.alerta("TICKET", tid)
        self.como("auditor")
        self.assertEqual(self.c.get(f"/api/tickets/{tid}", headers=H).get_json(), antes)
        # Sigue sin poder tocar el ticket (SF-03)
        self.estado("patch", f"/api/tickets/{tid}", "auditor", 403, json={"estado": "CERRADO"})

    def test_quien_ve_las_alertas(self):
        self.alerta("ACCESO", self.solicitud())
        for u, (_, rol, _) in USUARIOS.items():
            with self.subTest(usuario=u):
                esperado = 200 if rol in ("ROL_ADMIN", "ROL_SUPERVISOR", "ROL_AUDITOR") else 403
                self.estado("get", "/api/alertas", u, esperado)

    def test_validaciones_y_duplicados(self):
        tid = self.ticket("empleado_fin")
        self.alerta("TICKET", 999999, 404)
        self.estado("post", "/api/alertas", "auditor", 400,
                    json={"recurso": "TICKET", "recurso_id": tid, "motivo": "INVENTADO",
                          "detalle": "algo raro"})
        self.estado("post", "/api/alertas", "auditor", 400,
                    json={"recurso": "USUARIO", "recurso_id": tid, "motivo": "OTRO",
                          "detalle": "algo raro"})
        self.alerta("TICKET", tid)
        self.alerta("TICKET", tid, 409)

    def test_revision_por_gestores(self):
        aid = self.alerta("TICKET", self.ticket("empleado_fin"))
        for u in ("auditor", "tecnico", "jefe_fin", "empleado_fin", "invitado"):
            with self.subTest(usuario=u):
                self.revisar(u, aid, 403)
        self.revisar("supervisor", aid, 200)
        # Una alerta revisada no se vuelve a decidir
        self.revisar("admin", aid, 409, "DESCARTADA")

    def test_sf09_nadie_revisa_una_alerta_sobre_lo_suyo(self):
        # Ticket abierto por el admin: el admin no puede revisar su alerta
        aid = self.alerta("TICKET", self.ticket("admin"))
        self.revisar("admin", aid, 403)
        self.revisar("supervisor", aid, 200)
        # Ticket asignado a un técnico... y abierto por el supervisor
        aid = self.alerta("TICKET", self.ticket("supervisor"))
        self.revisar("supervisor", aid, 403)
        self.revisar("admin", aid, 200, "DESCARTADA")
