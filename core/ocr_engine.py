import re

import cv2
import pytesseract


class OCREngine:
    def __init__(self, tesseract_path):
        pytesseract.pytesseract.tesseract_cmd = tesseract_path
        self.config = (
            "--psm 7 --oem 3 "
            "-c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        )

    def extract_plate(self, crop):
        """Read a plate from multiple enhanced variants of the same crop."""
        if crop is None or crop.size == 0:
            return ""

        height, width = crop.shape[:2]
        if height > 14 and width > 14:
            margin_x = max(2, int(width * 0.03))
            margin_y = max(2, int(height * 0.08))
            crop = crop[margin_y : height - margin_y, margin_x : width - margin_x]

        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        scale = max(2.0, min(3.0, 230 / max(gray.shape[0], 1)))
        gray = cv2.resize(
            gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
        )
        gray = cv2.bilateralFilter(gray, 7, 45, 45)
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
        _, otsu = cv2.threshold(
            contrast, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )
        adaptive = cv2.adaptiveThreshold(
            contrast,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31,
            9,
        )

        readings = []
        for image in (contrast, otsu, adaptive, cv2.bitwise_not(otsu)):
            try:
                text = pytesseract.image_to_string(image, config=self.config).upper()
            except Exception as exc:
                print(f"[OCR ERROR] Fallo en motor Tesseract: {exc}")
                return ""
            candidate = "".join(re.findall(r"[A-Z0-9]", text))
            if len(candidate) == 6:
                readings.append(candidate)

        return max(set(readings), key=readings.count) if readings else ""
