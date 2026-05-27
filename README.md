# OptiParking Desktop

Sistema de estacionamiento de escritorio hecho completamente en Python con
Flet, SQLite, vision artificial y exportacion de reportes. No necesita pagina
web ni servidor para operar.

## Pantallas y funciones

- Pantalla inicial con acceso `Ingresar con camara` o `Ingresar como administrador`.
- Video de camara en vivo con deteccion YOLO y lectura OCR continua, mas entrada
  manual para corregir o confirmar una lectura.
- Monitor OpenCV fluido por defecto y opcion de vista integrada en Flet para
  operar dentro de una sola ventana.
- Notificaciones consultables desde el icono de campana para operadores y
  administradores.
- Busqueda y seleccion de camara conectada, asignando su rol como `Entrada` o
  `Salida`.
- Registro automatico al confirmar una placa por seguimiento; el registro
  manual queda reservado para excepciones de lectura.
- Registro de entrada, salida, cobro y comprobante PDF con QR configurable.
- Salida con opcion de dejar pago pendiente o cobrar e imprimir voucher PDF.
- Dashboard moderno con ocupacion, disponibilidad, caja y actividad reciente.
- Control de aforo: al llenarse la playa se bloquean nuevas entradas y se
  muestra un aviso destacado al operador y administrador.
- Caja con PDF rapido del dia y reportes por rango de fechas en PDF y Excel,
  mediante ventana normal de guardado para elegir la ubicacion del archivo.
- Analitica con graficos de flujo, proyeccion, ranking y alertas.
- Acceso administrador sin modulo de camara, dedicado a datos, caja, reportes,
  analitica, cámaras disponibles/activas, capacidad de sitios, tarifa e
  importacion de una base anterior.
- Identidad configurable: nombre de empresa y logo aplicados a la interfaz,
  tickets y reportes nuevos.

## Persistencia de datos

La base activa siempre se guarda en:

```text
data/optiparking.db
```

| Situacion | Comportamiento |
| --- | --- |
| Primera instalacion | Si no existe `data/optiparking.db`, se crea una base nueva. |
| Uso normal | Cada ingreso, pago o ajuste queda guardado. Reiniciar no borra nada. |
| Otra laptop | Inicia con su propia base vacia si no se traslada el archivo `.db`. |
| Migracion | En `Configuracion > Importar optiparking.db`, la base elegida se valida, copia a `data/` y recupera sus datos. |

Una base antigua ubicada en la raiz del proyecto (`optiparking.db`) se puede
recuperar con el boton de importacion del panel administrativo.

## Inicio rapido

Instale las dependencias y ejecute la aplicacion:

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

Ingreso administrativo inicial:

```text
Usuario: Administrador
Clave:   1234
```

Para una instalacion real cambie la clave antes de iniciar:

```powershell
$env:OPTIPARKING_ADMIN_PASSWORD="una-clave-segura"
.\.venv\Scripts\python.exe main.py
```

## Configuracion

| Variable | Uso |
| --- | --- |
| `OPTIPARKING_ADMIN_PASSWORD` | Clave del acceso administrador. |
| `OPTIPARKING_DB_PATH` | Ruta alternativa de la base SQLite. |
| `OPTIPARKING_REPORT_DIR` | Directorio auxiliar de reportes PDF y Excel. |
| `OPTIPARKING_TARIFA_HORA` | Tarifa inicial por hora. |
| `TESSERACT_PATH` | Ruta del ejecutable OCR Tesseract. |
| `MODEL_PATH` | Ruta del modelo YOLO de placas. |

## Estructura

```text
main.py                 punto de arranque de escritorio
desktop_app.py          interfaz Flet y flujo operativo
core/                   deteccion YOLO y OCR
core/parking_math.py    formulas de importe, ocupacion y proyeccion
ui/database_manager.py  persistencia SQLite y reglas de negocio
ui/ticket_generator.py  comprobantes PDF locales
ui/report_generator.py  reportes PDF/Excel y graficos por periodo
assets/                 QR utilizado para cobros
data/                   base de datos persistente
reportes/               soporte interno para generacion y pruebas
tests/                  pruebas del flujo de negocio
```

## Notas de camara

La pantalla del operador inicia la transmision al pulsar `Iniciar modelo y camara`.
En `Visualizacion`, `Ventana OpenCV (mas fluida)` abre un monitor de video
separado; los botones, el rol Entrada/Salida y los registros permanecen en
Flet. Pulse `Q` o `Esc` en ese monitor para cerrarlo. Si se necesita trabajar
en una sola ventana, seleccione `Integrada en Flet`; su previsualizacion se
limita para no sobrecargar el panel.

Mientras la camara esta activa, analiza periodicamente los cuadros con YOLO y
Tesseract. La captura y la deteccion trabajan por separado:
cada vehiculo recibe un identificador de seguimiento y la placa solo se muestra
al obtener consenso de varias lecturas, evitando cambios bruscos o parpadeo.
Con el rol `Entrada`, la placa confirmada genera su ingreso automaticamente.
Con el rol `Salida`, genera el calculo y abre un dialogo para confirmar el
pago, exportar el voucher PDF o dejar el monto pendiente para caja.
Si una placa no puede leerse por iluminacion o angulo, el operador puede
ingresarla manualmente y conservar el mismo flujo de datos y cobro.

En `Configuracion > Pagos y QR`, el administrador puede agregar o retirar
metodos de pago y reemplazar la imagen QR incluida en los comprobantes.

En `Configuracion > Identidad del proyecto`, puede cambiar el nombre visible
y cargar un logo. Los cambios se usan en la interfaz y en documentos generados
posteriormente.

## Formulas de negocio

Las formulas matematicas se encuentran separadas en `core/parking_math.py`:

- `calcular_importe`: minutos facturados y monto segun tarifa por hora.
- `porcentaje_ocupacion`: porcentaje ocupado respecto de la capacidad.
- `proyectar_ocupacion`: estimacion usando entradas y salidas recientes.
- `promedio_redondeado`: promedios de permanencia de los reportes.
