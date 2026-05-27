"""Business calculations used by parking persistence and reporting."""

from __future__ import annotations

import math
from datetime import datetime


def calcular_importe(hora_ingreso, tarifa_hora, hora_salida=None):
    """Calculate elapsed parking time and payable amount by billed minutes."""
    salida_dt = hora_salida or datetime.now()
    entrada_dt = datetime.strptime(hora_ingreso, "%Y-%m-%d %H:%M:%S")
    diferencia = max((salida_dt - entrada_dt).total_seconds(), 60)
    minutos = max(1, math.ceil(diferencia / 60))
    monto = round(minutos * float(tarifa_hora) / 60, 2)
    horas, minutos_res = divmod(minutos, 60)
    dias, horas_res = divmod(horas, 24)
    partes = []
    if dias:
        partes.append(f"{dias}d")
    if horas_res or dias:
        partes.append(f"{horas_res}h")
    partes.append(f"{minutos_res}m")
    return " ".join(partes), monto


def porcentaje_ocupacion(ocupados, capacidad):
    if not capacidad:
        return 0
    return round((ocupados / capacidad) * 100)


def proyectar_ocupacion(activos, entradas_recientes, salidas_recientes, capacidad):
    tendencia = entradas_recientes - salidas_recientes
    return min(capacidad, max(0, activos + max(0, tendencia)))


def promedio_redondeado(valores):
    return round(sum(valores) / len(valores)) if valores else 0
