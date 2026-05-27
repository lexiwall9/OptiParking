import csv
import os

from PIL import Image, ImageDraw, ImageFont
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from config import MONEDA, NOMBRE_PLAYA, REPORTS_PATH


class ReportGenerator:
    OUTPUT_DIR = REPORTS_PATH

    @staticmethod
    def _font(size, bold=False):
        candidates = [
            r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibrib.ttf" if bold else r"C:\Windows\Fonts\calibri.ttf",
        ]
        for candidate in candidates:
            if os.path.exists(candidate):
                return ImageFont.truetype(candidate, size)
        return ImageFont.load_default()

    @classmethod
    def generar_pdf_diario(cls, reporte, preview_path=None, output_dir=None):
        destination = output_dir or cls.OUTPUT_DIR
        os.makedirs(destination, exist_ok=True)
        pdf_path = os.path.join(destination, f"caja_diaria_{reporte['fecha']}.pdf")
        paginas = [cls._pagina_resumen(reporte)]
        tickets = reporte["tickets"]
        for offset in range(0, len(tickets), 20):
            paginas.append(cls._pagina_tickets(reporte, tickets[offset : offset + 20], offset))
        if preview_path:
            paginas[0].save(preview_path, "PNG")
        paginas[0].save(pdf_path, "PDF", resolution=140.0, save_all=True, append_images=paginas[1:])
        return pdf_path

    @classmethod
    def _pagina_base(cls, titulo, fecha, company_name=NOMBRE_PLAYA, logo_path=""):
        page = Image.new("RGB", (1240, 1754), "white")
        draw = ImageDraw.Draw(page)
        draw.rectangle((0, 0, 1240, 145), fill="#142640")
        draw.text((64, 38), company_name.upper(), fill="white", font=cls._font(42, True))
        if logo_path and os.path.exists(logo_path):
            with Image.open(logo_path) as logo_source:
                logo_img = logo_source.convert("RGBA")
                logo_img.thumbnail((94, 94))
            page.paste(logo_img, (1080, 25), logo_img)
        draw.text((64, 183), titulo, fill="#142640", font=cls._font(44, True))
        draw.text((930, 193), f"Fecha: {fecha}", fill="#64748b", font=cls._font(22))
        draw.line((64, 250, 1176, 250), fill="#d9e2ec", width=3)
        return page, draw

    @classmethod
    def _pagina_resumen(cls, reporte):
        page, draw = cls._pagina_base(
            "REPORTE DE CAJA",
            reporte["fecha"],
            reporte.get("nombreEmpresa", NOMBRE_PLAYA),
            reporte.get("logoPath", ""),
        )
        label = cls._font(20, True)
        number = cls._font(37, True)
        cards = [
            ("TOTAL INGRESOS", f"{MONEDA} {reporte['ingresosTotales']:.2f}"),
            ("VEHICULOS INGRESADOS", str(reporte["vehiculosIngresados"])),
            ("VEHICULOS SALIDOS", str(reporte["vehiculosSalidos"])),
            ("PAGOS PENDIENTES", str(reporte["pagosPendientes"])),
            ("TIEMPO PROMEDIO", f"{reporte['tiempoPromedioMin']} min"),
            ("OCUPACION MAXIMA", f"{reporte['ocupacionMaxima']}%"),
        ]
        for index, (caption, value) in enumerate(cards):
            col, row = index % 3, index // 3
            x, y = 64 + col * 374, 305 + row * 160
            draw.rounded_rectangle((x, y, x + 348, y + 126), radius=17, fill="#f5f8fb", outline="#dde6ef")
            draw.text((x + 22, y + 22), caption, fill="#64748b", font=label)
            draw.text((x + 22, y + 62), value, fill="#138345", font=number)
        draw.text((64, 648), f"Operador: {reporte['operador']}", fill="#142640", font=cls._font(24))
        draw.text((64, 695), f"Hora pico: {reporte['horaPico']}", fill="#142640", font=cls._font(24))

        draw.text((64, 780), "Grafico de ocupacion proyectada por hora", fill="#142640", font=cls._font(30, True))
        chart = reporte["ocupacionPorHora"]
        max_value = max([item["total"] for item in chart] or [1])
        for index, item in enumerate(chart[:14]):
            y = 855 + index * 45
            width = int(700 * item["total"] / max_value)
            draw.text((64, y), item["hora"], fill="#64748b", font=cls._font(20))
            draw.rounded_rectangle((180, y + 4, 180 + width, y + 28), radius=10, fill="#138345")
            draw.text((900, y), str(item["total"]), fill="#142640", font=cls._font(20, True))

        incident_y = 1510
        draw.text((64, incident_y), "Incidencias del dia", fill="#142640", font=cls._font(28, True))
        incidencias = reporte["incidencias"] or [{"descripcion": "Sin incidencias registradas."}]
        for index, item in enumerate(incidencias[:4]):
            tipo = item.get("tipo", "").replace("_", " ")
            placa = f" ({item['placa']})" if item.get("placa") else ""
            prefijo = f"{tipo}: " if tipo else ""
            draw.text((76, incident_y + 48 + index * 34), f"- {prefijo}{item['descripcion']}{placa}", fill="#64748b", font=cls._font(20))
        return page

    @classmethod
    def _pagina_tickets(cls, reporte, tickets, offset):
        page, draw = cls._pagina_base(
            "DETALLE DE TICKETS",
            reporte["fecha"],
            reporte.get("nombreEmpresa", NOMBRE_PLAYA),
            reporte.get("logoPath", ""),
        )
        draw.text((64, 285), "Lista de movimientos del dia", fill="#142640", font=cls._font(28, True))
        headers = ["Ticket", "Placa", "Ingreso", "Salida", "Tiempo", "Monto", "Estado"]
        widths = [105, 145, 205, 205, 110, 130, 180]
        x_positions = [64]
        for width in widths[:-1]:
            x_positions.append(x_positions[-1] + width)
        y = 355
        draw.rectangle((64, y, 1176, y + 48), fill="#142640")
        for x, header in zip(x_positions, headers):
            draw.text((x + 8, y + 13), header, fill="white", font=cls._font(17, True))
        for row_index, ticket in enumerate(tickets):
            y = 403 + row_index * 52
            if row_index % 2 == 0:
                draw.rectangle((64, y, 1176, y + 52), fill="#f6f9fc")
            values = [
                f"#{ticket['ticketId']:06d}",
                ticket["placa"],
                ticket["entrada"][11:16],
                ticket["salida"][11:16] if ticket["salida"] else "-",
                ticket["tiempo"],
                f"{MONEDA} {ticket['monto']:.2f}",
                ticket["estado"].replace("_", " "),
            ]
            for x, value in zip(x_positions, values):
                draw.text((x + 8, y + 16), str(value), fill="#142640", font=cls._font(16))
        draw.text((64, 1600), f"Registros mostrados: {offset + 1} - {offset + len(tickets)}", fill="#64748b", font=cls._font(20))
        return page

    @classmethod
    def generar_csv_tickets(cls, tickets, fecha, output_dir=None):
        destination = output_dir or cls.OUTPUT_DIR
        os.makedirs(destination, exist_ok=True)
        csv_path = os.path.join(destination, f"tickets_{fecha}.csv")
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as archivo:
            writer = csv.writer(archivo)
            writer.writerow(["placa", "ingreso", "salida", "tiempo", "monto", "estado", "metodo_pago"])
            for ticket in tickets:
                writer.writerow(
                    [
                        ticket["placa"],
                        ticket["entrada"],
                        ticket["salida"] or "",
                        ticket["tiempo"],
                        f"{ticket['monto']:.2f}",
                        ticket["estado"],
                        ticket["metodoPago"] or "",
                    ]
                )
        return csv_path

    @classmethod
    def generar_excel_reporte(cls, reporte, output_dir=None):
        destination = output_dir or cls.OUTPUT_DIR
        os.makedirs(destination, exist_ok=True)
        xlsx_path = os.path.join(destination, f"reporte_caja_{reporte['fecha']}.xlsx")

        workbook = Workbook()
        summary = workbook.active
        summary.title = "Resumen"
        detail = workbook.create_sheet("Tickets")
        navy = "142640"
        green = "138345"
        light = "E8F4EE"

        summary.merge_cells("A1:D1")
        summary["A1"] = reporte.get("nombreEmpresa", NOMBRE_PLAYA).upper()
        summary["A1"].font = Font(bold=True, size=18, color="FFFFFF")
        summary["A1"].fill = PatternFill("solid", fgColor=navy)
        summary["A1"].alignment = Alignment(horizontal="left")
        summary["A3"] = "REPORTE DE CAJA"
        summary["A3"].font = Font(bold=True, size=16, color=navy)
        summary["A4"] = "Periodo"
        summary["B4"] = f"{reporte['fechaInicio']} a {reporte['fechaFin']}"
        metrics = [
            ("Ingresos totales", reporte["ingresosTotales"]),
            ("Vehiculos ingresados", reporte["vehiculosIngresados"]),
            ("Vehiculos salidos", reporte["vehiculosSalidos"]),
            ("Pagos pendientes", reporte["pagosPendientes"]),
            ("Tiempo promedio (min)", reporte["tiempoPromedioMin"]),
            ("Ocupacion maxima (%)", reporte["ocupacionMaxima"]),
        ]
        summary.append([])
        summary.append(["Indicador", "Valor"])
        for row, (label, value) in enumerate(metrics, start=7):
            summary.cell(row=row, column=1, value=label)
            summary.cell(row=row, column=2, value=value)
        for cell in summary[6]:
            cell.fill = PatternFill("solid", fgColor=navy)
            cell.font = Font(bold=True, color="FFFFFF")
        for row in range(7, 13):
            summary.cell(row=row, column=1).fill = PatternFill("solid", fgColor=light)
            summary.cell(row=row, column=2).font = Font(bold=True, color=green)
        summary["B7"].number_format = f'"{MONEDA}" #,##0.00'

        chart_start = 15
        summary.cell(row=chart_start, column=1, value="Hora")
        summary.cell(row=chart_start, column=2, value="Ocupacion")
        hourly = reporte["ocupacionPorHora"] or [{"hora": "Sin datos", "total": 0}]
        for index, value in enumerate(hourly, start=chart_start + 1):
            summary.cell(row=index, column=1, value=value["hora"])
            summary.cell(row=index, column=2, value=value["total"])
        chart = BarChart()
        chart.title = "Ocupacion observada"
        chart.y_axis.title = "Vehiculos"
        chart.x_axis.title = "Hora"
        chart.add_data(
            Reference(summary, min_col=2, min_row=chart_start, max_row=chart_start + len(hourly)),
            titles_from_data=True,
        )
        chart.set_categories(
            Reference(summary, min_col=1, min_row=chart_start + 1, max_row=chart_start + len(hourly))
        )
        chart.height = 8
        chart.width = 16
        summary.add_chart(chart, "D6")

        headers = [
            "Ticket", "Placa", "Ingreso", "Salida", "Tiempo",
            "Monto", "Estado", "Metodo de pago",
        ]
        detail.append(headers)
        for ticket in reporte["tickets"]:
            detail.append(
                [
                    ticket["ticketId"],
                    ticket["placa"],
                    ticket["entrada"],
                    ticket["salida"] or "",
                    ticket["tiempo"],
                    ticket["monto"],
                    ticket["estado"],
                    ticket["metodoPago"] or "",
                ]
            )
        for cell in detail[1]:
            cell.fill = PatternFill("solid", fgColor=navy)
            cell.font = Font(bold=True, color="FFFFFF")
        detail.freeze_panes = "A2"
        detail.auto_filter.ref = detail.dimensions
        for cell in detail["F"][1:]:
            cell.number_format = f'"{MONEDA}" #,##0.00'
        for sheet in (summary, detail):
            for index, column in enumerate(sheet.columns, start=1):
                letter = get_column_letter(index)
                width = max(len(str(cell.value or "")) for cell in column) + 3
                sheet.column_dimensions[letter].width = min(30, max(12, width))
        workbook.save(xlsx_path)
        return xlsx_path
