import json
import os
import secrets
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta

from config import (
    CAPACIDAD_TOTAL,
    DATABASE_PATH,
    MONEDA,
    NOMBRE_PLAYA,
    TARIFA_POR_HORA_DEFECTO,
    TICKET_PREFIX,
    YAPE_QR_PATH,
)
from core.parking_math import (
    calcular_importe,
    porcentaje_ocupacion,
    promedio_redondeado,
    proyectar_ocupacion,
)


class DatabaseManager:
    """Local parking persistence and business rules for the desktop application."""

    ESTADOS_ABIERTOS = ("ACTIVO", "PENDIENTE_PAGO")
    METODOS_PAGO_INICIALES = ("EFECTIVO", "YAPE", "PLIN", "TARJETA")

    def __init__(self, database_path=DATABASE_PATH):
        self.database_path = str(database_path)
        folder = os.path.dirname(os.path.abspath(self.database_path))
        os.makedirs(folder, exist_ok=True)
        self.inicializar_schema()

    def importar_base_datos(self, source_path):
        """Replace local persistence with a validated database copy."""
        source_path = os.path.abspath(str(source_path))
        target_path = os.path.abspath(self.database_path)
        if source_path == target_path:
            raise ValueError("La base seleccionada ya es la base activa")
        if not os.path.isfile(source_path):
            raise ValueError("No se encontro el archivo de base de datos")
        try:
            conn = sqlite3.connect(source_path)
            try:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
            finally:
                conn.close()
        except sqlite3.DatabaseError as exc:
            raise ValueError("El archivo seleccionado no es una base SQLite valida") from exc
        if not {"vehiculos", "tickets"}.issubset(tables):
            raise ValueError("La base no contiene datos compatibles de OptiParking")

        folder = os.path.dirname(target_path)
        handle, temporary_path = tempfile.mkstemp(suffix=".db", dir=folder)
        os.close(handle)
        try:
            shutil.copy2(source_path, temporary_path)
            os.replace(temporary_path, target_path)
        finally:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        self.inicializar_schema()
        return target_path

    @contextmanager
    def obtener_conexion(self):
        conn = sqlite3.connect(self.database_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _crear_tabla_tickets(conn):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                id_ticket INTEGER PRIMARY KEY AUTOINCREMENT,
                id_vehiculo INTEGER NOT NULL REFERENCES vehiculos(id_vehiculo),
                nombre_playa TEXT NOT NULL,
                tipo_vehiculo TEXT NOT NULL DEFAULT 'AUTO',
                hora_ingreso TEXT NOT NULL,
                hora_salida TEXT,
                tiempo_total TEXT,
                monto_total REAL,
                tarifa_hora REAL NOT NULL,
                estado TEXT NOT NULL CHECK (
                    estado IN ('ACTIVO', 'PENDIENTE_PAGO', 'PAGADO', 'CERRADO', 'ANULADO')
                ),
                qr_token TEXT NOT NULL UNIQUE,
                qr_url TEXT NOT NULL,
                fecha_pago TEXT,
                metodo_pago TEXT,
                camara_entrada_id INTEGER REFERENCES camaras(id_camara),
                camara_salida_id INTEGER REFERENCES camaras(id_camara),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    def _migrar_tickets(self, conn):
        tabla = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tickets'"
        ).fetchone()
        if not tabla:
            self._crear_tabla_tickets(conn)
            return
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)")}
        requeridas = {"nombre_playa", "qr_url", "fecha_pago", "metodo_pago"}
        if requeridas.issubset(columns) and "PENDIENTE_PAGO" in tabla["sql"]:
            return

        conn.execute("DROP INDEX IF EXISTS idx_tickets_token")
        conn.execute("DROP INDEX IF EXISTS idx_tickets_vehiculo_estado")
        conn.execute("ALTER TABLE tickets RENAME TO tickets_legacy")
        self._crear_tabla_tickets(conn)

        nombre_expr = "COALESCE(nombre_playa, ?)" if "nombre_playa" in columns else "?"
        qr_expr = (
            "COALESCE(qr_url, ? || '/' || qr_token)"
            if "qr_url" in columns
            else "? || '/' || qr_token"
        )
        pago_expr = "fecha_pago" if "fecha_pago" in columns else "NULL"
        metodo_expr = "metodo_pago" if "metodo_pago" in columns else "NULL"
        conn.execute(
            f"""
            INSERT INTO tickets (
                id_ticket, id_vehiculo, nombre_playa, tipo_vehiculo, hora_ingreso,
                hora_salida, tiempo_total, monto_total, tarifa_hora, estado,
                qr_token, qr_url, fecha_pago, metodo_pago, camara_entrada_id,
                camara_salida_id, created_at
            )
            SELECT id_ticket, id_vehiculo, {nombre_expr}, tipo_vehiculo, hora_ingreso,
                hora_salida, tiempo_total, monto_total, tarifa_hora, estado,
                qr_token, {qr_expr}, {pago_expr}, {metodo_expr}, camara_entrada_id,
                camara_salida_id, created_at
            FROM tickets_legacy
            """,
            (NOMBRE_PLAYA, TICKET_PREFIX),
        )
        conn.execute("DROP TABLE tickets_legacy")

    def inicializar_schema(self):
        with self.obtener_conexion() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vehiculos (
                    id_vehiculo INTEGER PRIMARY KEY AUTOINCREMENT,
                    placa TEXT NOT NULL UNIQUE,
                    tipo_vehiculo TEXT NOT NULL DEFAULT 'AUTO',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS camaras (
                    id_camara INTEGER PRIMARY KEY AUTOINCREMENT,
                    nombre TEXT NOT NULL,
                    tipo TEXT NOT NULL CHECK (tipo IN ('ENTRADA', 'SALIDA', 'HIBRIDA')),
                    estado TEXT NOT NULL DEFAULT 'CONECTADA',
                    url_origen TEXT
                );

                CREATE TABLE IF NOT EXISTS tarifas (
                    id_tarifa INTEGER PRIMARY KEY AUTOINCREMENT,
                    tipo_vehiculo TEXT NOT NULL DEFAULT 'AUTO',
                    tarifa_hora REAL NOT NULL CHECK (tarifa_hora >= 0),
                    activa INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS usuarios (
                    id_usuario INTEGER PRIMARY KEY AUTOINCREMENT,
                    nombre TEXT NOT NULL UNIQUE,
                    rol TEXT NOT NULL CHECK (rol IN ('ADMINISTRADOR', 'OPERADOR', 'SUPERVISOR')),
                    activo INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS incidencias (
                    id_incidencia INTEGER PRIMARY KEY AUTOINCREMENT,
                    tipo TEXT NOT NULL,
                    descripcion TEXT NOT NULL,
                    placa TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    resuelta INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS configuraciones (
                    clave TEXT PRIMARY KEY,
                    valor TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            self._migrar_tickets(conn)
            conn.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_tickets_token ON tickets(qr_token);
                CREATE INDEX IF NOT EXISTS idx_tickets_vehiculo_estado
                    ON tickets(id_vehiculo, estado);
                """
            )
            conn.execute(
                """
                INSERT INTO camaras (id_camara, nombre, tipo, estado, url_origen)
                SELECT 1, 'Camara local de operador', 'HIBRIDA', 'CONECTADA', '0'
                WHERE NOT EXISTS (SELECT 1 FROM camaras WHERE id_camara = 1)
                """
            )
            conn.execute(
                """
                INSERT INTO tarifas (tipo_vehiculo, tarifa_hora, activa)
                SELECT 'AUTO', ?, 1
                WHERE NOT EXISTS (
                    SELECT 1 FROM tarifas WHERE tipo_vehiculo = 'AUTO' AND activa = 1
                )
                """,
                (TARIFA_POR_HORA_DEFECTO,),
            )
            conn.executemany(
                """
                INSERT OR IGNORE INTO usuarios (nombre, rol) VALUES (?, ?)
                """,
                [
                    ("Administrador", "ADMINISTRADOR"),
                    ("Operador Caja", "OPERADOR"),
                    ("Supervisor", "SUPERVISOR"),
                ],
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO configuraciones (clave, valor)
                VALUES ('capacidad_total', ?)
                """,
                (str(CAPACIDAD_TOTAL),),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO configuraciones (clave, valor)
                VALUES ('metodos_pago', ?)
                """,
                (json.dumps(self.METODOS_PAGO_INICIALES),),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO configuraciones (clave, valor)
                VALUES ('qr_pago_path', ?)
                """,
                (YAPE_QR_PATH,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO configuraciones (clave, valor)
                VALUES ('nombre_empresa', ?)
                """,
                (NOMBRE_PLAYA,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO configuraciones (clave, valor)
                VALUES ('logo_path', '')
                """
            )

    @staticmethod
    def normalizar_placa(placa):
        return "".join(c for c in placa.upper() if c.isalnum())

    @staticmethod
    def formatear_placa(placa):
        return f"{placa[:3]}-{placa[3:]}" if len(placa) == 6 else placa

    def registrar_o_obtener_vehiculo(self, conn, placa, tipo_vehiculo="AUTO"):
        row = conn.execute(
            "SELECT id_vehiculo FROM vehiculos WHERE placa = ?", (placa,)
        ).fetchone()
        if row:
            return row["id_vehiculo"]
        cursor = conn.execute(
            "INSERT INTO vehiculos (placa, tipo_vehiculo) VALUES (?, ?)",
            (placa, tipo_vehiculo),
        )
        return cursor.lastrowid

    def obtener_tarifa_activa(self, tipo_vehiculo="AUTO"):
        with self.obtener_conexion() as conn:
            row = conn.execute(
                """
                SELECT tarifa_hora FROM tarifas
                WHERE tipo_vehiculo = ? AND activa = 1
                ORDER BY updated_at DESC, id_tarifa DESC LIMIT 1
                """,
                (tipo_vehiculo,),
            ).fetchone()
        return float(row["tarifa_hora"]) if row else TARIFA_POR_HORA_DEFECTO

    def actualizar_tarifa(self, tarifa_hora, tipo_vehiculo="AUTO"):
        tarifa_hora = float(tarifa_hora)
        if tarifa_hora < 0:
            raise ValueError("La tarifa no puede ser negativa")
        with self.obtener_conexion() as conn:
            conn.execute(
                "UPDATE tarifas SET activa = 0 WHERE tipo_vehiculo = ? AND activa = 1",
                (tipo_vehiculo,),
            )
            conn.execute(
                "INSERT INTO tarifas (tipo_vehiculo, tarifa_hora) VALUES (?, ?)",
                (tipo_vehiculo, tarifa_hora),
            )
        return {"tipoVehiculo": tipo_vehiculo, "tarifaHora": tarifa_hora, "moneda": MONEDA}

    def procesar_entrada(
        self,
        placa,
        id_camara=1,
        tipo_vehiculo="AUTO",
        tarifa_actual=None,
        nombre_playa=None,
    ):
        placa = self.normalizar_placa(placa)
        if len(placa) != 6:
            return False, "La placa debe contener 6 caracteres alfanumericos"
        tarifa = (
            float(tarifa_actual)
            if tarifa_actual is not None
            else self.obtener_tarifa_activa(tipo_vehiculo)
        )
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        token = secrets.token_urlsafe(18)
        qr_url = f"{TICKET_PREFIX}/{token}"
        nombre_playa = nombre_playa or self.obtener_nombre_empresa()
        capacidad_total = self.obtener_capacidad_total()
        with self.obtener_conexion() as conn:
            activos = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE estado = 'ACTIVO'"
            ).fetchone()[0]
            if activos >= capacidad_total:
                return False, "ESTACIONAMIENTO LLENO: no hay espacios disponibles"
            vehiculo_id = self.registrar_o_obtener_vehiculo(conn, placa, tipo_vehiculo)
            activo = conn.execute(
                """
                SELECT id_ticket FROM tickets
                WHERE id_vehiculo = ? AND estado IN ('ACTIVO', 'PENDIENTE_PAGO')
                """,
                (vehiculo_id,),
            ).fetchone()
            if activo:
                conn.execute(
                    """
                    INSERT INTO incidencias (tipo, descripcion, placa, created_at)
                    VALUES ('PLACA_DUPLICADA', 'Intento de ingreso con ticket abierto', ?, ?)
                    """,
                    (placa, ahora),
                )
                return False, "Vehiculo ya se encuentra dentro o pendiente de pago"
            conn.execute(
                """
                INSERT INTO tickets (
                    id_vehiculo, nombre_playa, tipo_vehiculo, hora_ingreso,
                    tarifa_hora, estado, qr_token, qr_url, camara_entrada_id
                ) VALUES (?, ?, ?, ?, ?, 'ACTIVO', ?, ?, ?)
                """,
                (vehiculo_id, nombre_playa, tipo_vehiculo, ahora, tarifa, token, qr_url, id_camara),
            )
        return True, self.obtener_ticket_por_token(token)

    def _serializar_ticket(self, row):
        tiempo, monto = calcular_importe(row["hora_ingreso"], row["tarifa_hora"])
        if row["estado"] != "ACTIVO":
            tiempo = row["tiempo_total"] or tiempo
            monto = float(row["monto_total"] or 0)
        return {
            "ticketId": row["id_ticket"],
            "id_ingreso": row["id_ticket"],
            "nombrePlaya": row["nombre_playa"],
            "placa": self.formatear_placa(row["placa"]),
            "tipoVehiculo": row["tipo_vehiculo"],
            "entrada": row["hora_ingreso"],
            "salida": row["hora_salida"],
            "tiempo": tiempo,
            "monto": monto,
            "tarifaHora": float(row["tarifa_hora"]),
            "moneda": MONEDA,
            "estado": row["estado"],
            "qrToken": row["qr_token"],
            "urlConsulta": row["qr_url"],
            "pdfUrl": f"{row['qr_url']}/pdf",
            "fechaPago": row["fecha_pago"],
            "metodoPago": row["metodo_pago"],
        }

    def obtener_ticket_por_token(self, token):
        with self.obtener_conexion() as conn:
            row = conn.execute(
                """
                SELECT t.*, v.placa FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.qr_token = ?
                """,
                (token,),
            ).fetchone()
        return self._serializar_ticket(row) if row else None

    def registrar_salida_detectada(self, placa, id_camara=1):
        placa = self.normalizar_placa(placa)
        with self.obtener_conexion() as conn:
            row = conn.execute(
                """
                SELECT t.*, v.placa FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE v.placa = ? AND t.estado IN ('ACTIVO', 'PENDIENTE_PAGO')
                ORDER BY t.hora_ingreso DESC LIMIT 1
                """,
                (placa,),
            ).fetchone()
            if not row:
                ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                conn.execute(
                    """
                    INSERT INTO incidencias (tipo, descripcion, placa, created_at)
                    VALUES ('SALIDA_SIN_INGRESO', 'No existe un ingreso activo para la salida detectada', ?, ?)
                    """,
                    (placa, ahora),
                )
                return False, "No registra ingreso activo o pago pendiente"
            if row["estado"] == "ACTIVO":
                salida_dt = datetime.now()
                tiempo, monto = calcular_importe(
                    row["hora_ingreso"], row["tarifa_hora"], salida_dt
                )
                conn.execute(
                    """
                    UPDATE tickets SET hora_salida = ?, tiempo_total = ?, monto_total = ?,
                        estado = 'PENDIENTE_PAGO', camara_salida_id = ?
                    WHERE id_ticket = ?
                    """,
                    (
                        salida_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        tiempo,
                        monto,
                        id_camara,
                        row["id_ticket"],
                    ),
                )
                token = row["qr_token"]
            else:
                token = row["qr_token"]
        return True, self.obtener_ticket_por_token(token)

    def calcular_monto_temporal(self, placa, tarifa_actual=None):
        return self.registrar_salida_detectada(placa)

    def registrar_pago(self, id_ticket, metodo_pago="EFECTIVO"):
        metodo_pago = str(metodo_pago or "EFECTIVO").upper()
        with self.obtener_conexion() as conn:
            row = conn.execute(
                "SELECT qr_token FROM tickets WHERE id_ticket = ? AND estado = 'PENDIENTE_PAGO'",
                (id_ticket,),
            ).fetchone()
            if not row:
                return False, "Ticket no esta pendiente de pago"
            conn.execute(
                """
                UPDATE tickets SET estado = 'PAGADO', fecha_pago = ?, metodo_pago = ?
                WHERE id_ticket = ?
                """,
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), metodo_pago, id_ticket),
            )
            token = row["qr_token"]
        return True, self.obtener_ticket_por_token(token)

    def registrar_salida_confirmada(
        self, id_ingreso, tiempo_total=None, monto_pagado=None, id_camara=1, metodo_pago="EFECTIVO"
    ):
        with self.obtener_conexion() as conn:
            pendiente = conn.execute(
                "SELECT qr_token FROM tickets WHERE id_ticket = ? AND estado = 'PENDIENTE_PAGO'",
                (id_ingreso,),
            ).fetchone()
            activo = conn.execute(
                "SELECT t.*, v.placa FROM tickets t JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo "
                "WHERE t.id_ticket = ? AND t.estado = 'ACTIVO'",
                (id_ingreso,),
            ).fetchone()
        if activo:
            self.registrar_salida_detectada(activo["placa"], id_camara)
        ok, _ = self.registrar_pago(id_ingreso, metodo_pago)
        return ok

    def obtener_ultimos_movimientos(self, limite=15):
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                """
                SELECT v.placa, t.hora_ingreso, COALESCE(t.hora_salida, '-'),
                       COALESCE(t.tiempo_total, 'En curso...'),
                       CASE WHEN t.monto_total IS NULL THEN '-' ELSE ? || printf('%.2f', t.monto_total) END
                FROM tickets t JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                ORDER BY t.hora_ingreso DESC LIMIT ?
                """,
                (MONEDA + " ", limite),
            ).fetchall()
        return [tuple(row) for row in rows]

    def obtener_historial(self, placa):
        placa = self.normalizar_placa(placa)
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                """
                SELECT t.*, v.placa FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE v.placa = ? ORDER BY t.hora_ingreso DESC
                """,
                (placa,),
            ).fetchall()
        return [self._serializar_ticket(row) for row in rows]

    def obtener_camaras(self):
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                "SELECT id_camara, nombre, tipo, estado, url_origen FROM camaras ORDER BY id_camara"
            ).fetchall()
        return [dict(row) for row in rows]

    def registrar_camara(self, nombre, tipo="HIBRIDA", estado="CONECTADA", url_origen=None):
        tipo = tipo.upper()
        if tipo not in {"ENTRADA", "SALIDA", "HIBRIDA"}:
            raise ValueError("Tipo de camara invalido")
        with self.obtener_conexion() as conn:
            cursor = conn.execute(
                "INSERT INTO camaras (nombre, tipo, estado, url_origen) VALUES (?, ?, ?, ?)",
                (nombre, tipo, estado.upper(), url_origen),
            )
            camara_id = cursor.lastrowid
        return {
            "id_camara": camara_id,
            "nombre": nombre,
            "tipo": tipo,
            "estado": estado.upper(),
            "url_origen": url_origen,
        }

    def configurar_camara_local(self, indice, rol, estado="DISPONIBLE"):
        tipo = str(rol).upper()
        if tipo not in {"ENTRADA", "SALIDA", "HIBRIDA"}:
            raise ValueError("Rol de camara invalido")
        with self.obtener_conexion() as conn:
            conn.execute(
                """
                UPDATE camaras
                SET nombre = ?, tipo = ?, estado = ?, url_origen = ?
                WHERE id_camara = 1
                """,
                (f"Camara local {indice}", tipo, estado.upper(), str(indice)),
            )
        return self.obtener_camaras()[0]

    def obtener_tarifas(self):
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                """
                SELECT id_tarifa, tipo_vehiculo, tarifa_hora, activa, updated_at
                FROM tarifas ORDER BY updated_at DESC, id_tarifa DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def obtener_capacidad_total(self):
        with self.obtener_conexion() as conn:
            row = conn.execute(
                "SELECT valor FROM configuraciones WHERE clave = 'capacidad_total'"
            ).fetchone()
        return int(row["valor"]) if row else CAPACIDAD_TOTAL

    def actualizar_capacidad_total(self, capacidad):
        capacidad = int(capacidad)
        if capacidad <= 0:
            raise ValueError("La cantidad de espacios debe ser mayor a cero")
        with self.obtener_conexion() as conn:
            conn.execute(
                """
                INSERT INTO configuraciones (clave, valor, updated_at)
                VALUES ('capacidad_total', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(clave) DO UPDATE SET
                    valor = excluded.valor,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (str(capacidad),),
            )
        return capacidad

    def obtener_configuracion(self, clave, valor_predeterminado=None):
        with self.obtener_conexion() as conn:
            row = conn.execute(
                "SELECT valor FROM configuraciones WHERE clave = ?", (clave,)
            ).fetchone()
        return row["valor"] if row else valor_predeterminado

    def actualizar_configuracion(self, clave, valor):
        with self.obtener_conexion() as conn:
            conn.execute(
                """
                INSERT INTO configuraciones (clave, valor, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(clave) DO UPDATE SET
                    valor = excluded.valor,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (clave, str(valor)),
            )
        return str(valor)

    def obtener_metodos_pago(self):
        raw_value = self.obtener_configuracion(
            "metodos_pago", json.dumps(self.METODOS_PAGO_INICIALES)
        )
        try:
            configured = json.loads(raw_value)
        except (TypeError, ValueError):
            configured = list(self.METODOS_PAGO_INICIALES)
        methods = []
        for value in configured:
            method = str(value).strip().upper()
            if method and method not in methods:
                methods.append(method)
        return methods or list(self.METODOS_PAGO_INICIALES)

    def actualizar_metodos_pago(self, metodos):
        normalized = []
        for value in metodos:
            method = str(value).strip().upper()
            if method and method not in normalized:
                normalized.append(method)
        if not normalized:
            raise ValueError("Debe existir por lo menos un metodo de pago")
        self.actualizar_configuracion("metodos_pago", json.dumps(normalized))
        return normalized

    def agregar_metodo_pago(self, metodo):
        method = str(metodo or "").strip().upper()
        if not method:
            raise ValueError("Ingrese un metodo de pago")
        if len(method) > 30:
            raise ValueError("El metodo de pago es demasiado largo")
        methods = self.obtener_metodos_pago()
        if method in methods:
            raise ValueError("Ese metodo de pago ya existe")
        return self.actualizar_metodos_pago(methods + [method])

    def eliminar_metodo_pago(self, metodo):
        method = str(metodo or "").strip().upper()
        methods = [value for value in self.obtener_metodos_pago() if value != method]
        return self.actualizar_metodos_pago(methods)

    def obtener_qr_pago(self):
        return self.obtener_configuracion("qr_pago_path", YAPE_QR_PATH)

    def actualizar_qr_pago(self, qr_path):
        qr_path = os.path.abspath(str(qr_path))
        if not os.path.isfile(qr_path):
            raise ValueError("No se encontro la imagen QR seleccionada")
        return self.actualizar_configuracion("qr_pago_path", qr_path)

    def obtener_nombre_empresa(self):
        return self.obtener_configuracion("nombre_empresa", NOMBRE_PLAYA)

    def actualizar_nombre_empresa(self, nombre):
        nombre = str(nombre or "").strip()
        if len(nombre) < 3:
            raise ValueError("Ingrese un nombre de empresa valido")
        if len(nombre) > 80:
            raise ValueError("El nombre de empresa es demasiado largo")
        return self.actualizar_configuracion("nombre_empresa", nombre)

    def obtener_logo(self):
        return self.obtener_configuracion("logo_path", "")

    def actualizar_logo(self, logo_path):
        logo_path = os.path.abspath(str(logo_path))
        if not os.path.isfile(logo_path):
            raise ValueError("No se encontro el logo seleccionado")
        return self.actualizar_configuracion("logo_path", logo_path)

    def quitar_logo(self):
        return self.actualizar_configuracion("logo_path", "")

    def obtener_resumen(self):
        with self.obtener_conexion() as conn:
            activos = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE estado = 'ACTIVO'"
            ).fetchone()[0]
            pendientes = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE estado = 'PENDIENTE_PAGO'"
            ).fetchone()[0]
            total = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            recaudado = conn.execute(
                "SELECT COALESCE(SUM(monto_total), 0) FROM tickets WHERE estado = 'PAGADO'"
            ).fetchone()[0]
        return {
            "activos": activos,
            "pendientes": pendientes,
            "visitas": total,
            "recaudado": float(recaudado),
        }

    def obtener_analitica(self):
        capacidad_total = self.obtener_capacidad_total()
        ahora = datetime.now()
        inicio_hoy = ahora.strftime("%Y-%m-%d 00:00:00")
        fin_hoy = (ahora + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        desde_hora = (ahora - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        with self.obtener_conexion() as conn:
            activos = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE estado = 'ACTIVO'"
            ).fetchone()[0]
            ingresos_hoy = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE hora_ingreso >= ? AND hora_ingreso < ?",
                (inicio_hoy, fin_hoy),
            ).fetchone()[0]
            ingresos_ultima_hora = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE hora_ingreso >= ?", (desde_hora,)
            ).fetchone()[0]
            salidas_ultima_hora = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE hora_salida >= ?", (desde_hora,)
            ).fetchone()[0]
            ingresos_monetarios = conn.execute(
                """
                SELECT COALESCE(SUM(monto_total), 0) FROM tickets
                WHERE estado = 'PAGADO' AND fecha_pago >= ? AND fecha_pago < ?
                """,
                (inicio_hoy, fin_hoy),
            ).fetchone()[0]
            camaras_activas = conn.execute(
                "SELECT COUNT(*) FROM camaras WHERE estado = 'CONECTADA'"
            ).fetchone()[0]
            por_hora = conn.execute(
                """
                SELECT substr(hora_ingreso, 12, 2) AS hora, COUNT(*) AS total
                FROM tickets WHERE hora_ingreso >= ? AND hora_ingreso < ?
                GROUP BY hora ORDER BY hora
                """,
                (inicio_hoy, fin_hoy),
            ).fetchall()
            ingresos_por_hora = conn.execute(
                """
                SELECT substr(fecha_pago, 12, 2) AS hora, COALESCE(SUM(monto_total), 0) AS monto
                FROM tickets
                WHERE estado = 'PAGADO' AND fecha_pago >= ? AND fecha_pago < ?
                GROUP BY hora ORDER BY hora
                """,
                (inicio_hoy, fin_hoy),
            ).fetchall()
            pico = conn.execute(
                """
                SELECT substr(hora_ingreso, 12, 2) AS hora, COUNT(*) AS total
                FROM tickets GROUP BY hora ORDER BY total DESC, hora ASC LIMIT 1
                """
            ).fetchone()
            frecuentes = conn.execute(
                """
                SELECT v.placa, COUNT(*) AS visitas
                FROM tickets t JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                GROUP BY v.placa ORDER BY visitas DESC, v.placa ASC LIMIT 5
                """
            ).fetchall()
            concluidos = conn.execute(
                "SELECT hora_ingreso, hora_salida FROM tickets WHERE hora_salida IS NOT NULL"
            ).fetchall()

        minutos = []
        for ticket in concluidos:
            entrada = datetime.strptime(ticket["hora_ingreso"], "%Y-%m-%d %H:%M:%S")
            salida = datetime.strptime(ticket["hora_salida"], "%Y-%m-%d %H:%M:%S")
            minutos.append(max(1, int((salida - entrada).total_seconds() / 60)))
        permanencia = promedio_redondeado(minutos)
        ocupacion_estimada = proyectar_ocupacion(
            activos, ingresos_ultima_hora, salidas_ultima_hora, capacidad_total
        )
        disponibles = max(0, capacidad_total - activos)
        disponibles_estimados = max(0, capacidad_total - ocupacion_estimada)
        saturacion = porcentaje_ocupacion(activos, capacidad_total)
        saturacion_estimada = porcentaje_ocupacion(ocupacion_estimada, capacidad_total)
        return {
            "capacidad": capacidad_total,
            "ocupados": activos,
            "disponibles": disponibles,
            "disponiblesEstimados": disponibles_estimados,
            "saturacion": saturacion,
            "saturacionEstimada": saturacion_estimada,
            "ingresosHoy": ingresos_hoy,
            "ingresosMonetariosHoy": float(ingresos_monetarios),
            "permanenciaPromedioMin": permanencia,
            "camarasActivas": camaras_activas,
            "flujoUltimaHora": ingresos_ultima_hora,
            "entradasUltimaHora": ingresos_ultima_hora,
            "salidasUltimaHora": salidas_ultima_hora,
            "horaPico": f"{pico['hora']}:00" if pico else "Sin datos",
            "vehiculosPorHora": [
                {"hora": f"{row['hora']}:00", "total": row["total"]} for row in por_hora
            ],
            "ingresosPorHora": [
                {"hora": f"{row['hora']}:00", "monto": float(row["monto"])}
                for row in ingresos_por_hora
            ],
            "vehiculosFrecuentes": [
                {"placa": self.formatear_placa(row["placa"]), "visitas": row["visitas"]}
                for row in frecuentes
            ],
        }

    def registrar_incidencia(self, tipo, descripcion, placa=None):
        with self.obtener_conexion() as conn:
            conn.execute(
                "INSERT INTO incidencias (tipo, descripcion, placa, created_at) VALUES (?, ?, ?, ?)",
                (
                    tipo,
                    descripcion,
                    self.normalizar_placa(placa) if placa else None,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )

    @staticmethod
    def _limites_periodo(periodo, ahora=None):
        ahora = ahora or datetime.now()
        if periodo == "hoy":
            inicio = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
        elif periodo == "semana":
            inicio = (ahora - timedelta(days=ahora.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        elif periodo == "mes":
            inicio = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        elif periodo == "anio":
            inicio = ahora.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            raise ValueError("Periodo no valido")
        return inicio.strftime("%Y-%m-%d %H:%M:%S"), ahora.strftime("%Y-%m-%d %H:%M:%S")

    def obtener_caja(self):
        totales = {}
        with self.obtener_conexion() as conn:
            for periodo in ("hoy", "semana", "mes", "anio"):
                inicio, fin = self._limites_periodo(periodo)
                totales[periodo] = float(
                    conn.execute(
                        """
                        SELECT COALESCE(SUM(monto_total), 0) FROM tickets
                        WHERE estado = 'PAGADO' AND fecha_pago >= ? AND fecha_pago <= ?
                        """,
                        (inicio, fin),
                    ).fetchone()[0]
                )
            pendientes = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(monto_total), 0) FROM tickets WHERE estado = 'PENDIENTE_PAGO'"
            ).fetchone()
            completados = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(monto_total), 0) FROM tickets WHERE estado = 'PAGADO'"
            ).fetchone()
            vehiculos = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            efectivo = conn.execute(
                """
                SELECT COALESCE(SUM(monto_total), 0) FROM tickets
                WHERE estado = 'PAGADO' AND metodo_pago = 'EFECTIVO'
                """
            ).fetchone()[0]
            tipos = conn.execute(
                """
                SELECT tipo_vehiculo, COUNT(*) AS tickets, COALESCE(SUM(monto_total), 0) AS monto
                FROM tickets WHERE estado = 'PAGADO'
                GROUP BY tipo_vehiculo ORDER BY monto DESC
                """
            ).fetchall()
        promedio = float(completados[1]) / completados[0] if completados[0] else 0
        return {
            "ingresosDiarios": totales["hoy"],
            "ingresosSemanales": totales["semana"],
            "ingresosMensuales": totales["mes"],
            "ingresosAnuales": totales["anio"],
            "pagosPendientes": pendientes[0],
            "montoPendiente": float(pendientes[1]),
            "pagosCompletados": completados[0],
            "totalVehiculos": vehiculos,
            "efectivoTotal": float(efectivo),
            "promedioVehiculo": promedio,
            "ingresosPorTipo": [
                {"tipo": row["tipo_vehiculo"], "tickets": row["tickets"], "monto": float(row["monto"])}
                for row in tipos
            ],
        }

    def obtener_tickets_reporte(self, fecha_inicio=None, fecha_fin=None):
        fecha_inicio = fecha_inicio or datetime.now().strftime("%Y-%m-%d")
        fecha_fin = fecha_fin or fecha_inicio
        inicio = f"{fecha_inicio} 00:00:00"
        fin = f"{fecha_fin} 23:59:59"
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                """
                SELECT t.*, v.placa FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.hora_ingreso >= ? AND t.hora_ingreso <= ?
                ORDER BY t.hora_ingreso
                """,
                (inicio, fin),
            ).fetchall()
        return [self._serializar_ticket(row) for row in rows]

    def obtener_reporte(self, fecha_inicio=None, fecha_fin=None):
        fecha_inicio = fecha_inicio or datetime.now().strftime("%Y-%m-%d")
        fecha_fin = fecha_fin or fecha_inicio
        if fecha_fin < fecha_inicio:
            raise ValueError("La fecha final no puede ser menor a la inicial")
        capacidad_total = self.obtener_capacidad_total()
        tickets = self.obtener_tickets_reporte(fecha_inicio, fecha_fin)
        pagados = [ticket for ticket in tickets if ticket["estado"] == "PAGADO"]
        pendientes = [ticket for ticket in tickets if ticket["estado"] == "PENDIENTE_PAGO"]
        salidos = [ticket for ticket in tickets if ticket["salida"]]
        duraciones = []
        conteo_hora = {}
        for ticket in tickets:
            hora = ticket["entrada"][11:13]
            conteo_hora[hora] = conteo_hora.get(hora, 0) + 1
            if ticket["salida"]:
                entrada = datetime.strptime(ticket["entrada"], "%Y-%m-%d %H:%M:%S")
                salida = datetime.strptime(ticket["salida"], "%Y-%m-%d %H:%M:%S")
                duraciones.append(max(1, int((salida - entrada).total_seconds() / 60)))
        pico = max(conteo_hora, key=conteo_hora.get) if conteo_hora else None
        max_concurrentes = 0
        concurrentes = 0
        eventos = []
        for ticket in tickets:
            eventos.append((ticket["entrada"], 1))
            if ticket["salida"]:
                eventos.append((ticket["salida"], -1))
        for _, delta in sorted(eventos, key=lambda event: (event[0], -event[1])):
            concurrentes += delta
            max_concurrentes = max(max_concurrentes, concurrentes)
        ocupacion_por_hora = []
        for hora in range(24):
            inicio_hora = datetime.strptime(f"{fecha_inicio} {hora:02d}:00:00", "%Y-%m-%d %H:%M:%S")
            fin_hora = inicio_hora + timedelta(hours=1)
            ocupados = 0
            for ticket in tickets:
                entrada = datetime.strptime(ticket["entrada"], "%Y-%m-%d %H:%M:%S")
                salida = (
                    datetime.strptime(ticket["salida"], "%Y-%m-%d %H:%M:%S")
                    if ticket["salida"]
                    else fin_hora
                )
                if entrada < fin_hora and salida >= inicio_hora:
                    ocupados += 1
            if ocupados:
                ocupacion_por_hora.append({"hora": f"{hora:02d}:00", "total": ocupados})
        if fecha_inicio != fecha_fin:
            por_dia = {}
            for ticket in tickets:
                dia = ticket["entrada"][:10]
                por_dia[dia] = por_dia.get(dia, 0) + 1
            ocupacion_por_hora = [
                {"hora": dia, "total": total}
                for dia, total in sorted(por_dia.items())
            ]
        with self.obtener_conexion() as conn:
            incidencias = conn.execute(
                """
                SELECT tipo, descripcion, placa FROM incidencias
                WHERE created_at >= ? AND created_at <= ? ORDER BY created_at DESC
                """,
                (f"{fecha_inicio} 00:00:00", f"{fecha_fin} 23:59:59"),
            ).fetchall()
        periodo = fecha_inicio if fecha_inicio == fecha_fin else f"{fecha_inicio}_a_{fecha_fin}"
        return {
            "fecha": periodo,
            "fechaInicio": fecha_inicio,
            "fechaFin": fecha_fin,
            "operador": "Operador Caja",
            "nombreEmpresa": self.obtener_nombre_empresa(),
            "logoPath": self.obtener_logo(),
            "tickets": tickets,
            "ingresosTotales": round(sum(ticket["monto"] for ticket in pagados), 2),
            "vehiculosIngresados": len(tickets),
            "vehiculosSalidos": len(salidos),
            "pagosPendientes": len(pendientes),
            "tiempoPromedioMin": promedio_redondeado(duraciones),
            "tiempoMinimoMin": min(duraciones) if duraciones else 0,
            "tiempoMaximoMin": max(duraciones) if duraciones else 0,
            "horaPico": f"{pico}:00 - {int(pico) + 1:02d}:00" if pico else "Sin datos",
            "ocupacionMaxima": porcentaje_ocupacion(max_concurrentes, capacidad_total),
            "vehiculosPorHora": [
                {"hora": f"{hora}:00", "total": total}
                for hora, total in sorted(conteo_hora.items())
            ],
            "ocupacionPorHora": ocupacion_por_hora,
            "incidencias": [dict(row) for row in incidencias],
        }

    def obtener_reporte_diario(self, fecha=None):
        return self.obtener_reporte(fecha, fecha)

    def obtener_rankings(self):
        with self.obtener_conexion() as conn:
            frecuentes = conn.execute(
                """
                SELECT v.placa, COUNT(*) AS valor FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                GROUP BY v.placa ORDER BY valor DESC LIMIT 10
                """
            ).fetchall()
            nocturnos = conn.execute(
                """
                SELECT v.placa, COUNT(*) AS valor FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE CAST(substr(t.hora_ingreso, 12, 2) AS INTEGER) >= 20
                   OR CAST(substr(t.hora_ingreso, 12, 2) AS INTEGER) < 6
                GROUP BY v.placa ORDER BY valor DESC LIMIT 10
                """
            ).fetchall()
            permanencia = conn.execute(
                """
                SELECT v.placa,
                       CAST((julianday(t.hora_salida) - julianday(t.hora_ingreso)) * 1440 AS INTEGER) AS valor
                FROM tickets t JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.hora_salida IS NOT NULL ORDER BY valor DESC LIMIT 10
                """
            ).fetchall()
            ingresos = conn.execute(
                """
                SELECT v.placa, ROUND(SUM(t.monto_total), 2) AS valor
                FROM tickets t JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.estado = 'PAGADO' GROUP BY v.placa ORDER BY valor DESC LIMIT 10
                """
            ).fetchall()
        convertir = lambda rows: [
            {"placa": self.formatear_placa(row["placa"]), "valor": row["valor"]} for row in rows
        ]
        permanencia_formateada = [
            {"placa": self.formatear_placa(row["placa"]), "valor": max(1, row["valor"])}
            for row in permanencia
        ]
        return {
            "frecuentes": convertir(frecuentes),
            "nocturnos": convertir(nocturnos),
            "permanencia": permanencia_formateada,
            "ingresos": convertir(ingresos),
        }

    def obtener_alertas(self):
        alertas = []
        ahora = datetime.now()
        with self.obtener_conexion() as conn:
            pendientes = conn.execute(
                """
                SELECT v.placa, t.monto_total FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.estado = 'PENDIENTE_PAGO'
                """
            ).fetchall()
            prolongados = conn.execute(
                """
                SELECT v.placa, t.hora_ingreso FROM tickets t
                JOIN vehiculos v ON v.id_vehiculo = t.id_vehiculo
                WHERE t.estado = 'ACTIVO'
                """
            ).fetchall()
            incidencias = conn.execute(
                """
                SELECT tipo, descripcion, placa, created_at FROM incidencias
                WHERE resuelta = 0 ORDER BY created_at DESC LIMIT 10
                """
            ).fetchall()
            desconectadas = conn.execute(
                "SELECT nombre FROM camaras WHERE estado <> 'CONECTADA'"
            ).fetchall()
        for item in pendientes:
            alertas.append({"nivel": "MEDIA", "tipo": "PAGO_PENDIENTE", "mensaje": f"{self.formatear_placa(item['placa'])} debe {MONEDA} {float(item['monto_total']):.2f}"})
        for item in prolongados:
            ingreso = datetime.strptime(item["hora_ingreso"], "%Y-%m-%d %H:%M:%S")
            if ahora - ingreso > timedelta(hours=24):
                alertas.append({"nivel": "ALTA", "tipo": "PERMANENCIA_EXCEDIDA", "mensaje": f"{self.formatear_placa(item['placa'])} supera 24 horas"})
        for item in incidencias:
            placa = f" ({self.formatear_placa(item['placa'])})" if item["placa"] else ""
            alertas.append({"nivel": "ALTA", "tipo": item["tipo"], "mensaje": item["descripcion"] + placa})
        for item in desconectadas:
            alertas.append({"nivel": "ALTA", "tipo": "CAMARA_DESCONECTADA", "mensaje": item["nombre"]})
        analitica = self.obtener_analitica()
        if analitica["saturacion"] >= 90:
            alertas.append({"nivel": "ALTA", "tipo": "OCUPACION_CRITICA", "mensaje": f"Ocupacion al {analitica['saturacion']}%"})
        return alertas

    def obtener_usuarios(self):
        with self.obtener_conexion() as conn:
            rows = conn.execute(
                "SELECT id_usuario, nombre, rol, activo FROM usuarios ORDER BY id_usuario"
            ).fetchall()
        return [dict(row) for row in rows]
