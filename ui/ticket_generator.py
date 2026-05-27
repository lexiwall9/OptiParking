import os

from PIL import Image, ImageDraw, ImageFont

from config import YAPE_QR_PATH


class TicketGenerator:
    QR_DIR = "tickets_qr"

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
    def generar_ticket(cls, datos, qr_path=None, logo_path=None):
        """Create a printable local PDF receipt that displays the payment QR."""
        token = datos["qrToken"]
        placa = datos["placa"]
        os.makedirs(cls.QR_DIR, exist_ok=True)
        qr_path = qr_path or YAPE_QR_PATH
        pdf_path = os.path.join(cls.QR_DIR, f"ticket_{token}.pdf")

        if not os.path.exists(qr_path):
            raise FileNotFoundError(f"No se encontro el QR de pago configurado: {qr_path}")

        cls._generar_pdf(datos, qr_path, pdf_path, logo_path=logo_path)
        return qr_path, None, pdf_path

    @classmethod
    def _generar_pdf(cls, datos, qr_path, pdf_path, preview_path=None, logo_path=None):
        page = Image.new("RGB", (720, 1320), "white")
        draw = ImageDraw.Draw(page)
        navy = "#142640"
        green = "#138345"
        gray = "#64748b"
        line = "#d9e2ec"
        title = cls._font(42, bold=True)
        subtitle = cls._font(22, bold=True)
        normal = cls._font(23)
        strong = cls._font(29, bold=True)
        small = cls._font(19)

        draw.rectangle((0, 0, 720, 1320), fill="white")
        draw.rectangle((0, 0, 720, 120), fill=navy)
        draw.text((48, 34), datos["nombrePlaya"][:25].upper(), fill="white", font=title)
        if logo_path and os.path.exists(logo_path):
            with Image.open(logo_path) as logo_source:
                logo_img = logo_source.convert("RGBA")
                logo_img.thumbnail((86, 86))
            page.paste(logo_img, (720 - logo_img.width - 42, 17), logo_img)
        draw.text((48, 154), datos["nombrePlaya"], fill=green, font=subtitle)
        draw.text((48, 205), f"TICKET #{datos['ticketId']:06d}", fill=gray, font=normal)
        draw.line((48, 252, 672, 252), fill=line, width=3)

        draw.text((48, 290), "PLACA DETECTADA", fill=gray, font=small)
        draw.text((48, 325), datos["placa"], fill=navy, font=cls._font(60, bold=True))
        draw.text((48, 420), "Ingreso:", fill=gray, font=normal)
        draw.text((220, 420), datos["entrada"], fill=navy, font=strong)
        draw.text((48, 472), "Estado:", fill=gray, font=normal)
        estado_visible = datos["estado"].replace("PENDIENTE_PAGO", "PENDIENTE DE PAGO").replace("_", " ")
        draw.text((220, 472), estado_visible, fill=green, font=strong)

        detalle_y = 525
        if datos.get("salida"):
            draw.text((48, detalle_y), "Salida:", fill=gray, font=normal)
            draw.text((220, detalle_y), datos["salida"], fill=navy, font=normal)
            detalle_y += 42
            draw.text((48, detalle_y), "Tiempo:", fill=gray, font=normal)
            draw.text((220, detalle_y), datos["tiempo"], fill=navy, font=normal)
            detalle_y += 42
            etiqueta = "Monto pagado:" if datos["estado"] == "PAGADO" else "Monto por pagar:"
            draw.text((48, detalle_y), etiqueta, fill=gray, font=normal)
            draw.text((260, detalle_y), f"S/ {datos['monto']:.2f}", fill=green, font=strong)
            detalle_y += 48
        if datos.get("metodoPago"):
            draw.text((48, detalle_y), "Pago:", fill=gray, font=normal)
            draw.text((220, detalle_y), f"{datos['metodoPago']} - {datos['fechaPago']}", fill=navy, font=small)
            detalle_y += 46

        qr_y = detalle_y + 25
        with Image.open(qr_path) as qr_source:
            qr_img = qr_source.convert("RGB")
            qr_img.thumbnail((330, 330))
        page.paste(qr_img, ((720 - qr_img.width) // 2, qr_y))
        info_y = qr_y + 340
        draw.text((125, info_y), "Pague escaneando el QR configurado", fill=navy, font=subtitle)
        draw.text((48, info_y + 55), "Codigo de control:", fill=gray, font=small)
        draw.text((48, info_y + 87), datos["qrToken"], fill=navy, font=small)
        draw.text((48, info_y + 145), "Conserve este ticket hasta la salida.", fill=navy, font=small)
        if preview_path:
            page.save(preview_path, "PNG")
        page.save(pdf_path, "PDF", resolution=150.0)
