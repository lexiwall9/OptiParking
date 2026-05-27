"""Modern local desktop control panel for OptiParking built with Flet."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

import flet as ft
from PIL import Image as PILImage

from config import (
    DATABASE_PATH,
    DATA_PATH,
    MODEL_PATH,
    MONEDA,
    TESSERACT_PATH,
)
from ui.database_manager import DatabaseManager
from ui.report_generator import ReportGenerator
from ui.ticket_generator import TicketGenerator


BACKGROUND = "#080D19"
SURFACE = "#101827"
SURFACE_ALT = "#172337"
BORDER = "#223149"
TEXT = "#F1F5F9"
MUTED = "#94A3B8"
PRIMARY = "#38BDF8"
SUCCESS = "#22C55E"
WARNING = "#F59E0B"
DANGER = "#F43F5E"
PURPLE = "#A78BFA"


def symmetric_padding(horizontal: float = 0, vertical: float = 0) -> ft.Padding:
    return ft.Padding(
        left=horizontal, top=vertical, right=horizontal, bottom=vertical
    )


def borders(width: float = 1, color: str = BORDER) -> ft.Border:
    side = ft.BorderSide(width, color)
    return ft.Border(top=side, right=side, bottom=side, left=side)


class OptiParkingDesktop:
    NATIVE_MONITOR_TITLE = "OptiParking | Monitor de camara (Q o ESC para cerrar)"
    ADMIN_NAV_ITEMS = [
        ("Dashboard", ft.Icons.DASHBOARD_OUTLINED),
        ("Caja", ft.Icons.PAYMENTS_OUTLINED),
        ("Analitica", ft.Icons.INSERT_CHART_OUTLINED),
        ("Configuracion", ft.Icons.SETTINGS_OUTLINED),
    ]
    OPERATOR_NAV_ITEMS = [("Camara en vivo", ft.Icons.VIDEOCAM_OUTLINED)]

    def __init__(self, page: ft.Page):
        self.page = page
        self.db = DatabaseManager()
        self.company_name = self.db.obtener_nombre_empresa()
        self.view = "Dashboard"
        self.role = None
        self.detector = None
        self.ocr = None
        self.camera = None
        self.camera_running = False
        self.camera_stop = threading.Event()
        self.camera_session = 0
        self.detection_lock = threading.Lock()
        self.latest_boxes = []
        self.latest_frame = None
        self.latest_detection_frame = None
        self.latest_detection_sequence = 0
        self.tracked_plates = {}
        self.pending_ocr_crops = {}
        self.pending_plate = None
        self.pending_auto_events = deque()
        self.pending_camera_status = ("Camara apagada", MUTED)
        self.camera_status = ft.Text("Camara apagada", color=MUTED, size=13)
        self.camera_movements_host = ft.Container()
        self.camera_metrics_host = ft.Container()
        self.camera_capacity_host = ft.Container()
        self.admin_cameras_host = ft.Container()
        self.payment_methods_host = ft.Container()
        self.content = ft.Container(expand=True)
        self.preview = ft.Image(
            src=b"",
            width=590,
            height=330,
            fit=ft.BoxFit.CONTAIN,
            border_radius=14,
            gapless_playback=True,
            visible=False,
        )
        self.detected_plate = ft.TextField(
            label="Placa para registro manual",
            hint_text="ABC-123",
            width=245,
            capitalization=ft.TextCapitalization.CHARACTERS,
        )
        self.operation = ft.Dropdown(
            label="Rol de la camara",
            width=190,
            value="Entrada",
            options=[ft.dropdown.Option("Entrada"), ft.dropdown.Option("Salida")],
        )
        self.camera_selector = ft.Dropdown(
            label="Camara seleccionada",
            width=235,
            value="0",
            options=[ft.dropdown.Option("0", "Camara 0 (predeterminada)")],
        )
        self.video_output = ft.Dropdown(
            label="Visualizacion",
            width=285,
            value="opencv",
            options=[
                ft.dropdown.Option("opencv", "Ventana OpenCV (mas fluida)"),
                ft.dropdown.Option("flet", "Integrada en Flet"),
            ],
        )
        self.auto_plate = ft.Text(
            "Esperando una placa confirmada...",
            color=MUTED,
            size=13,
        )
        self.rate = ft.TextField(
            label="Tarifa por hora",
            value=f"{self.db.obtener_tarifa_activa():.2f}",
            prefix=f"{MONEDA} ",
            width=180,
        )
        self.capacity = ft.TextField(
            label="Cantidad de sitios",
            value=str(self.db.obtener_capacidad_total()),
            width=190,
        )
        self.new_payment_method = ft.TextField(
            label="Nuevo metodo de pago",
            hint_text="TRANSFERENCIA",
            width=230,
            capitalization=ft.TextCapitalization.CHARACTERS,
        )
        self.payment_qr_status = ft.Text(
            self.db.obtener_qr_pago(), color=MUTED, size=11, selectable=True
        )
        self.company_name_field = ft.TextField(
            label="Nombre del proyecto o empresa",
            value=self.company_name,
            width=370,
        )
        self.company_logo_status = ft.Text(
            self.db.obtener_logo() or "Sin logo configurado",
            color=MUTED,
            size=11,
            selectable=True,
        )
        today = datetime.now().strftime("%Y-%m-%d")
        self.report_start = ft.TextField(label="Desde (AAAA-MM-DD)", value=today, width=190)
        self.report_end = ft.TextField(label="Hasta (AAAA-MM-DD)", value=today, width=190)
        self.admin_user = ft.TextField(label="Usuario", value="Administrador")
        self.admin_password = ft.TextField(
            label="Clave", password=True, can_reveal_password=True
        )
        self.file_picker = ft.FilePicker()
        self.page.services.append(self.file_picker)
        self.setup_window()
        self.show_welcome()

    def setup_window(self) -> None:
        self.page.title = f"{self.company_name} | Control de estacionamiento"
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.bgcolor = BACKGROUND
        self.page.padding = 0
        self.page.theme = ft.Theme(color_scheme_seed=PRIMARY, font_family="Segoe UI")
        try:
            self.page.window.width = 1420
            self.page.window.height = 880
            self.page.window.min_width = 1120
            self.page.window.min_height = 720
        except AttributeError:
            self.page.window_width = 1420
            self.page.window_height = 880

    def snack(self, message: str, color: str = SURFACE_ALT) -> None:
        snack = ft.SnackBar(
            bgcolor=color,
            content=ft.Text(message, color=TEXT),
            duration=4200,
        )
        self.page.show_dialog(snack)

    def panel(self, control: ft.Control, padding: int = 20, expand=None) -> ft.Container:
        return ft.Container(
            expand=expand,
            bgcolor=SURFACE,
            border=borders(),
            border_radius=18,
            padding=padding,
            content=control,
        )

    def pill(self, label: str, color: str) -> ft.Container:
        return ft.Container(
            bgcolor=f"#22{color.lstrip('#')}",
            border=borders(1, f"#55{color.lstrip('#')}"),
            border_radius=20,
            padding=symmetric_padding(10, 5),
            content=ft.Text(label, color=color, size=12, weight=ft.FontWeight.W_600),
        )

    def heading(self, title: str, subtitle: str) -> ft.Column:
        return ft.Column(
            spacing=4,
            controls=[
                ft.Text(title, color=TEXT, size=20, weight=ft.FontWeight.BOLD),
                ft.Text(subtitle, color=MUTED, size=12),
            ],
        )

    def primary_button(self, label: str, icon: str, callback) -> ft.ElevatedButton:
        return ft.ElevatedButton(
            label,
            icon=icon,
            on_click=callback,
            style=ft.ButtonStyle(
                bgcolor=PRIMARY,
                color=BACKGROUND,
                padding=symmetric_padding(20, 16),
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
        )

    def brand_mark(self, size=38, padding=14) -> ft.Container:
        logo_path = self.db.obtener_logo()
        content = ft.Icon(ft.Icons.LOCAL_PARKING, color=BACKGROUND, size=size)
        if logo_path:
            try:
                content = ft.Image(
                    src=Path(logo_path).read_bytes(),
                    width=size,
                    height=size,
                    fit=ft.BoxFit.CONTAIN,
                    border_radius=8,
                )
            except OSError:
                pass
        return ft.Container(
            bgcolor=PRIMARY,
            border_radius=18 if size > 30 else 10,
            padding=padding,
            content=content,
        )

    def show_welcome(self) -> None:
        self.stop_camera()
        self.role = None
        brand = ft.Column(
            alignment=ft.MainAxisAlignment.CENTER,
            controls=[
                self.brand_mark(),
                ft.Text(self.company_name.upper(), color=TEXT, size=37, weight=ft.FontWeight.BOLD),
                ft.Text(
                    "Control inteligente de ingreso, cobro y disponibilidad.",
                    color=MUTED,
                    size=15,
                ),
                ft.Row(
                    spacing=8,
                    controls=[
                        self.pill("100% Python", PRIMARY),
                        self.pill("SQLite local", SUCCESS),
                        self.pill("PDF + Excel", PURPLE),
                    ],
                ),
            ],
        )
        choices = ft.Column(
            spacing=15,
            controls=[
                self.heading("Bienvenido", "Elija como desea iniciar la operacion"),
                ft.Container(height=9),
                self.access_card(
                    "Ingresar con camara",
                    "Capturar placas y registrar entrada o salida.",
                    ft.Icons.VIDEOCAM_OUTLINED,
                    PRIMARY,
                    lambda _: self.enter_camera(),
                ),
                self.access_card(
                    "Ingresar como administrador",
                    "Panel completo, caja, analitica y migracion.",
                    ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED,
                    PURPLE,
                    lambda _: self.admin_dialog(),
                ),
                ft.Text(
                    f"Datos locales: {DATABASE_PATH}",
                    color=MUTED,
                    size=11,
                ),
            ],
        )
        self.page.clean()
        self.page.add(
            ft.Container(
                expand=True,
                padding=55,
                content=ft.Row(
                    spacing=70,
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[
                        ft.Container(width=500, content=brand),
                        self.panel(choices, padding=30),
                    ],
                ),
            )
        )
        self.page.update()

    def access_card(self, title, description, icon, color, callback) -> ft.Container:
        return ft.Container(
            width=390,
            bgcolor=SURFACE_ALT,
            border=borders(),
            border_radius=16,
            padding=18,
            ink=True,
            on_click=callback,
            content=ft.Row(
                spacing=15,
                controls=[
                    ft.Icon(icon, size=30, color=color),
                    ft.Column(
                        expand=True,
                        spacing=4,
                        controls=[
                            ft.Text(title, color=TEXT, weight=ft.FontWeight.BOLD),
                            ft.Text(description, color=MUTED, size=12),
                        ],
                    ),
                    ft.Icon(ft.Icons.ARROW_FORWARD_IOS, size=15, color=MUTED),
                ],
            ),
        )

    def admin_dialog(self) -> None:
        dialog = ft.AlertDialog(
            bgcolor=SURFACE,
            title=ft.Text("Acceso administrador", color=TEXT),
            content=ft.Container(
                width=365,
                content=ft.Column(
                    tight=True,
                    spacing=16,
                    controls=[
                        ft.Text(
                            "Ingrese las credenciales administrativas.",
                            color=MUTED,
                            size=13,
                        ),
                        self.admin_user,
                        self.admin_password,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.close_dialog(dialog)),
                self.primary_button(
                    "Ingresar", ft.Icons.LOCK_OPEN, lambda _: self.validate_admin(dialog)
                ),
            ],
        )
        self.open_dialog(dialog)

    def open_dialog(self, dialog: ft.AlertDialog) -> None:
        self.page.show_dialog(dialog)

    def close_dialog(self, dialog: ft.AlertDialog) -> None:
        self.page.pop_dialog()

    def validate_admin(self, dialog: ft.AlertDialog) -> None:
        configured_password = os.getenv("OPTIPARKING_ADMIN_PASSWORD", "1234")
        user_ok = self.admin_user.value.strip().lower() in {"admin", "administrador"}
        if user_ok and self.admin_password.value == configured_password:
            self.close_dialog(dialog)
            self.role = "Administrador"
            self.view = "Dashboard"
            self.render_shell()
            self.snack("Sesion administrativa iniciada.", SUCCESS)
            return
        self.snack("Usuario o clave incorrectos.", DANGER)

    def enter_camera(self) -> None:
        self.role = "Operador de camara"
        self.view = "Camara en vivo"
        self.render_shell()

    def render_shell(self) -> None:
        self.content.content = ft.Column(
            expand=True,
            spacing=18,
            controls=[self.header(), ft.Container(expand=True, content=self.current_view())],
        )
        self.page.clean()
        self.page.add(
            ft.Row(
                spacing=0,
                expand=True,
                controls=[
                    self.sidebar(),
                    ft.Container(
                        expand=True,
                        padding=symmetric_padding(26, 22),
                        content=self.content,
                    ),
                ],
            )
        )
        self.page.update()

    def header(self) -> ft.Container:
        return ft.Container(
            padding=ft.Padding(bottom=8),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Column(
                        spacing=3,
                        controls=[
                            ft.Text(self.view, size=27, weight=ft.FontWeight.BOLD, color=TEXT),
                            ft.Text(
                                f"{self.company_name} | Operador: {self.role}",
                                size=13,
                                color=MUTED,
                            ),
                        ],
                    ),
                    ft.Row(
                        spacing=12,
                        controls=[
                            self.pill(datetime.now().strftime("%d/%m/%Y"), PRIMARY),
                            ft.IconButton(
                                icon=ft.Icons.NOTIFICATIONS_NONE,
                                icon_color=MUTED,
                                on_click=lambda _: self.show_alert_count(),
                            ),
                            ft.CircleAvatar(
                                bgcolor=PRIMARY,
                                content=ft.Text(
                                    "AD" if self.role == "Administrador" else "OP",
                                    color=BACKGROUND,
                                    weight=ft.FontWeight.BOLD,
                                ),
                            ),
                        ],
                    ),
                ],
            ),
        )

    def sidebar(self) -> ft.Container:
        nav_items = (
            self.ADMIN_NAV_ITEMS
            if self.role == "Administrador"
            else self.OPERATOR_NAV_ITEMS
        )
        return ft.Container(
            width=255,
            bgcolor=SURFACE,
            border=ft.Border(right=ft.BorderSide(1, BORDER)),
            padding=symmetric_padding(18, 25),
            content=ft.Column(
                controls=[
                    ft.Row(
                        spacing=10,
                        controls=[
                            self.brand_mark(size=22, padding=9),
                            ft.Column(
                                spacing=0,
                                controls=[
                                    ft.Text(self.company_name.upper(), color=TEXT, weight=ft.FontWeight.BOLD),
                                    ft.Text(self.role, color=MUTED, size=11),
                                ],
                            ),
                        ],
                    ),
                    ft.Container(height=26),
                    *[self.nav_button(label, icon) for label, icon in nav_items],
                    ft.Container(expand=True),
                    self.panel(
                        ft.Column(
                            spacing=8,
                            controls=[
                                ft.Text("Base activa", color=MUTED, size=12),
                                ft.Text("data/optiparking.db", color=TEXT, size=12),
                                self.pill("Persistente", SUCCESS),
                            ],
                        ),
                        padding=14,
                    ),
                    ft.TextButton(
                        "Cerrar sesion",
                        icon=ft.Icons.LOGOUT,
                        on_click=lambda _: self.show_welcome(),
                    ),
                ],
            ),
        )

    def nav_button(self, label: str, icon: str) -> ft.Container:
        active = self.view == label
        return ft.Container(
            bgcolor="#14334D" if active else None,
            border_radius=12,
            padding=symmetric_padding(14, 13),
            ink=True,
            on_click=lambda _, view=label: self.select_view(view),
            content=ft.Row(
                spacing=13,
                controls=[
                    ft.Icon(icon, color=PRIMARY if active else MUTED, size=21),
                    ft.Text(
                        label,
                        color=TEXT if active else MUTED,
                        size=13,
                        weight=ft.FontWeight.W_600 if active else ft.FontWeight.NORMAL,
                    ),
                ],
            ),
        )

    def select_view(self, view: str) -> None:
        if self.view == "Camara en vivo" and view != "Camara en vivo":
            self.stop_camera()
        self.view = view
        self.render_shell()

    def current_view(self) -> ft.Control:
        pages = {
            "Dashboard": self.dashboard_view,
            "Camara en vivo": self.camera_view,
            "Caja": self.cash_view,
            "Analitica": self.analytics_view,
            "Configuracion": self.settings_view,
        }
        return pages[self.view]()

    def metric(self, title: str, value: str, subtitle: str, icon: str, color: str):
        return self.panel(
            ft.Column(
                spacing=10,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[ft.Text(title, color=MUTED, size=12), ft.Icon(icon, color=color)],
                    ),
                    ft.Text(value, color=TEXT, size=29, weight=ft.FontWeight.BOLD),
                    ft.Text(subtitle, color=color, size=11),
                ],
            ),
            expand=True,
        )

    def capacity_banner(self, analytics) -> ft.Control:
        if analytics["disponibles"] > 0:
            return ft.Container(visible=False)
        return ft.Container(
            bgcolor="#35121D",
            border=borders(1, DANGER),
            border_radius=14,
            padding=16,
            content=ft.Row(
                spacing=14,
                controls=[
                    ft.Icon(ft.Icons.ERROR_OUTLINE, color=DANGER, size=34),
                    ft.Column(
                        spacing=3,
                        controls=[
                            ft.Text(
                                "ESTACIONAMIENTO LLENO",
                                color=TEXT,
                                size=19,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.Text(
                                "No hay espacios disponibles. No se registraran nuevas entradas.",
                                color=WARNING,
                            ),
                        ],
                    ),
                ],
            ),
        )

    def dashboard_view(self) -> ft.Column:
        analytics = self.db.obtener_analitica()
        summary = self.db.obtener_resumen()
        movements = self.db.obtener_ultimos_movimientos(6)
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=17,
            controls=[
                self.capacity_banner(analytics),
                ft.Row(
                    spacing=14,
                    controls=[
                        self.metric("Ocupados", f"{analytics['ocupados']} / {analytics['capacidad']}", f"{analytics['saturacion']}% ocupado", ft.Icons.LOCAL_PARKING, PRIMARY),
                        self.metric("Disponibles", str(analytics["disponibles"]), "Espacios actuales", ft.Icons.CHECK_CIRCLE_OUTLINE, SUCCESS),
                        self.metric("Ingresos hoy", f"{MONEDA} {analytics['ingresosMonetariosHoy']:.2f}", f"{analytics['ingresosHoy']} entradas", ft.Icons.PAYMENTS_OUTLINED, SUCCESS),
                        self.metric("Pendientes", str(summary["pendientes"]), "Requieren cobro", ft.Icons.RECEIPT_LONG_OUTLINED, WARNING),
                    ],
                ),
                ft.Row(
                    spacing=17,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        ft.Container(expand=6, content=self.hour_graph(analytics)),
                        ft.Container(expand=4, content=self.quick_actions()),
                    ],
                ),
                self.movement_table(movements, "Actividad reciente"),
            ],
        )

    def quick_actions(self) -> ft.Container:
        actions = [
            ("Exportar caja", ft.Icons.PICTURE_AS_PDF_OUTLINED, "Caja"),
            ("Ver analitica", ft.Icons.INSERT_CHART_OUTLINED, "Analitica"),
            ("Gestionar datos", ft.Icons.STORAGE_OUTLINED, "Configuracion"),
        ]
        return self.panel(
            ft.Column(
                spacing=13,
                controls=[
                    self.heading("Acciones rapidas", "Operaciones disponibles"),
                    *[
                        ft.Container(
                            bgcolor=SURFACE_ALT,
                            border=borders(),
                            border_radius=12,
                            padding=symmetric_padding(14, 13),
                            ink=True,
                            on_click=lambda _, destination=destination: self.select_view(destination),
                            content=ft.Row(
                                spacing=11,
                                controls=[
                                    ft.Icon(icon, color=PRIMARY, size=19),
                                    ft.Text(label, color=TEXT, size=13),
                                ],
                            ),
                        )
                        for label, icon, destination in actions
                    ],
                ],
            )
        )

    def hour_graph(self, analytics) -> ft.Container:
        entries = analytics["vehiculosPorHora"][-8:]
        if not entries:
            entries = [{"hora": f"{hour:02d}:00", "total": 0} for hour in range(8, 16)]
        maximum = max([item["total"] for item in entries] or [1]) or 1
        return self.panel(
            ft.Column(
                spacing=17,
                controls=[
                    self.heading("Flujo de vehiculos", "Ingresos registrados por hora de hoy"),
                    ft.Row(
                        height=170,
                        vertical_alignment=ft.CrossAxisAlignment.END,
                        controls=[
                            ft.Column(
                                expand=True,
                                alignment=ft.MainAxisAlignment.END,
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                spacing=6,
                                controls=[
                                    ft.Text(str(item["total"]), size=11, color=MUTED),
                                    ft.Container(
                                        height=max(5, round(item["total"] * 105 / maximum)),
                                        width=34,
                                        bgcolor=PRIMARY if index == len(entries) - 1 else "#2563EB",
                                        border_radius=ft.BorderRadius(7, 7, 0, 0),
                                    ),
                                    ft.Text(item["hora"][:2], size=11, color=MUTED),
                                ],
                            )
                            for index, item in enumerate(entries)
                        ],
                    ),
                ],
            )
        )

    def movement_table(self, movements, title: str) -> ft.Container:
        rows = [
            ft.DataRow(
                cells=[
                    ft.DataCell(ft.Text(DatabaseManager.formatear_placa(row[0]), color=TEXT)),
                    ft.DataCell(ft.Text(row[1], color=MUTED)),
                    ft.DataCell(ft.Text(row[2], color=MUTED)),
                    ft.DataCell(ft.Text(row[3], color=MUTED)),
                    ft.DataCell(ft.Text(row[4], color=SUCCESS)),
                ]
            )
            for row in movements
        ]
        return self.panel(
            ft.Column(
                controls=[
                    self.heading(title, "Registros almacenados en SQLite"),
                    ft.DataTable(
                        columns=[
                            ft.DataColumn(ft.Text("Placa")),
                            ft.DataColumn(ft.Text("Ingreso")),
                            ft.DataColumn(ft.Text("Salida")),
                            ft.DataColumn(ft.Text("Tiempo")),
                            ft.DataColumn(ft.Text("Monto")),
                        ],
                        rows=rows,
                    )
                    if rows
                    else ft.Text("Aun no existen movimientos registrados.", color=MUTED),
                ]
            )
        )

    def camera_view(self) -> ft.Column:
        self.refresh_operator_data(update_page=False)
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=16,
            controls=[
                self.camera_capacity_host,
                self.camera_metrics_host,
                ft.Row(
                    spacing=18,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        self.panel(
                            ft.Column(
                                spacing=13,
                                controls=[
                                    self.heading(
                                        "Camara de control en vivo",
                                        "Inicie el modelo y vea la camara en tiempo real mientras el vehiculo se mueve.",
                                    ),
                                    ft.Row(
                                        spacing=12,
                                        controls=[
                                            self.camera_selector,
                                            self.operation,
                                            ft.OutlinedButton(
                                                "Buscar camaras",
                                                icon=ft.Icons.CAMERASWITCH_OUTLINED,
                                                on_click=self.scan_cameras,
                                            ),
                                        ],
                                    ),
                                    ft.Row(
                                        spacing=12,
                                        controls=[
                                            self.video_output,
                                            ft.Text(
                                                "OpenCV abre el monitor aparte; los controles siguen aqui.",
                                                color=MUTED,
                                                size=12,
                                            ),
                                        ],
                                    ),
                                    ft.Container(
                                        width=590,
                                        height=330,
                                        bgcolor="#060A12",
                                        border=borders(),
                                        border_radius=14,
                                        alignment=ft.Alignment(0, 0),
                                        content=ft.Stack(
                                            controls=[
                                                ft.Container(
                                                    alignment=ft.Alignment(0, 0),
                                                    content=ft.Column(
                                                        tight=True,
                                                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                                        controls=[
                                                            ft.Icon(ft.Icons.VIDEOCAM_OFF_OUTLINED, color=MUTED, size=42),
                                                            ft.Text("Presione iniciar modelo y camara", color=MUTED),
                                                        ],
                                                    ),
                                                ),
                                                self.preview,
                                            ]
                                        ),
                                    ),
                                    ft.Row(
                                            controls=[
                                                self.primary_button("Iniciar modelo y camara", ft.Icons.PLAY_ARROW, self.start_camera),
                                                ft.OutlinedButton("Detener", icon=ft.Icons.STOP, on_click=self.stop_camera),
                                            ft.OutlinedButton("Limpiar lectura", icon=ft.Icons.REFRESH, on_click=lambda _: self.clear_capture()),
                                        ]
                                    ),
                                    self.camera_status,
                                ],
                            ),
                            padding=22,
                        ),
                        ft.Container(
                            expand=True,
                            content=self.panel(
                                ft.Column(
                                    spacing=17,
                                    controls=[
                                        self.heading("Registro automatico", "Accion ejecutada al confirmar la lectura"),
                                        self.auto_plate,
                                        self.pill("Automatico activo", SUCCESS),
                                        self.rate,
                                        ft.Text(
                                            "El rol elegido define si cada placa confirmada registra una entrada o una salida. En salida se abre el cobro.",
                                            color=MUTED,
                                            size=12,
                                        ),
                                        ft.Divider(color=BORDER),
                                        self.heading("Registro manual excepcional", "Utilice esta opcion solo si OCR no puede leer la placa"),
                                        self.detected_plate,
                                        self.primary_button("Registrar manualmente", ft.Icons.EDIT_OUTLINED, self.process_operation),
                                    ],
                                ),
                                padding=24,
                            ),
                        ),
                    ],
                ),
                self.camera_movements_host,
            ],
        )

    def clear_capture(self) -> None:
        self.detected_plate.value = ""
        self.tracked_plates.clear()
        self.pending_plate = None
        self.pending_auto_events.clear()
        self.auto_plate.value = "Esperando una placa confirmada..."
        self.auto_plate.color = MUTED
        self.page.update()

    def scan_cameras(self, _event=None) -> None:
        if self.camera_running:
            self.snack("Detenga la camara antes de buscar dispositivos.", WARNING)
            return
        try:
            available = self.discover_physical_cameras()
            if not available:
                self.snack("No se encontraron camaras conectadas.", WARNING)
                return
            self.camera_selector.options = [
                ft.dropdown.Option(str(index), f"Camara {index}") for index in available
            ]
            self.camera_selector.value = str(available[0])
            self.snack(f"Se encontraron {len(available)} camara(s).", SUCCESS)
            self.page.update()
        except Exception as exc:
            self.snack(f"No se pudieron detectar camaras: {exc}", DANGER)

    @staticmethod
    def discover_physical_cameras():
        import cv2

        available = []
        for index in range(5):
            camera = cv2.VideoCapture(
                index, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
            )
            ok, _ = camera.read() if camera.isOpened() else (False, None)
            camera.release()
            if ok:
                available.append(index)
        return available

    def operator_metrics(self) -> ft.Row:
        analytics = self.db.obtener_analitica()
        summary = self.db.obtener_resumen()
        return ft.Row(
            spacing=14,
            controls=[
                self.metric("Dentro", str(analytics["ocupados"]), "Vehiculos activos", ft.Icons.DIRECTIONS_CAR, PRIMARY),
                self.metric("Disponibles", str(analytics["disponibles"]), "Espacios libres", ft.Icons.LOCAL_PARKING, SUCCESS),
                self.metric("Ingresos hoy", str(analytics["ingresosHoy"]), "Registrados", ft.Icons.LOGIN, PURPLE),
                self.metric("Por cobrar", str(summary["pendientes"]), "Salidas pendientes", ft.Icons.PAYMENTS_OUTLINED, WARNING),
            ],
        )

    def refresh_operator_data(self, update_page: bool = True) -> None:
        self.camera_capacity_host.content = self.capacity_banner(self.db.obtener_analitica())
        self.camera_metrics_host.content = self.operator_metrics()
        self.camera_movements_host.content = self.movement_table(
            self.db.obtener_ultimos_movimientos(12), "Placas registradas"
        )
        if update_page:
            self.page.update()

    def set_camera_status(self, message: str, color: str = MUTED) -> None:
        self.pending_camera_status = (message, color)
        self.camera_status.value = message
        self.camera_status.color = color
        self.page.update()

    def start_camera(self, _event=None) -> None:
        if self.camera_running:
            return
        self.camera_session += 1
        session = self.camera_session
        stop_event = threading.Event()
        self.camera_stop = stop_event
        self.camera_running = True
        self.latest_boxes = []
        self.latest_frame = None
        self.latest_detection_frame = None
        self.latest_detection_sequence = 0
        self.tracked_plates.clear()
        self.pending_ocr_crops.clear()
        self.pending_plate = None
        self.pending_auto_events.clear()
        self.preview.visible = False
        self.video_output.disabled = True
        self.auto_plate.value = (
            f"Modo automatico: {self.operation.value}. Esperando placa confirmada..."
        )
        self.auto_plate.color = PRIMARY
        output = "monitor OpenCV" if self.video_output.value == "opencv" else "vista Flet"
        self.set_camera_status(f"Iniciando modelo y {output}...", PRIMARY)
        self.page.run_thread(self.live_camera_loop, session, stop_event)
        self.page.run_thread(self.detection_loop, session, stop_event)
        self.page.run_thread(self.ocr_loop, session, stop_event)
        self.page.run_task(self.render_live_camera, session, stop_event)

    def stop_camera(self, _event=None) -> None:
        self.camera_session += 1
        self.camera_stop.set()
        self.camera_running = False
        self.video_output.disabled = False
        if self.role == "Operador de camara":
            self.db.configurar_camara_local(
                self.camera_selector.value or "0", self.operation.value, "DISPONIBLE"
            )
        if self.role == "Operador de camara":
            self.camera_status.value = "Camara detenida"
            self.camera_status.color = MUTED
            try:
                self.page.update()
            except Exception:
                pass

    def is_current_camera(self, session: int, stop_event: threading.Event) -> bool:
        return (
            self.camera_running
            and session == self.camera_session
            and not stop_event.is_set()
        )

    def queue_camera_status(self, message: str, color: str = MUTED) -> None:
        self.pending_camera_status = (message, color)

    async def render_live_camera(
        self, session: int, stop_event: threading.Event
    ) -> None:
        last_frame = None
        while self.is_current_camera(session, stop_event):
            with self.detection_lock:
                frame = self.latest_frame
                plate = self.pending_plate
                self.pending_plate = None
                auto_event = (
                    self.pending_auto_events.popleft()
                    if self.pending_auto_events
                    else None
                )
                status = self.pending_camera_status
            changed = False
            if frame is not None and frame is not last_frame:
                self.preview.src = frame
                self.preview.visible = True
                last_frame = frame
                changed = True
            if plate:
                self.auto_plate.value = f"Lectura confirmada: {plate}"
                self.auto_plate.color = SUCCESS
                changed = True
            if auto_event:
                plate, track_id = auto_event
                self.process_automatic_detection(plate, track_id)
                changed = True
            message, color = status
            if self.camera_status.value != message or self.camera_status.color != color:
                self.camera_status.value = message
                self.camera_status.color = color
                changed = True
            if changed:
                self.page.update()
            await asyncio.sleep(0.04)
        if session == self.camera_session and self.role == "Operador de camara":
            message, color = self.pending_camera_status
            self.camera_status.value = message
            self.camera_status.color = color
            self.video_output.disabled = False
            self.page.update()

    def live_camera_loop(self, session: int, stop_event: threading.Event) -> None:
        camera = None
        native_monitor = self.video_output.value == "opencv"
        try:
            import cv2

            camera_index = int(self.camera_selector.value or "0")
            camera = cv2.VideoCapture(
                camera_index, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
            )
            if not camera.isOpened():
                self.queue_camera_status("No se encontro una camara disponible.", DANGER)
                return
            self.camera = camera
            self.db.configurar_camara_local(
                camera_index, self.operation.value, "CONECTADA"
            )
            if native_monitor:
                cv2.namedWindow(self.NATIVE_MONITOR_TITLE, cv2.WINDOW_NORMAL)
                cv2.resizeWindow(self.NATIVE_MONITOR_TITLE, 960, 540)
                self.queue_camera_status(
                    "Monitor OpenCV activo (Q o Esc para cerrar). Cargando lector de placas...",
                    PRIMARY,
                )
            else:
                self.queue_camera_status(
                    "Video integrado activo. Cargando lector de placas...", PRIMARY
                )
            frame_index = 0
            failed_reads = 0
            next_embedded_frame = 0.0
            while self.is_current_camera(session, stop_event):
                ok, frame = camera.read()
                if not ok:
                    failed_reads += 1
                    if failed_reads >= 20:
                        self.queue_camera_status("Se perdio la senal de la camara.", DANGER)
                        break
                    time.sleep(0.03)
                    continue
                failed_reads = 0
                frame_index += 1
                clean_frame = frame.copy()
                with self.detection_lock:
                    boxes = list(self.latest_boxes)
                for x1, y1, x2, y2, label in boxes:
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (56, 189, 248), 2)
                    cv2.putText(
                        frame,
                        label,
                        (x1, max(22, y1 - 9)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.6,
                        (56, 189, 248),
                        2,
                    )
                now = time.monotonic()
                with self.detection_lock:
                    if frame_index % 2 == 0:
                        self.latest_detection_frame = clean_frame
                        self.latest_detection_sequence += 1
                if native_monitor:
                    cv2.imshow(self.NATIVE_MONITOR_TITLE, frame)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (27, ord("q")):
                        self.queue_camera_status("Monitor OpenCV cerrado.", MUTED)
                        stop_event.set()
                        self.camera_running = False
                        break
                    if cv2.getWindowProperty(self.NATIVE_MONITOR_TITLE, cv2.WND_PROP_VISIBLE) < 1:
                        self.queue_camera_status("Monitor OpenCV cerrado.", MUTED)
                        stop_event.set()
                        self.camera_running = False
                        break
                elif now >= next_embedded_frame:
                    _, encoded = cv2.imencode(
                        ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82]
                    )
                    with self.detection_lock:
                        self.latest_frame = encoded.tobytes()
                    next_embedded_frame = now + 0.05
                time.sleep(0.025)
        except Exception as exc:
            self.queue_camera_status(f"No se pudo iniciar la camara: {exc}", DANGER)
        finally:
            if camera is not None:
                camera.release()
            if native_monitor:
                try:
                    cv2.destroyWindow(self.NATIVE_MONITOR_TITLE)
                except Exception:
                    pass
            if self.camera is camera and session == self.camera_session:
                self.camera = None
                self.camera_running = False
                self.db.configurar_camara_local(
                    self.camera_selector.value or "0",
                    self.operation.value,
                    "DISPONIBLE",
                )

    @staticmethod
    def smooth_box(previous, current, weight=0.20):
        if not previous:
            return current
        return tuple(
            int((old * weight) + (new * (1 - weight)))
            for old, new in zip(previous, current)
        )

    def detection_loop(self, session: int, stop_event: threading.Event) -> None:
        last_sequence = -1
        try:
            if self.detector is None:
                self.queue_camera_status("Video en vivo activo. Cargando YOLO...", PRIMARY)
                from core.detector import PlateDetector

                self.detector = PlateDetector(MODEL_PATH)
                self.queue_camera_status("YOLO activo. Siguiendo placas en movimiento...", SUCCESS)
            while self.is_current_camera(session, stop_event):
                with self.detection_lock:
                    frame = self.latest_detection_frame
                    sequence = self.latest_detection_sequence
                if frame is None or sequence == last_sequence:
                    time.sleep(0.02)
                    continue
                last_sequence = sequence
                self.analyze_tracking_result(frame)
        except Exception as exc:
            self.queue_camera_status(f"Detector no disponible: {exc}", WARNING)

    def analyze_tracking_result(self, frame) -> None:
        results = self.detector.track(frame)
        now = time.monotonic()
        if results:
            boxes = results[0].boxes
            tracking_ids = boxes.id.int().cpu().tolist() if boxes.id is not None else []
            for index, box in enumerate(boxes):
                cls_index = int(box.cls[0])
                label = str(results[0].names[cls_index]).lower()
                if cls_index != 0 and "plate" not in label:
                    continue
                track_id = tracking_ids[index] if index < len(tracking_ids) else f"temp-{index}"
                current_box = tuple(map(int, box.xyxy[0]))
                state = self.tracked_plates.setdefault(
                    track_id,
                    {
                        "box": current_box,
                        "readings": [],
                        "confirmed": None,
                        "queued": False,
                        "last_seen": now,
                    },
                )
                state["box"] = self.smooth_box(state["box"], current_box)
                state["last_seen"] = now
                x1, y1, x2, y2 = current_box
                with self.detection_lock:
                    self.pending_ocr_crops[track_id] = frame[y1:y2, x1:x2].copy()

        self.tracked_plates = {
            track_id: state
            for track_id, state in self.tracked_plates.items()
            if now - state["last_seen"] < 1.0
        }
        stable_boxes = []
        for track_id, state in self.tracked_plates.items():
            if state["confirmed"]:
                label = f"ID {track_id}: {state['confirmed']}"
            else:
                count = min(3, len(state["readings"]))
                label = f"ID {track_id}: LEYENDO {count}/3"
            stable_boxes.append((*state["box"], label))
        with self.detection_lock:
            self.latest_boxes = stable_boxes
        if not stable_boxes:
            self.queue_camera_status(
                "YOLO activo. Buscando placas en movimiento...", SUCCESS
            )

    def ocr_loop(self, session: int, stop_event: threading.Event) -> None:
        try:
            if self.ocr is None:
                from core.ocr_engine import OCREngine

                self.ocr = OCREngine(TESSERACT_PATH)
            while self.is_current_camera(session, stop_event):
                with self.detection_lock:
                    jobs = list(self.pending_ocr_crops.items())
                    self.pending_ocr_crops.clear()
                if not jobs:
                    time.sleep(0.03)
                    continue
                for track_id, crop in jobs:
                    reading = self.ocr.extract_plate(crop)
                    if len(reading) != 6 or track_id not in self.tracked_plates:
                        continue
                    state = self.tracked_plates[track_id]
                    state["readings"].append(reading)
                    state["readings"] = state["readings"][-7:]
                    best, votes = Counter(state["readings"]).most_common(1)[0]
                    if len(state["readings"]) >= 3 and votes >= 2:
                        state["confirmed"] = DatabaseManager.formatear_placa(best)
                        with self.detection_lock:
                            self.pending_plate = state["confirmed"]
                            if not state["queued"]:
                                self.pending_auto_events.append(
                                    (state["confirmed"], track_id)
                                )
                                state["queued"] = True
                        self.queue_camera_status(
                            f"ID {track_id} confirmado: {state['confirmed']}", SUCCESS
                        )
        except Exception as exc:
            self.queue_camera_status(f"OCR no disponible: {exc}", WARNING)

    def process_automatic_detection(self, plate: str, track_id) -> None:
        self.execute_operation(plate, automatic=True, track_id=track_id)

    def process_operation(self, _event) -> None:
        self.execute_operation(self.detected_plate.value.strip(), automatic=False)

    def execute_operation(self, plate: str, automatic: bool, track_id=None) -> None:
        if len(DatabaseManager.normalizar_placa(plate)) != 6:
            self.snack("Ingrese una placa valida de 6 caracteres.", WARNING)
            return
        try:
            rate = float(self.rate.value)
        except ValueError:
            self.snack("La tarifa debe ser numerica.", WARNING)
            return
        if self.operation.value == "Entrada":
            ok, result = self.db.procesar_entrada(plate, tarifa_actual=rate)
            if not ok:
                if "ESTACIONAMIENTO LLENO" in str(result):
                    self.show_capacity_full_dialog()
                    return
                source = f"ID {track_id}: " if automatic else ""
                self.snack(source + str(result), DANGER)
                return
            _, _, pdf_path = TicketGenerator.generar_ticket(
                result, self.db.obtener_qr_pago(), self.db.obtener_logo()
            )
            prefix = "Ingreso automatico" if automatic else "Ingreso manual"
            self.snack(f"{prefix} registrado: {result['placa']}. Ticket: {pdf_path}", SUCCESS)
            self.refresh_operator_data()
            if self.db.obtener_analitica()["disponibles"] == 0:
                self.show_capacity_full_dialog()
        else:
            ok, result = self.db.registrar_salida_detectada(plate)
            if not ok:
                source = f"ID {track_id}: " if automatic else ""
                self.snack(source + str(result), DANGER)
                return
            self.refresh_operator_data()
            self.payment_dialog(result)
        if not automatic:
            self.detected_plate.value = ""
        self.page.update()

    def show_capacity_full_dialog(self) -> None:
        dialog = ft.AlertDialog(
            bgcolor=SURFACE,
            title=ft.Text("ESTACIONAMIENTO LLENO", color=DANGER, weight=ft.FontWeight.BOLD),
            content=ft.Row(
                spacing=16,
                controls=[
                    ft.Icon(ft.Icons.DO_NOT_DISTURB_ON_OUTLINED, color=DANGER, size=48),
                    ft.Text(
                        "No quedan espacios disponibles.\nBloqueada la recepcion de nuevos vehiculos.",
                        color=TEXT,
                        size=16,
                    ),
                ],
            ),
            actions=[
                ft.TextButton("Entendido", on_click=lambda _: self.close_dialog(dialog))
            ],
        )
        self.open_dialog(dialog)

    def payment_dialog(self, ticket) -> None:
        methods = self.db.obtener_metodos_pago()
        qr_path = self.db.obtener_qr_pago()
        try:
            qr_preview = ft.Image(
                src=Path(qr_path).read_bytes(),
                width=160,
                height=160,
                fit=ft.BoxFit.CONTAIN,
                border_radius=8,
            )
        except OSError:
            qr_preview = ft.Text(
                "QR de pago no disponible. Actualicelo en Configuracion.",
                color=WARNING,
                size=12,
            )
        payment_method = ft.Dropdown(
            label="Metodo de pago",
            value=methods[0],
            options=[ft.dropdown.Option(method) for method in methods],
        )
        dialog = ft.AlertDialog(
            bgcolor=SURFACE,
            title=ft.Text("Confirmar salida y cobro", color=TEXT),
            content=ft.Column(
                tight=True,
                spacing=13,
                controls=[
                    ft.Text(ticket["placa"], size=29, weight=ft.FontWeight.BOLD),
                    ft.Text(f"Tiempo: {ticket['tiempo']}", color=MUTED),
                    ft.Text(f"Total: {MONEDA} {ticket['monto']:.2f}", color=SUCCESS, size=24, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[qr_preview],
                    ),
                    payment_method,
                    ft.Text(
                        "Puede cobrar ahora, imprimir un voucher PDF o dejar el pago pendiente.",
                        color=MUTED,
                        size=12,
                    ),
                ],
            ),
            actions=[
                ft.TextButton(
                    "Dejar pendiente",
                    icon=ft.Icons.HOURGLASS_BOTTOM,
                    on_click=lambda _: self.leave_payment_pending(dialog, ticket),
                ),
                ft.OutlinedButton(
                    "Confirmar pago",
                    icon=ft.Icons.PAYMENTS_OUTLINED,
                    on_click=lambda _: self.page.run_task(
                        self.complete_payment,
                        dialog,
                        ticket,
                        payment_method.value,
                        False,
                    ),
                ),
                self.primary_button(
                    "Pagar e imprimir PDF",
                    ft.Icons.PICTURE_AS_PDF_OUTLINED,
                    lambda _: self.page.run_task(
                        self.complete_payment,
                        dialog,
                        ticket,
                        payment_method.value,
                        True,
                    ),
                ),
            ],
        )
        self.open_dialog(dialog)

    def leave_payment_pending(self, dialog, ticket) -> None:
        self.close_dialog(dialog)
        self.snack(
            f"Pago pendiente registrado: {ticket['placa']} - {MONEDA} {ticket['monto']:.2f}.",
            WARNING,
        )
        if self.role == "Operador de camara":
            self.refresh_operator_data()
        else:
            self.render_shell()

    async def complete_payment(self, dialog, ticket, method, print_receipt=False) -> None:
        ok, result = self.db.registrar_pago(ticket["ticketId"], method)
        self.close_dialog(dialog)
        if ok:
            message = "Pago confirmado."
            if print_receipt:
                _, _, pdf_path = TicketGenerator.generar_ticket(
                    result, self.db.obtener_qr_pago(), self.db.obtener_logo()
                )
                with open(pdf_path, "rb") as file:
                    target = await self.file_picker.save_file(
                        dialog_title="Guardar voucher PDF de salida",
                        file_name=f"voucher_salida_{result['placa'].replace('-', '')}.pdf",
                        allowed_extensions=["pdf"],
                        src_bytes=file.read(),
                    )
                message = (
                    f"Pago confirmado. Voucher guardado: {target}"
                    if target
                    else "Pago confirmado. Guardado de voucher cancelado."
                )
            self.snack(message, SUCCESS)
            if self.role == "Operador de camara":
                self.refresh_operator_data()
            else:
                self.render_shell()
        else:
            self.snack(str(result), DANGER)

    def cash_view(self) -> ft.Column:
        cash = self.db.obtener_caja()
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=17,
            controls=[
                ft.Row(
                    spacing=14,
                    controls=[
                        self.metric("Caja de hoy", f"{MONEDA} {cash['ingresosDiarios']:.2f}", "Pagos confirmados", ft.Icons.TODAY_OUTLINED, SUCCESS),
                        self.metric("Semana", f"{MONEDA} {cash['ingresosSemanales']:.2f}", "Acumulado semanal", ft.Icons.CALENDAR_VIEW_WEEK, PRIMARY),
                        self.metric("Pendientes", str(cash["pagosPendientes"]), f"{MONEDA} {cash['montoPendiente']:.2f}", ft.Icons.HOURGLASS_BOTTOM, WARNING),
                        self.metric("Atendidos", str(cash["totalVehiculos"]), "Vehiculos pagados", ft.Icons.DIRECTIONS_CAR, PURPLE),
                    ],
                ),
                self.panel(
                    ft.Column(
                        spacing=16,
                        controls=[
                            self.heading("Reporte PDF de hoy", "Exportacion rapida del movimiento diario"),
                            self.primary_button(
                                "Exportar PDF de hoy",
                                ft.Icons.TODAY_OUTLINED,
                                self.export_today_pdf,
                            ),
                            ft.Divider(color=BORDER),
                            self.heading("Reportes por fechas", "Seleccione el periodo a exportar"),
                            ft.Row(controls=[self.report_start, self.report_end]),
                            ft.Row(
                                controls=[
                                    self.primary_button("Exportar PDF por fechas", ft.Icons.PICTURE_AS_PDF_OUTLINED, self.export_pdf),
                                    ft.OutlinedButton("Generar Excel", icon=ft.Icons.TABLE_VIEW_OUTLINED, on_click=self.export_excel),
                                ]
                            ),
                            ft.Text("Al exportar, elija la carpeta y el nombre en la ventana de guardado.", color=MUTED, size=12),
                        ],
                    )
                ),
                self.movement_table(self.db.obtener_ultimos_movimientos(12), "Movimientos para cierre"),
            ],
        )

    def get_selected_report(self):
        start = self.report_start.value.strip()
        end = self.report_end.value.strip()
        try:
            datetime.strptime(start, "%Y-%m-%d")
            datetime.strptime(end, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Use fechas con formato AAAA-MM-DD") from exc
        return self.db.obtener_reporte(start, end)

    async def export_pdf(self, _event) -> None:
        try:
            report = self.get_selected_report()
        except ValueError as exc:
            self.snack(str(exc), WARNING)
            return
        with tempfile.TemporaryDirectory() as folder:
            path = ReportGenerator.generar_pdf_diario(report, output_dir=folder)
            with open(path, "rb") as file:
                target = await self.file_picker.save_file(
                    dialog_title="Guardar reporte PDF de caja",
                    file_name=f"reporte_caja_{report['fecha']}.pdf",
                    allowed_extensions=["pdf"],
                    src_bytes=file.read(),
                )
        if target:
            self.snack(f"Reporte PDF guardado: {target}", SUCCESS)

    async def export_today_pdf(self, _event) -> None:
        report = self.db.obtener_reporte_diario()
        with tempfile.TemporaryDirectory() as folder:
            path = ReportGenerator.generar_pdf_diario(report, output_dir=folder)
            with open(path, "rb") as file:
                target = await self.file_picker.save_file(
                    dialog_title="Guardar reporte PDF de hoy",
                    file_name=f"reporte_caja_hoy_{report['fecha']}.pdf",
                    allowed_extensions=["pdf"],
                    src_bytes=file.read(),
                )
        if target:
            self.snack(f"Reporte PDF de hoy guardado: {target}", SUCCESS)

    async def export_excel(self, _event) -> None:
        try:
            report = self.get_selected_report()
        except ValueError as exc:
            self.snack(str(exc), WARNING)
            return
        with tempfile.TemporaryDirectory() as folder:
            path = ReportGenerator.generar_excel_reporte(report, output_dir=folder)
            with open(path, "rb") as file:
                target = await self.file_picker.save_file(
                    dialog_title="Guardar reporte Excel de caja",
                    file_name=f"reporte_caja_{report['fecha']}.xlsx",
                    allowed_extensions=["xlsx"],
                    src_bytes=file.read(),
                )
        if target:
            self.snack(f"Archivo Excel guardado: {target}", SUCCESS)

    def analytics_view(self) -> ft.Column:
        analytics = self.db.obtener_analitica()
        rankings = self.db.obtener_rankings()
        frequent = rankings.get("frecuentes", [])
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=17,
            controls=[
                ft.Row(
                    spacing=14,
                    controls=[
                        self.metric("Saturacion", f"{analytics['saturacion']}%", "Ocupacion actual", ft.Icons.SPEED_OUTLINED, WARNING),
                        self.metric("Proyeccion", f"{analytics['saturacionEstimada']}%", "Tendencia proxima hora", ft.Icons.TRENDING_UP, PRIMARY),
                        self.metric("Hora pico", analytics["horaPico"], "Mayor flujo historico", ft.Icons.QUERY_BUILDER, PURPLE),
                        self.metric("Permanencia", f"{analytics['permanenciaPromedioMin']} min", "Promedio de salidas", ft.Icons.TIMER_OUTLINED, SUCCESS),
                    ],
                ),
                ft.Row(
                    spacing=17,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        ft.Container(expand=6, content=self.hour_graph(analytics)),
                        ft.Container(
                            expand=4,
                            content=self.panel(
                                ft.Column(
                                    controls=[
                                        self.heading("Vehiculos frecuentes", "Ranking de visitas"),
                                        *[
                                            ft.ListTile(
                                                leading=ft.Icon(ft.Icons.DIRECTIONS_CAR, color=PRIMARY),
                                                title=ft.Text(item.get("placa", "-"), color=TEXT),
                                                trailing=self.pill(str(item.get("valor", item.get("visitas", 0))), SUCCESS),
                                            )
                                            for item in frequent[:5]
                                        ],
                                        ft.Text("Sin historial suficiente.", color=MUTED) if not frequent else ft.Container(),
                                    ]
                                )
                            ),
                        ),
                    ],
                ),
                self.alert_panel(),
            ],
        )

    def alert_panel(self) -> ft.Container:
        alerts = self.db.obtener_alertas()
        return self.panel(
            ft.Column(
                spacing=10,
                controls=[
                    self.heading("Centro de alertas", "Eventos que requieren supervision"),
                    *[
                        ft.Container(
                            bgcolor=SURFACE_ALT,
                            border=ft.Border(left=ft.BorderSide(4, DANGER if item["nivel"] == "ALTA" else WARNING)),
                            border_radius=10,
                            padding=13,
                            content=ft.Text(item["mensaje"], color=TEXT),
                        )
                        for item in alerts[:6]
                    ],
                    ft.Text("Operacion sin alertas activas.", color=MUTED) if not alerts else ft.Container(),
                ],
            )
        )

    def settings_view(self) -> ft.Column:
        self.refresh_admin_cameras(scan_devices=False, update_page=False)
        self.refresh_payment_settings(update_page=False)
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=17,
            controls=[
                self.panel(
                    ft.Column(
                        spacing=14,
                        controls=[
                            self.heading(
                                "Identidad del proyecto",
                                "Personalice el nombre y logo que aparecen en el sistema y reportes",
                            ),
                            ft.Row(
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    self.brand_mark(size=44, padding=12),
                                    self.company_name_field,
                                    self.primary_button(
                                        "Guardar nombre",
                                        ft.Icons.SAVE_OUTLINED,
                                        self.save_company_name,
                                    ),
                                ],
                            ),
                            ft.Row(
                                controls=[
                                    ft.Text("Logo actual:", color=TEXT),
                                    self.company_logo_status,
                                    ft.OutlinedButton(
                                        "Seleccionar logo",
                                        icon=ft.Icons.IMAGE_OUTLINED,
                                        on_click=self.pick_company_logo,
                                    ),
                                    ft.TextButton(
                                        "Quitar logo",
                                        icon=ft.Icons.DELETE_OUTLINE,
                                        on_click=self.remove_company_logo,
                                    ),
                                ],
                            ),
                        ],
                    )
                ),
                                self.panel(
                    ft.Column(
                        spacing=14,
                        controls=[
                            self.heading("Parametros operativos", "Actualice precios y cantidad total de sitios"),
                            ft.Row(
                                controls=[
                                    self.rate,
                                    self.primary_button("Guardar tarifa", ft.Icons.SAVE_OUTLINED, self.save_rate),
                                    self.capacity,
                                    self.primary_button("Guardar sitios", ft.Icons.LOCAL_PARKING_OUTLINED, self.save_capacity),
                                ]
                            ),
                        ],
                    )
                ),
                self.panel(
                    ft.Column(
                        spacing=14,
                        controls=[
                            self.heading("Camaras", "Dispositivos disponibles y puntos configurados"),
                            ft.OutlinedButton(
                                "Detectar camaras disponibles",
                                icon=ft.Icons.CAMERASWITCH_OUTLINED,
                                on_click=lambda _: self.refresh_admin_cameras(scan_devices=True),
                            ),
                            self.admin_cameras_host,
                        ],
                    )
                ),
                ft.Row(
                    spacing=17,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                    controls=[
                        ft.Container(
                            expand=6,
                            content=self.panel(
                                ft.Column(
                                    spacing=15,
                                    controls=[
                                        self.heading("Datos y migracion", "Persistencia permanente en esta laptop"),
                                        ft.Text("Primera instalacion: se crea automaticamente data/optiparking.db.", color=TEXT),
                                        ft.Text("Uso normal: reiniciar o apagar no elimina movimientos ni reportes.", color=TEXT),
                                        ft.Text("Otra laptop: inicie vacia o importe el archivo .db anterior.", color=TEXT),
                                        ft.Text(f"Ruta activa:\n{DATABASE_PATH}", color=MUTED, size=12),
                                        self.primary_button("Importar optiparking.db", ft.Icons.UPLOAD_FILE_OUTLINED, self.pick_database),
                                    ],
                                )
                            ),
                        ),
                        ft.Container(
                            expand=4,
                            content=self.panel(
                                ft.Column(
                                    spacing=14,
                                    controls=[
                                        self.heading(
                                            "Pagos y QR",
                                            "Metodos habilitados para el cobro",
                                        ),
                                        self.payment_methods_host,
                                        ft.Row(
                                            controls=[
                                                self.new_payment_method,
                                                ft.IconButton(
                                                    icon=ft.Icons.ADD_CIRCLE_OUTLINE,
                                                    icon_color=PRIMARY,
                                                    tooltip="Agregar metodo",
                                                    on_click=self.add_payment_method,
                                                ),
                                            ]
                                        ),
                                        ft.Divider(color=BORDER),
                                        ft.Text("QR mostrado en vouchers", color=TEXT),
                                        self.payment_qr_status,
                                        ft.OutlinedButton(
                                            "Cambiar imagen QR",
                                            icon=ft.Icons.QR_CODE_2,
                                            on_click=self.pick_payment_qr,
                                        ),
                                    ]
                                )
                            ),
                        ),
                    ],
                ),
            ],
        )

    def refresh_payment_settings(self, update_page=True) -> None:
        methods = self.db.obtener_metodos_pago()
        self.payment_methods_host.content = ft.Column(
            spacing=5,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        self.pill(method, SUCCESS),
                        ft.IconButton(
                            icon=ft.Icons.DELETE_OUTLINE,
                            icon_color=WARNING,
                            tooltip=f"Eliminar {method}",
                            on_click=lambda _, value=method: self.delete_payment_method(value),
                        ),
                    ],
                )
                for method in methods
            ],
        )
        self.payment_qr_status.value = self.db.obtener_qr_pago()
        if update_page:
            self.page.update()

    def refresh_branding(self) -> None:
        self.company_name = self.db.obtener_nombre_empresa()
        self.company_name_field.value = self.company_name
        self.company_logo_status.value = self.db.obtener_logo() or "Sin logo configurado"
        self.setup_window()

    def save_company_name(self, _event) -> None:
        try:
            self.db.actualizar_nombre_empresa(self.company_name_field.value)
            self.refresh_branding()
            self.snack("Nombre del proyecto actualizado.", SUCCESS)
            self.render_shell()
        except ValueError as exc:
            self.snack(str(exc), WARNING)

    async def pick_company_logo(self, _event) -> None:
        files = await self.file_picker.pick_files(
            dialog_title="Seleccionar logo del proyecto",
            allowed_extensions=["png", "jpg", "jpeg"],
            allow_multiple=False,
        )
        if not files:
            return
        source = Path(files[0].path)
        target = DATA_PATH / f"logo_empresa{source.suffix.lower()}"
        try:
            with PILImage.open(source) as image:
                image.verify()
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
            self.db.actualizar_logo(target)
            self.refresh_branding()
            self.snack("Logo del proyecto actualizado.", SUCCESS)
            self.render_shell()
        except (OSError, ValueError) as exc:
            self.snack(f"No se pudo actualizar el logo: {exc}", DANGER)

    def remove_company_logo(self, _event) -> None:
        self.db.quitar_logo()
        self.refresh_branding()
        self.snack("Logo retirado de la identidad visual.", SUCCESS)
        self.render_shell()

    def add_payment_method(self, _event) -> None:
        try:
            self.db.agregar_metodo_pago(self.new_payment_method.value)
            self.new_payment_method.value = ""
            self.refresh_payment_settings()
            self.snack("Metodo de pago agregado.", SUCCESS)
        except ValueError as exc:
            self.snack(str(exc), WARNING)

    def delete_payment_method(self, method) -> None:
        try:
            self.db.eliminar_metodo_pago(method)
            self.refresh_payment_settings()
            self.snack(f"Metodo de pago eliminado: {method}.", SUCCESS)
        except ValueError as exc:
            self.snack(str(exc), WARNING)

    async def pick_payment_qr(self, _event) -> None:
        files = await self.file_picker.pick_files(
            dialog_title="Seleccionar imagen QR de pago",
            allowed_extensions=["png", "jpg", "jpeg"],
            allow_multiple=False,
        )
        if not files:
            return
        source = Path(files[0].path)
        target = DATA_PATH / f"qr_pago{source.suffix.lower()}"
        try:
            with PILImage.open(source) as image:
                image.verify()
            if source.resolve() != target.resolve():
                shutil.copy2(source, target)
            self.db.actualizar_qr_pago(target)
            self.refresh_payment_settings()
            self.snack("Imagen QR de pago actualizada.", SUCCESS)
        except (OSError, ValueError) as exc:
            self.snack(f"No se pudo actualizar el QR: {exc}", DANGER)

    def save_rate(self, _event) -> None:
        try:
            amount = float(self.rate.value)
            self.db.actualizar_tarifa(amount)
            self.snack(f"Tarifa actualizada a {MONEDA} {amount:.2f}.", SUCCESS)
        except ValueError:
            self.snack("Ingrese una tarifa valida.", WARNING)

    def save_capacity(self, _event) -> None:
        try:
            capacity = self.db.actualizar_capacidad_total(self.capacity.value)
            self.capacity.value = str(capacity)
            self.snack(f"Capacidad actualizada: {capacity} sitios.", SUCCESS)
            self.render_shell()
        except ValueError as exc:
            self.snack(str(exc), WARNING)

    def refresh_admin_cameras(self, scan_devices=False, update_page=True) -> None:
        configured = self.db.obtener_camaras()
        physical = self.discover_physical_cameras() if scan_devices else []
        controls = []
        if scan_devices:
            controls.append(
                ft.Text(
                    "Disponibles fisicamente: "
                    + (", ".join(f"Camara {index}" for index in physical) or "Ninguna"),
                    color=SUCCESS if physical else WARNING,
                )
            )
        controls.extend(
            [
                ft.ListTile(
                    leading=ft.Icon(ft.Icons.VIDEOCAM_OUTLINED, color=PRIMARY),
                    title=ft.Text(item["nombre"], color=TEXT),
                    subtitle=ft.Text(
                        f"Rol: {item['tipo']} | Origen: {item['url_origen'] or '-'}",
                        color=MUTED,
                    ),
                    trailing=self.pill(
                        item["estado"],
                        SUCCESS if item["estado"] == "CONECTADA" else WARNING,
                    ),
                )
                for item in configured
            ]
        )
        self.admin_cameras_host.content = ft.Column(controls=controls, spacing=7)
        if update_page:
            self.page.update()

    async def pick_database(self, _event) -> None:
        files = await self.file_picker.pick_files(
            dialog_title="Importar base de datos OptiParking",
            allowed_extensions=["db"],
            allow_multiple=False,
        )
        if not files:
            return
        try:
            target = self.db.importar_base_datos(files[0].path)
            self.rate.value = f"{self.db.obtener_tarifa_activa():.2f}"
            self.refresh_branding()
            self.snack(f"Base importada correctamente en {target}.", SUCCESS)
            self.render_shell()
        except ValueError as exc:
            self.snack(str(exc), DANGER)

    def show_alert_count(self) -> None:
        alerts = self.db.obtener_alertas()
        dialog = ft.AlertDialog(
            bgcolor=SURFACE,
            title=ft.Row(
                controls=[
                    ft.Icon(
                        ft.Icons.NOTIFICATIONS_ACTIVE_OUTLINED
                        if alerts
                        else ft.Icons.NOTIFICATIONS_NONE,
                        color=WARNING if alerts else SUCCESS,
                    ),
                    ft.Text("Notificaciones", color=TEXT),
                ]
            ),
            content=ft.Container(
                width=540,
                content=ft.Column(
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=10,
                    controls=(
                        [
                            ft.Text(
                                f"{len(alerts)} notificacion(es) activa(s)",
                                color=MUTED,
                                size=12,
                            ),
                            *[
                                ft.Container(
                                    bgcolor=SURFACE_ALT,
                                    border=ft.Border(
                                        left=ft.BorderSide(
                                            4,
                                            DANGER
                                            if item["nivel"] == "ALTA"
                                            else WARNING,
                                        )
                                    ),
                                    border_radius=10,
                                    padding=13,
                                    content=ft.Column(
                                        tight=True,
                                        spacing=5,
                                        controls=[
                                            ft.Text(
                                                item["tipo"].replace("_", " "),
                                                color=WARNING
                                                if item["nivel"] != "ALTA"
                                                else DANGER,
                                                size=11,
                                                weight=ft.FontWeight.BOLD,
                                            ),
                                            ft.Text(item["mensaje"], color=TEXT),
                                        ],
                                    ),
                                )
                                for item in alerts
                            ],
                        ]
                        if alerts
                        else [
                            ft.Text(
                                "No hay notificaciones activas.",
                                color=MUTED,
                            )
                        ]
                    ),
                ),
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda _: self.close_dialog(dialog))
            ],
        )
        self.open_dialog(dialog)


def main(page: ft.Page) -> None:
    OptiParkingDesktop(page)


def run_app() -> None:
    ft.run(main)


if __name__ == "__main__":
    run_app()
