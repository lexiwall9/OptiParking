import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime

from config import YAPE_QR_PATH
from core.parking_math import calcular_importe, porcentaje_ocupacion, proyectar_ocupacion
from ui.database_manager import DatabaseManager
from ui.report_generator import ReportGenerator
from ui.ticket_generator import TicketGenerator


class ParkingFlowTests(unittest.TestCase):
    def setUp(self):
        handle, self.database_path = tempfile.mkstemp(suffix=".db", dir=".")
        os.close(handle)
        self.db = DatabaseManager(self.database_path)
        self.generated_files = []
        self.report_dir = tempfile.mkdtemp(dir=".")
        self.original_report_dir = ReportGenerator.OUTPUT_DIR
        ReportGenerator.OUTPUT_DIR = self.report_dir

    def tearDown(self):
        ReportGenerator.OUTPUT_DIR = self.original_report_dir
        os.remove(self.database_path)
        for path in self.generated_files:
            if path and path.startswith("tickets_qr") and os.path.exists(path):
                os.remove(path)
        shutil.rmtree(self.report_dir)

    def test_ingreso_ticket_qr_salida_e_historial(self):
        ok, ticket = self.db.procesar_entrada("ABC-123", tarifa_actual=6)
        self.assertTrue(ok)
        self.assertEqual("ACTIVO", ticket["estado"])
        self.assertIn("OPTIPARKING://ticket/", ticket["urlConsulta"])
        self.assertEqual("OptiParking Arequipa", ticket["nombrePlaya"])

        self.generated_files = list(TicketGenerator.generar_ticket(ticket))
        self.assertEqual(YAPE_QR_PATH, self.generated_files[0])
        self.assertIsNone(self.generated_files[1])
        self.assertTrue(self.generated_files[2].endswith(".pdf"))
        self.assertTrue(os.path.exists(self.generated_files[2]))

        duplicado, mensaje = self.db.procesar_entrada("ABC123")
        self.assertFalse(duplicado)
        self.assertIn("dentro", mensaje)

        pendiente, salida = self.db.registrar_salida_detectada("ABC-123")
        self.assertTrue(pendiente)
        self.assertEqual("PENDIENTE_PAGO", salida["estado"])

        pagado, final = self.db.registrar_pago(ticket["ticketId"], "YAPE")
        self.assertTrue(pagado)
        self.assertEqual("YAPE", final["metodoPago"])
        cerrado = self.db.obtener_ticket_por_token(ticket["qrToken"])
        self.assertEqual("PAGADO", cerrado["estado"])
        self.assertIsNotNone(cerrado["fechaPago"])
        self.assertGreaterEqual(cerrado["monto"], 0.1)
        self.assertEqual(1, len(self.db.obtener_historial("ABC-123")))
        caja = self.db.obtener_caja()
        self.assertEqual(1, caja["pagosCompletados"])
        self.assertGreater(caja["ingresosDiarios"], 0)

        reporte = self.db.obtener_reporte_diario()
        pdf_path = ReportGenerator.generar_pdf_diario(reporte)
        csv_path = ReportGenerator.generar_csv_tickets(reporte["tickets"], reporte["fecha"])
        excel_path = ReportGenerator.generar_excel_reporte(reporte)
        self.assertTrue(os.path.exists(pdf_path))
        self.assertTrue(os.path.exists(csv_path))
        self.assertTrue(os.path.exists(excel_path))

    def test_tarifa_actualizable_y_camaras(self):
        tarifa = self.db.actualizar_tarifa(8.5)
        self.assertEqual(8.5, tarifa["tarifaHora"])
        camara = self.db.registrar_camara("Porton salida", "SALIDA")
        self.assertEqual("SALIDA", camara["tipo"])
        self.assertEqual(2, len(self.db.obtener_camaras()))
        self.db.configurar_camara_local(2, "ENTRADA", "CONECTADA")
        local = self.db.obtener_camaras()[0]
        self.assertEqual("ENTRADA", local["tipo"])
        self.assertEqual("2", local["url_origen"])

    def test_configura_metodos_de_pago_y_qr(self):
        self.assertEqual(
            ["EFECTIVO", "YAPE", "PLIN", "TARJETA"],
            self.db.obtener_metodos_pago(),
        )
        self.db.agregar_metodo_pago("transferencia")
        self.db.eliminar_metodo_pago("PLIN")
        self.assertEqual(
            ["EFECTIVO", "YAPE", "TARJETA", "TRANSFERENCIA"],
            self.db.obtener_metodos_pago(),
        )
        self.assertEqual(
            os.path.abspath(YAPE_QR_PATH),
            self.db.actualizar_qr_pago(YAPE_QR_PATH),
        )
        self.assertEqual(os.path.abspath(YAPE_QR_PATH), self.db.obtener_qr_pago())

    def test_capacidad_configurable_y_reporte_por_rango(self):
        self.assertEqual(40, self.db.obtener_capacidad_total())
        self.db.actualizar_capacidad_total(65)
        self.assertEqual(65, self.db.obtener_analitica()["capacidad"])
        self.db.procesar_entrada("RNG-001")
        today = datetime.now().strftime("%Y-%m-%d")
        reporte = self.db.obtener_reporte(today, today)
        self.assertEqual(today, reporte["fechaInicio"])
        self.assertEqual(1, reporte["vehiculosIngresados"])

    def test_rechaza_ingreso_al_completar_aforo(self):
        self.db.actualizar_capacidad_total(1)
        ok, _ = self.db.procesar_entrada("UNO-001")
        rechazado, mensaje = self.db.procesar_entrada("DOS-002")
        self.assertTrue(ok)
        self.assertFalse(rechazado)
        self.assertIn("ESTACIONAMIENTO LLENO", mensaje)
        self.assertEqual(0, self.db.obtener_analitica()["disponibles"])

    def test_personaliza_nombre_y_logo_para_documentos(self):
        self.db.actualizar_nombre_empresa("Playa Universidad")
        self.db.actualizar_logo(YAPE_QR_PATH)
        ok, ticket = self.db.procesar_entrada("MAR-001")
        self.assertTrue(ok)
        self.assertEqual("Playa Universidad", ticket["nombrePlaya"])
        reporte = self.db.obtener_reporte_diario()
        self.assertEqual("Playa Universidad", reporte["nombreEmpresa"])
        self.assertEqual(os.path.abspath(YAPE_QR_PATH), reporte["logoPath"])

    def test_formulas_de_estacionamiento_estan_en_modulo_core(self):
        tiempo, monto = calcular_importe("2026-05-26 10:00:00", 6, datetime(2026, 5, 26, 11, 30))
        self.assertEqual("1h 30m", tiempo)
        self.assertEqual(9.0, monto)
        self.assertEqual(75, porcentaje_ocupacion(3, 4))
        self.assertEqual(4, proyectar_ocupacion(3, 2, 0, 4))

    def test_dashboard_analitico_calcula_ocupacion_y_flujo(self):
        self.db.procesar_entrada("AAA-111")
        self.db.procesar_entrada("BBB-222")
        analitica = self.db.obtener_analitica()
        self.assertEqual(2, analitica["ocupados"])
        self.assertEqual(2, analitica["ingresosHoy"])
        self.assertEqual(2, analitica["flujoUltimaHora"])
        self.assertLess(analitica["disponiblesEstimados"], analitica["capacidad"])
        self.assertEqual(1, analitica["camarasActivas"])
        self.db.procesar_entrada("AAA-111")
        self.db.registrar_salida_detectada("ZZZ-999")
        alertas = self.db.obtener_alertas()
        tipos = [item["tipo"] for item in alertas]
        self.assertIn("PLACA_DUPLICADA", tipos)
        self.assertIn("SALIDA_SIN_INGRESO", tipos)
        reporte = self.db.obtener_reporte_diario()
        self.assertEqual(2, len(reporte["incidencias"]))

    def test_migra_ticket_de_esquema_anterior_sin_perder_token(self):
        handle, legacy_path = tempfile.mkstemp(suffix=".db", dir=".")
        os.close(handle)
        try:
            conn = sqlite3.connect(legacy_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE vehiculos (
                        id_vehiculo INTEGER PRIMARY KEY AUTOINCREMENT,
                        placa TEXT NOT NULL UNIQUE,
                        tipo_vehiculo TEXT NOT NULL DEFAULT 'AUTO',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE tickets (
                        id_ticket INTEGER PRIMARY KEY AUTOINCREMENT,
                        id_vehiculo INTEGER NOT NULL,
                        tipo_vehiculo TEXT NOT NULL DEFAULT 'AUTO',
                        hora_ingreso TEXT NOT NULL,
                        hora_salida TEXT,
                        tiempo_total TEXT,
                        monto_total REAL,
                        tarifa_hora REAL NOT NULL,
                        estado TEXT NOT NULL CHECK (estado IN ('ACTIVO', 'PAGADO')),
                        qr_token TEXT NOT NULL UNIQUE,
                        camara_entrada_id INTEGER,
                        camara_salida_id INTEGER,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    INSERT INTO vehiculos (placa) VALUES ('XYZ789');
                    INSERT INTO tickets (
                        id_vehiculo, hora_ingreso, tarifa_hora, estado, qr_token
                    ) VALUES (1, '2026-05-25 08:35:00', 5, 'ACTIVO', 'TOKEN-LEGACY');
                    """
                )
                conn.commit()
            finally:
                conn.close()
            migrated = DatabaseManager(legacy_path).obtener_ticket_por_token("TOKEN-LEGACY")
            self.assertEqual("TOKEN-LEGACY", migrated["qrToken"])
            self.assertEqual("OptiParking Arequipa", migrated["nombrePlaya"])
            self.assertIn("OPTIPARKING://ticket/TOKEN-LEGACY", migrated["urlConsulta"])
        finally:
            os.remove(legacy_path)

    def test_importa_base_en_data_sin_perder_movimientos(self):
        source_handle, source_path = tempfile.mkstemp(suffix=".db", dir=".")
        target_handle, target_path = tempfile.mkstemp(suffix=".db", dir=".")
        os.close(source_handle)
        os.close(target_handle)
        try:
            source = DatabaseManager(source_path)
            source.procesar_entrada("IMP-001")
            target = DatabaseManager(target_path)
            target.importar_base_datos(source_path)
            self.assertEqual(1, len(target.obtener_historial("IMP-001")))
        finally:
            os.remove(source_path)
            os.remove(target_path)


if __name__ == "__main__":
    unittest.main()
