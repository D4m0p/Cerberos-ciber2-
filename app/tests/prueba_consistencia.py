"""Comprueba que los nombres y permisos coincidan en todo el proyecto.

Falla si la API usa un scope que Keycloak no define, si un scope definido
no se usa o no está documentado en la matriz, si un objeto no sigue la
nomenclatura de la guía (sección 6), o si el mapeo grupo -> rol del código no
coincide con el directorio. Es estática: no necesita Keycloak ni Samba.

    .venv/bin/python -m unittest tests.prueba_consistencia -v
"""

import csv
import re
import sys
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
RAIZ = APP.parent
sys.path.insert(0, str(APP))

REALM_SH = (RAIZ / "keycloak" / "configurar-realm.sh").read_text()
API_PY = (APP / "api.py").read_text()
MATRIZ = (RAIZ / "docs" / "evidencias" / "fase5" / "matriz-autorizacion.md").read_text()
ENV_EJEMPLO = (APP / ".env.example").read_text()
DIRECTORIO = RAIZ / "directorio"

# Nomenclatura de la guía, sección 6
RE_USUARIO = re.compile(r"^[a-z]+\.[a-z]+(?:[2-9]|[1-9][0-9])?$")
RE_SERVICIO = re.compile(r"^svc-[a-z0-9]+-[a-z0-9]+$")
RE_GRUPO = re.compile(r"^GRP_[A-Z]+_[A-Z_]+$")
RE_ROL = re.compile(r"^ROL_[A-Z_]+$")
RE_CLIENTE = re.compile(r"^cli-[a-z0-9]+-(dev|qa|prod)$")
RE_SCOPE = re.compile(r"^[a-z]+:[a-z]+(?:_propios|_publicas)?$")
ACCIONES = {"leer", "escribir", "borrar", "admin", "crear", "aprobar",
            "publicas", "leer_propios", "escribir_propios"}


def scopes_keycloak():
    bloque = re.search(r"declare -A SCOPES=\((.*?)\n\)", REALM_SH, re.S).group(1)
    return {s: roles.split() for s, roles in
            re.findall(r'\["([^"]+)"\]="([^"]*)"', bloque)}


