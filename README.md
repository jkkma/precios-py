# Referencia de precios · Compras públicas de Paraguay

La herramienta ayuda a una persona de compras a poner una cotización en contexto con adjudicaciones públicas anteriores de Paraguay.

- Elegí papel A4, agua envasada o un cartucho negro identificable, junto con su presentación y la fecha de corte.
- Ingresá el precio total de la presentación en guaraníes. El resultado muestra la conversión a una misma unidad y, cuando hay evidencia suficiente, la mediana y el rango histórico.
- Revisá las fechas, cantidades y condiciones en las fuentes. Los precios son nominales y corresponden a compras públicas.
- Si faltan datos para identificar una presentación o no hay suficientes compras comparables, la herramienta explica la limitación.
- La demo para navegador funciona sin conexión. Abrir las fuentes de la DNCP requiere Internet.

## Abrir la herramienta

- **Navegador.** Abrí [Referencia-de-precios.html](dist/Referencia-de-precios.html). Funciona sin conexión. Los enlaces de evidencia abren la DNCP y requieren Internet.
- **Power BI para análisis y validación.** En Power BI Desktop para Windows, extraé [Precios-PY-Power-BI.zip](dist/Precios-PY-Power-BI.zip), abrí `powerbi/ReferenciaPreciosDNCP.pbip`, configurá el parámetro `CarpetaDatos` con la ruta absoluta a la carpeta `data` extraída y actualizá. El proyecto incluye una página de cotizaciones y otra de validación. [Guía del informe](powerbi/README.md)

## Probar una cotización

Elegí papel A4 y la caja de diez resmas de 500 hojas. Podés pulsar **Probar ejemplo: ₲ 280.000 por caja de 10 resmas**, o escribir **280.000**, **280000** o pegar **Gs. 280.000** y pulsar **Comparar oferta**. La herramienta interpreta ₲ 280.000 por caja y muestra **₲ 28.000 por resma**. El resultado identifica la fecha de corte, la mediana disponible y las compras que la sustentan. Los montos de los ejemplos son ilustrativos.

El botón **Ver una compra histórica** permite reproducir convocatorias. Podés consultar las especificaciones originales, comparar un precio y luego revelar la adjudicación conocida posteriormente. Si falta el contenido de la caja, la moneda o la evidencia para comparar, la pantalla explica por qué se abstiene.

## Modelo y evaluación

El normalizador usa reglas explícitas sobre las descripciones en español, las especificaciones y la unidad de venta. Distingue cajas de resmas, litros de botellas y cartuchos originales de compatibles. El mismo código normaliza las compras históricas y la oferta de entrada.

El candidato prospectivo entrena tres regresores de árboles potenciados para los cuantiles 10, 50 y 90 del logaritmo del precio relativo a la mediana histórica. Recibe la familia, la especificación, el mes, el año y estadísticas de precios publicados antes de la convocatoria. El ajuste conformal usa procesos anteriores independientes. La referencia simple exige cinco procesos distintos y dos compradores en los últimos 365 días. Sus percentiles 10 y 90 describen los precios anteriores.

La primera ventana de validación cubre julio–diciembre de 2024 y la segunda todo 2025. Los datos de 2026 se reservaron. El modelo debe superar criterios de precisión del normalizador, cobertura, soporte y mejora frente a la mediana en ambas ventanas. La evaluación puntúa sobre los mismos casos con precio observado y publica la cobertura sobre todas las líneas elegibles. La cotización guiada queda fuera de ese denominador.

Un segundo experimento entrena árboles de cuantiles sobre fichas de adjudicación, donde las especificaciones suelen ser más completas. Sus métricas y el archivo del modelo se guardan por separado. El conjunto principal permite abrir cada ejemplo en el pliego original. El importador conserva las fechas y los vínculos de procedencia. No se deduce el régimen jurídico de una compra a partir del año. La primera revisión documentó dos errores en la identificación de tóner. Se corrigieron y se excluyeron todos los procesos de ese conjunto de la revisión final. Ambas revisiones fueron realizadas por un agente de IA sin acceso a predicciones durante el etiquetado. La revisión documental del normalizador identifica al revisor y registra la especificación, el divisor esperado y su justificación por línea. [Evaluación completa](data/evaluation.json) · [Auditoría de desarrollo](data/normalization_development.json) · [Revisión de normalización](data/normalization_audit.json)

## Resultados de la muestra incluida

| Indicador | Resultado |
| --- | --- |
| Evidencia de apertura | 1.337 líneas de 311 convocatorias distintas |
| Historial de adjudicaciones | 6.194 líneas publicadas de 2021 a 2025 |
| Mediana disponible en la validación | 2 de 179 líneas en julio–diciembre de 2024 y 0 de 241 en 2025 |
| Comparación con precio referencial del comprador | 0 de las 420 líneas con un precio referencial verificable al abrir la convocatoria |
| Auditoría final de normalización | 28 líneas revisadas. En las familias del piloto, 5 de 8 aceptadas coincidieron exactamente en clave y divisor. Dos de las tres discrepancias de clave involucraron representación de SKU o alias. |
| Modelo experimental de adjudicaciones | 138 líneas de 90 procesos para entrenar. En la primera ventana pudo estimar 6 de 20 casos. Los intervalos contuvieron 5 de los 6 precios. Ningún caso permitió compararlo con la mediana. En la segunda ventana estimó 0 de 37 casos. |

Seis de las diez combinaciones guiadas de producto, presentación y fecha tienen una mediana. El selector indica cuándo falta evidencia para calcularla. El piloto de predicción en convocatoria no consiguió entrenamiento y calibración suficientes en ninguna de las dos ventanas. La herramienta muestra medianas y rangos descriptivos. El experimento de adjudicación tiene su propio [artefacto de scikit-learn](data/experimental_quantile.joblib).

## Reproducir con los datos incluidos

Desde la raíz del proyecto, con Python 3.12, ejecutá lo siguiente.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pipeline.merge_openings
.venv/bin/python -m pipeline.evaluate
.venv/bin/python -m pipeline.export_report
.venv/bin/python -m pipeline.package_report
.venv/bin/python -m unittest discover -s tests
```

Para servir la versión con ficheros separados, ejecutá `python3 -m http.server 8080 --directory site` y abrí `http://localhost:8080`. La versión portátil incluye los mismos datos y el mismo código.

## Procedencia y alcance

La DNCP publica los datos bajo CC BY 4.0. Este proyecto selecciona, cruza y normaliza una muestra. Cada fila conserva sus enlaces y los manifiestos permiten verificar las fuentes y los archivos descargados. El volumen de datos cambia cuando el portal vuelve a publicar. [Datos abiertos de la DNCP](https://www.contrataciones.gov.py/datos/) · [Licencia](https://creativecommons.org/licenses/by/4.0/) · [Archivos de adjudicación](data/peer_sources.json) · [Fuentes de apertura](data/sources.json)

Para reconstruir una muestra nueva, corré `python -m pipeline.peer_history`, `python -m pipeline.ingest`, `python -m pipeline.bulk_openings` y `python -m pipeline.merge_openings` en ese orden con el entorno activado. El importador REST limita las consultas anónimas. Los pliegos de versión uno y las fechas de publicación sustentan la vista histórica. Si cambia el corpus, generá la nueva muestra con `python -m pipeline.evaluate --audit-sample muestra.json` y volvé a documentar las decisiones de normalización antes de interpretar sus métricas.

Las especificaciones, impuestos, entregas y volúmenes pueden variar. Los resultados ayudan a investigar una cotización. El conjunto contiene compras de organismos públicos y carece de precios de compra internos de empresas.
