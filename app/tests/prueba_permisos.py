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
SCOPES = {
    "ROL_ADMIN": f"{T} accesos:leer auditoria:leer config:admin estadisticas:leer",
    "ROL_TECNICO": f"{T} accesos:leer accesos:escribir estadisticas:leer",
    "ROL_SUPERVISOR": f"{T} accesos:leer estadisticas:leer",
    "ROL_JEFE_AREA": f"{T} accesos:leer accesos:aprobar estadisticas:leer",
    "ROL_AUDITOR": "tickets:leer accesos:leer auditoria:leer estadisticas:leer",
    "ROL_EMPLEADO": f"{T} accesos:crear accesos:leer_propios estadisticas:leer",
    "ROL_INVITADO": f"{T} estadisticas:publicas",
}

# usuario: (sub, rol, area)
USUARIOS = {
    "admin": ("sub-admin", "ROL_ADMIN", "TI"),
    "tecnico": ("sub-tec", "ROL_TECNICO", "TI"),
    "tecnico2": ("sub-tec2", "ROL_TECNICO", "TI"),
    "supervisor": ("sub-sup", "ROL_SUPERVISOR", "TI"),
    "jefe_rrhh": ("sub-jefe-rrhh", "ROL_JEFE_AREA", "RRHH"),
    "jefe_fin": ("sub-jefe-fin", "ROL_JEFE_AREA", "FIN"),
    "auditor": ("sub-aud", "ROL_AUDITOR", "AUD"),
    "empleado_rrhh": ("sub-emp-rrhh", "ROL_EMPLEADO", "RRHH"),
    "empleado_fin": ("sub-emp-fin", "ROL_EMPLEADO", "FIN"),
    "invitado": ("sub-inv", "ROL_INVITADO", "GEN"),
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
        for u in ("admin", "auditor", "jefe_rrhh"):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
