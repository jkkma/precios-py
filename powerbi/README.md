# Referencia de precios DNCP — Proyecto Power BI (PBIP)

Proyecto nativo de **Power BI Desktop (PBIP)** en español con modelo semántico en formato **TMDL** e informe en formato **PBIR**, alimentado directamente desde `../data/powerbi.csv` y `../data/powerbi_metricas.csv`.

Este informe acompaña el análisis y la validación del piloto con datos de la **DNCP (Paraguay)**. Para cotizar las presentaciones guiadas, usá la [demo portátil para navegador](../dist/Referencia-de-precios.html). El informe de Power BI explora las líneas históricas de convocatoria y sus métricas, con abstención explícita cuando falta evidencia.

## Estructura del proyecto

- `ReferenciaPreciosDNCP.pbip` — Archivo de entrada del proyecto Power BI (abre el informe y el modelo semántico en modo edición).
- `ReferenciaPreciosDNCP.SemanticModel/` — Modelo semántico en modo **Import** (TMDL, cultura `es-ES`, lectura CSV en `en-US` UTF-8):
  - `definition/expressions.tmdl` — Parámetro documentado **`CarpetaDatos`** y consulta compartida `OrigenCasosCSV`.
  - `definition/tables/Casos.tmdl` — 29 columnas exactas de `data/powerbi.csv` más columnas derivadas de normalización (`referencia_unitaria_pyg`, `caso_etiqueta`, banderas `tiene_normalizacion` / `tiene_rango` / `tiene_estimacion` y `estado_caso`).
  - `definition/tables/Antecedentes.tmdl` — Hasta 3 adjudicaciones anteriores comparables (`par1_*` a `par3_*`) normalizadas en filas y enlazadas por `id` con URLs clicables hacia la DNCP.
  - `definition/tables/MetricasValidacion.tmdl` — Métricas temporales fuera de muestra de `data/powerbi_metricas.csv` (`ventana`, `n`, `error_modelo`, `error_mediana`, `mejora_relativa`, `estado`).
  - `definition/tables/OfertaIngresada.tmdl` — Parámetro numérico desconectado (`GENERATESERIES(0, 10000000, 100)`, es decir, **₲ 0 a ₲ 10.000.000 en pasos de ₲ 100**). El valor **`0`** usa la referencia pública publicada (`Casos[referencia_pyg]`) si existe; cualquier monto **`> 0`** evalúa la oferta bruta ingresada por presentación original (aunque `referencia_pyg` esté vacío). Si necesitás evaluar presentaciones por encima de ₲ 10.000.000 o pasos distintos, editá los límites en `OfertaIngresada.tmdl`.
  - `definition/tables/SerieComparacion.tmdl` — Eje desconectado para que las barras de rango/estimación desaparezcan automáticamente (`BLANK()`) cuando el modelo no está disponible o el caso se abstiene.
  - `definition/tables/_Medidas.tmdl` — Medidas DAX en español con formato `₲ #,##0`, protección ante selección múltiple, verificación independiente de `divisor > 0` y reglas de abstención honesta.
- `ReferenciaPreciosDNCP.Report/` — Informe PBIR de dos páginas (1280×720) con tema editorial personalizado (`TemaPreciosDNCP.json`):
  1. **Evaluación de cotización**: selector de familia, caso histórico y parámetro numérico **Oferta ₲ (0=ref, ≤10M)** en modo valor único; tarjetas de cotización normalizada, rango de referencia, lectura de la oferta y adjudicado histórico; gráfico comparativo por unidad base; tabla de hasta 3 adjudicaciones anteriores con enlaces DNCP; ficha de normalización y motivo/abstención.
  2. **Validación histórica**: estado de habilitación del piloto, mejora relativa ponderada frente a la mediana base, error absoluto logarítmico mediano por ventana temporal y desglose de cobertura vs. abstención por familia.
- `validate_powerbi.py` — Validador automático de estructura PBIP/PBIR/TMDL, referencias de campos, solapamiento de visuales y contrato CSV.

## Cómo abrir y actualizar en Power BI Desktop

1. Abrí **`ReferenciaPreciosDNCP.pbip`** con Power BI Desktop (versión 2024 o superior con soporte PBIP/PBIR/TMDL).
2. En la cinta **Inicio**, hacé clic en **Transformar datos → Editar parámetros**.
3. Cambiá el parámetro **`CarpetaDatos`** a la ruta local de la carpeta `data` del repositorio (por ejemplo: `C:\repos\precios-py\data`).
   - Las consultas normalizan automáticamente barras finales (`\` o `/`), leen UTF-8 con delimitador coma `,`, aplican cultura `en-US` para decimales `.` y fechas `YYYY-MM-DD`, y convierten celdas numéricas/URL vacías en `null`.
4. Confirmá con **Aceptar** y hacé clic en **Aplicar cambios** / **Actualizar**.

## Principios de honestidad analítica incorporados

- **Ingreso nativo de oferta en guaraníes aun sin referencia pública:** como muchos llamados históricos no publican `referencia_pyg`, el segmentador **Oferta ₲ (0=ref, ≤10M)** permite escribir o deslizar un monto bruto por presentación (`₲ 100` a `₲ 10.000.000` en pasos de `₲ 100`) y dividirlo automáticamente por `Casos[divisor]`. En `0`, recurre a `Casos[referencia_pyg]` si existe; si tampoco existe, solicita ingresar una oferta sin inventar valores.
- **Verificación independiente del divisor:** si el caso no tiene un `divisor > 0` verificable en la publicación inicial, la cotización normalizada devuelve `BLANK()` y muestra *"Abstención · No normalizable"* aunque el comprador ingrese una oferta en guaraníes.
- **Sin sumas entre unidades incompatibles:** las tarjetas y el gráfico de evaluación exigen un caso único (`HASONEVALUE(Casos[id])`); con múltiples casos seleccionados muestran un aviso o resumen de cartera en lugar de promediar guaraníes por resma con guaraníes por litro o cartucho.
- **Desaparición honesta del rango:** si `inferior_pyg`, `superior_pyg` o `estimacion_unitaria_pyg` faltan o el caso se abstiene, las medidas numéricas devuelven `BLANK()`—las barras de rango desaparecen del gráfico y las tarjetas muestran explícitamente *"Sin rango disponible"* junto con el `motivo` real del caso.
- **Evaluación temporal sin exageraciones:** cuando `powerbi_metricas.csv` tiene celdas vacías o `n = 0`, las tarjetas muestran *"Sin comparación evaluable"* y el gráfico de errores omite ventanas sin datos en lugar de dibujar ceros ficticios.

## Validación local (sin necesidad de Windows)

```bash
python3 powerbi/validate_powerbi.py
```

Comprueba todos los archivos `.pbip`, `.platform`, `.pbism`, `.pbir`, PBIR JSON, sintaxis/indentación TMDL, integridad de referencias entre visuales y modelo, ausencia de solapamientos de layout y compatibilidad exacta con `data/powerbi.csv` y `data/powerbi_metricas.csv`.

## Fuente de datos

Los CSV reúnen una muestra seleccionada y normalizada de la Dirección Nacional de Contrataciones Públicas de Paraguay. [Portal de datos abiertos](https://www.contrataciones.gov.py/datos/) · [Licencia CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