def leer_csv(nombre):
    with open(DIRECTORIO / "datos" / nombre, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class ScopesCoinciden(unittest.TestCase):
    def test_la_api_solo_usa_scopes_definidos_en_keycloak(self):
        usados = set(re.findall(r'"([a-z]+:[a-z_]+)"', API_PY))
        faltan = usados - set(scopes_keycloak())
        self.assertFalse(faltan, f"La API usa scopes que Keycloak no define: {faltan}")

    def test_todo_scope_definido_se_usa_en_la_api(self):
        usados = set(re.findall(r'"([a-z]+:[a-z_]+)"', API_PY))
        sobran = set(scopes_keycloak()) - usados
        self.assertFalse(sobran, f"Scopes definidos que la API nunca comprueba: {sobran}")

    def test_la_app_pide_todos_los_scopes(self):
        pedido = set(re.search(r'OIDC_SCOPE="([^"]*)"', ENV_EJEMPLO).group(1).split())
        faltan = set(scopes_keycloak()) - pedido
        self.assertFalse(faltan, f"OIDC_SCOPE de .env.example no pide: {faltan}")

    def test_la_matriz_documenta_todos_los_scopes(self):
        faltan = {s for s in scopes_keycloak() if f"| {s} |" not in MATRIZ}
        self.assertFalse(faltan, f"Scopes sin fila en la matriz: {faltan}")

    def test_el_auditor_no_tiene_scopes_de_escritura(self):
        # SF-03: el auditor solo lee. Su única escritura es levantar una
        # alerta, que es un registro aparte y no cambia lo que observa.
        for s, roles in scopes_keycloak().items():
            if "ROL_AUDITOR" in roles:
                with self.subTest(scope=s):
                    self.assertTrue(s.endswith(":leer") or s.endswith("_propios")
                                    or s == "alertas:crear", s)

    def test_solo_el_auditor_crea_alertas(self):
        self.assertEqual(scopes_keycloak()["alertas:crear"], ["ROL_AUDITOR"])

    def test_los_scopes_solo_se_asignan_a_roles_existentes(self):
        roles = {f["rol"] for f in leer_csv("grupos.csv")}
        for s, asignados in scopes_keycloak().items():
            with self.subTest(scope=s):
                self.assertTrue(set(asignados) <= roles, set(asignados) - roles)


class Nomenclatura(unittest.TestCase):
    def test_usuarios_apellido_nombre(self):
        for f in leer_csv("usuarios.csv"):
            with self.subTest(usuario=f["usuario"]):
                self.assertRegex(f["usuario"], RE_USUARIO)

    def test_usuarios_sin_duplicados(self):
        nombres = [f["usuario"] for f in leer_csv("usuarios.csv")]
        self.assertEqual(len(nombres), len(set(nombres)))

    def test_grupos_y_roles(self):
        for f in leer_csv("grupos.csv"):
            with self.subTest(grupo=f["grupo"]):
                self.assertRegex(f["grupo"], RE_GRUPO)
                self.assertRegex(f["rol"], RE_ROL)
                # El área es el segundo bloque del nombre del grupo
                self.assertEqual(f["grupo"].split("_")[1], f["ou"])

    def test_cada_usuario_esta_en_grupos_que_existen(self):
        grupos = {f["grupo"] for f in leer_csv("grupos.csv")}
        for f in leer_csv("usuarios.csv"):
            with self.subTest(usuario=f["usuario"]):
                self.assertTrue(set(f["grupos"].split(";")) <= grupos)

    def test_cuenta_de_servicio(self):
        script = (DIRECTORIO / "cargar-directorio.sh").read_text()
        for nombre in set(re.findall(r"\bsvc-[a-z0-9-]+", script)):
            with self.subTest(cuenta=nombre):
                self.assertRegex(nombre, RE_SERVICIO)
                # sAMAccountName admite como máximo 20 caracteres
                self.assertLessEqual(len(nombre), 20)

    def test_cliente_oidc(self):
        gestion = re.search(r"^GESTION=(\S+)", REALM_SH, re.M).group(1)
        self.assertRegex(gestion, RE_CLIENTE)
        self.assertIn(f"KEYCLOAK_GESTION_CLIENT_ID={gestion}", ENV_EJEMPLO)
        cliente = re.search(r"^CLIENTE=(\S+)", REALM_SH, re.M).group(1)
        self.assertRegex(cliente, RE_CLIENTE)
        self.assertIn(f"KEYCLOAK_CLIENT_ID={cliente}", ENV_EJEMPLO)

    def test_scopes(self):
        for s in scopes_keycloak():
            with self.subTest(scope=s):
                self.assertRegex(s, RE_SCOPE)
                self.assertIn(s.split(":")[1], ACCIONES)


class MapeoGrupoRol(unittest.TestCase):
    def test_el_codigo_mapea_igual_que_el_directorio(self):
        texto = (APP / "authorization.py").read_text()
        mapa = dict(re.findall(r'"(GRP_[A-Z_]+)":\s*"(ROL_[A-Z_]+)"', texto))
        esperado = {f["grupo"]: f["rol"] for f in leer_csv("grupos.csv")}
        self.assertEqual(mapa, esperado)

    def test_la_api_conoce_todos_los_roles(self):
        roles = {f["rol"] for f in leer_csv("grupos.csv")}
        bloque = re.search(r"ROLES_CERBEROS = \((.*?)\)", API_PY, re.S).group(1)
        self.assertEqual(set(re.findall(r'"(ROL_[A-Z_]+)"', bloque)), roles)

    def test_hay_al_menos_dos_tecnicos(self):
        # SF-05: el ticket de un técnico lo tiene que atender otro técnico
        tecnicos = [f for f in leer_csv("usuarios.csv")
                    if "GRP_TI_TECNICO" in f["grupos"].split(";")]
        self.assertGreaterEqual(len(tecnicos), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
