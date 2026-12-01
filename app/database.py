import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "cerberos.db"


def get_db():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    connection = get_db()

    connection.executescript("""
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            tipo TEXT NOT NULL DEFAULT 'OTRO',
            estado TEXT NOT NULL DEFAULT 'ABIERTO',
            prioridad TEXT NOT NULL DEFAULT 'MEDIA',
            creador_sub TEXT NOT NULL,
            creador_usuario TEXT NOT NULL,
            area TEXT NOT NULL,
            tecnico_sub TEXT,
            fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS solicitudes_acceso (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sistema TEXT NOT NULL,
            motivo TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'PENDIENTE',
            creador_sub TEXT NOT NULL,
            creador_usuario TEXT NOT NULL,
            area TEXT NOT NULL,
            aprobador_sub TEXT,
            fecha_aprobacion TIMESTAMP,
            ejecutor_sub TEXT,
            fecha_ejecucion TIMESTAMP,
            fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS comentarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            autor_sub TEXT NOT NULL,
            contenido TEXT NOT NULL,
            fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ticket_id) REFERENCES tickets(id)
        );

        -- Usuarios que han usado la API, con los datos de su último token
        -- validado. Sirve para comprobar asignaciones (p. ej. que tecnico_sub
        -- sea de verdad un ROL_TECNICO). No guarda contraseñas ni tokens.
        CREATE TABLE IF NOT EXISTS usuarios (
            sub TEXT PRIMARY KEY,
            usuario TEXT NOT NULL,
            roles TEXT NOT NULL,
            area TEXT,
            ultimo_acceso TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Alertas del auditor: marca un ticket o una solicitud como extraño.
        -- Es un registro aparte: no cambia el recurso observado (SF-03).
        CREATE TABLE IF NOT EXISTS alertas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recurso TEXT NOT NULL CHECK (recurso IN ('TICKET', 'ACCESO')),
            recurso_id INTEGER NOT NULL,
            motivo TEXT NOT NULL,
            detalle TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'ABIERTA',
            autor_sub TEXT NOT NULL,
            revisor_sub TEXT,
            respuesta TEXT,
            fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            fecha_revision TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS auditoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_sub TEXT NOT NULL,
            accion TEXT NOT NULL,
            recurso TEXT NOT NULL,
            recurso_id INTEGER,
            resultado TEXT NOT NULL,
            detalle TEXT,
            fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    # Migración: bases creadas antes de que existiera el tipo de ticket
    columnas = {c[1] for c in connection.execute("PRAGMA table_info(tickets)")}
    if "tipo" not in columnas:
        connection.execute(
            "ALTER TABLE tickets ADD COLUMN tipo TEXT NOT NULL DEFAULT 'OTRO'"
        )

    connection.commit()
    connection.close()


if __name__ == "__main__":
    init_db()
    print("Base de datos Cerberos inicializada correctamente.")
    print(f"Ubicación: {DATABASE}")
