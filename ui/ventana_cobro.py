# ui/ventana_cobro.py
import customtkinter as ctk
from PIL import Image, ImageTk

class VentanaCobro(ctk.CTkToplevel):
    def __init__(self, parent, datos_ticket, path_qr, callback_confirmar, callback_cancelar=None):
        super().__init__(parent)
        
        self.parent = parent
        self.datos = datos_ticket
        self.callback_confirmar = callback_confirmar
        self.callback_cancelar = callback_cancelar
        
        self.title("PROCESAR COBRO Y EMISIÓN DE TICKET")
        self.geometry("450x650")
        self.resizable(False, False)
        
        # Forzar foco y comportamiento modal
        self.transient(parent)
        self.grab_set()
        
        # Componentes de la interfaz emergente
        lbl_titulo = ctk.CTkLabel(self, text="DETALLES DE SALIDA VEHICULAR", font=ctk.CTkFont(size=18, weight="bold"), text_color="#2ecc71")
        lbl_titulo.pack(pady=15)
        
        # Tarjeta de Datos
        card_info = ctk.CTkFrame(self, fg_color="#2b2b2b", width=400, height=180)
        card_info.pack(padx=20, pady=5)
        card_info.pack_propagate(False)
        
        ctk.CTkLabel(card_info, text=f"PLACA: {self.datos['placa']}", font=ctk.CTkFont(size=22, weight="bold")).pack(pady=5)
        ctk.CTkLabel(card_info, text=f"Ingreso: {self.datos['entrada']}", font=ctk.CTkFont(size=13)).pack(anchor="w", padx=20)
        ctk.CTkLabel(card_info, text=f"Salida: {self.datos['salida']}", font=ctk.CTkFont(size=13)).pack(anchor="w", padx=20)
        ctk.CTkLabel(card_info, text=f"Tiempo Transcurrido: {self.datos['tiempo']}", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=20)
        
        self.lbl_monto = ctk.CTkLabel(card_info, text=f"TOTAL A PAGAR: S/ {self.datos['monto']:.2f}", font=ctk.CTkFont(size=18, weight="bold"), text_color="#e74c3c")
        self.lbl_monto.pack(pady=10)

        # Cargar QR de pago Yape para el cobro presencial.
        try:
            img_qr = Image.open(path_qr).resize((150, 150))
            img_tk = ImageTk.PhotoImage(img_qr)
            lbl_qr = ctk.CTkLabel(self, image=img_tk, text="")
            lbl_qr.image = img_tk
            lbl_qr.pack(pady=10)
        except Exception as e:
            ctk.CTkLabel(self, text="[Error al cargar vista QR]").pack(pady=10)

        ctk.CTkLabel(self, text="Metodo de pago:", font=ctk.CTkFont(weight="bold")).pack(pady=(4, 3))
        self.metodo_pago = ctk.CTkOptionMenu(
            self, values=["EFECTIVO", "TARJETA", "YAPE", "PLIN"]
        )
        self.metodo_pago.set("EFECTIVO")
        self.metodo_pago.pack(pady=(0, 10))

        # Botón de Confirmación de Pago
        btn_pagar = ctk.CTkButton(self, text="CONFIRMAR PAGO Y ABRIR BARRERA", fg_color="#2ecc71", hover_color="#27ae60", font=ctk.CTkFont(weight="bold"), height=40, command=self.ejecutar_pago)
        btn_pagar.pack(fill="x", padx=40, pady=15)
        
        # Evento de cierre manual
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

    def ejecutar_pago(self):
        # Enviar confirmación al backend
        self.callback_confirmar(
            self.datos['id_ingreso'],
            self.datos['tiempo'],
            self.datos['monto'],
            self.metodo_pago.get(),
        )
        self.grab_release()
        self.destroy()

    def on_closing(self):
        if self.callback_cancelar:
            self.callback_cancelar()
        self.grab_release()
        self.destroy()
