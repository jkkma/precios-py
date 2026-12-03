"use strict";

const $ = (id) => document.getElementById(id);
const moneyFormat = new Intl.NumberFormat("es-PY", {
  maximumFractionDigits: 2,
});
const percentFormat = new Intl.NumberFormat("es-PY", {
  style: "percent",
  maximumFractionDigits: 1,
});
const numberFormat = new Intl.NumberFormat("es-PY", {
  maximumFractionDigits: 3,
});
const money = (value) =>
  Number.isFinite(value) ? `₲ ${moneyFormat.format(value)}` : "No disponible";
const validPrice = (value) => Number.isFinite(value) && value > 0;
const unit = (item) =>
  item.unit === "500 hojas A4" ? "resma de 500 hojas" : item.unit || "unidad";
const dateText = (value) => {
  const match = String(value || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${match[3]}/${match[2]}/${match[1]}` : "Fecha no disponible";
};
const text = (tag, content, className) => {
  const node = document.createElement(tag);
  if (content !== null && content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
};

let data;
let current;
let mode = "quote";
let isExample = false;

function addLink(container, label, url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return;
    const link = text("a", `${label} ↗`);
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    container.append(link);
  } catch {
    // A record without a usable link stays visible without a link.
  }
}

function addOptions(select, options, selected) {
  select.textContent = "";
  for (const [value, label] of options) {
    const option = text("option", label);
    option.value = value;
    select.append(option);
  }
  if (options.some(([value]) => value === selected)) select.value = selected;
}

function catalogCases() {
  return data.cases.filter((item) => item.kind === "catalog");
}
function productKey(item) {
  return item.product_id || item.family;
}
function presentationKey(item) {
  return item.presentation_id || item.raw_unit;
}
function uniqueOptions(items, key, label) {
  return [...new Map(items.map((item) => [key(item), label(item)])).entries()];
}

function updatePresentations(preferred) {
  const cases = catalogCases().filter(
    (item) => productKey(item) === $("product-select").value,
  );
  const options = uniqueOptions(
    cases,
    presentationKey,
    (item) => item.presentation_label || item.raw_unit,
  );
  addOptions($("presentation-select"), options, preferred);
  updateCutoffs();
}
function updateCutoffs(preferred) {
  const cases = catalogCases()
    .filter(
      (item) =>
        productKey(item) === $("product-select").value &&
        presentationKey(item) === $("presentation-select").value,
    )
    .sort((a, b) => b.date.localeCompare(a.date));
  const available = cases.find((item) => validPrice(item.estimate));
  const selected =
    preferred && cases.some((item) => item.date === preferred)
      ? preferred
      : (available || cases[0])?.date;
  addOptions(
    $("cutoff-select"),
    cases.map((item) => [
      item.date,
      `${dateText(item.date)}${validPrice(item.estimate) ? "" : " · sin mediana"}`,
    ]),
    selected,
  );
  selectCurrent();
}
function chosenCase() {
  if (mode === "history")
    return data.cases.find(
      (item) => String(item.id) === $("case-select").value,
    );
  return catalogCases().find(
    (item) =>
      productKey(item) === $("product-select").value &&
      presentationKey(item) === $("presentation-select").value &&
      item.date === $("cutoff-select").value,
  );
}
function exampleAmount(item) {
  const key = item.presentation_id || "";
  if (key === "papel-caja" || /caja de 10 resmas/i.test(item.raw_unit || ""))
    return 280000;
  if (key === "papel-resma") return 28000;
  if (key === "agua-botella") return 1500;
  if (key === "agua-paquete") return 18000;
  if (key.startsWith("toner")) return 600000;
  return null;
}
function parseMoney(raw) {
  const cleaned = raw
    .trim()
    .replace(/^(?:₲|gs\.?|pyg)\s*/i, "")
    .trim();
  if (!cleaned) return { error: "Ingresá un monto mayor que cero." };
  if (!/^(?:\d+|\d{1,3}(?:\.\d{3})+)$/.test(cleaned)) {
    return {
      error:
        "Revisá el monto. Usá guaraníes enteros, por ejemplo 280000 o 280.000.",
    };
  }
  const value = Number(cleaned.replace(/\./g, ""));
  if (!Number.isSafeInteger(value) || value <= 0)
    return { error: "Ingresá un monto válido mayor que cero." };
  return { value };
}
function clearError() {
  $("quote-error").textContent = "";
  $("quote").removeAttribute("aria-invalid");
  $("quote").setAttribute("aria-describedby", "quote-hint");
}
function updateInterpretation() {
  const { value } = parseMoney($("quote").value);
  $("interpreted").textContent =
    validPrice(value) && validPrice(current?.divisor)
      ? `Interpretado: ${money(value)} por ${current.raw_unit || "presentación"} · ${money(value / current.divisor)} por ${unit(current)}.`
      : "";
}
function unavailableReason(item) {
  return (
    item.reason ||
    "Faltan datos para comparar esta presentación. Revisá las especificaciones en la fuente."
  );
}
function selectCurrent() {
  current = chosenCase();
  if (!current) return;
  const supported = validPrice(current.divisor);
  const history = mode === "history";
  $("quote").value = "";
  isExample = false;
  clearError();
  updateInterpretation();
  $("quote-label").textContent =
    `Precio por ${current.raw_unit || "presentación"}`;
  $("quote-hint").textContent =
    "Ingresá el monto total en guaraníes, por ejemplo 280.000 o 280000.";
  $("quote-entry").hidden = !supported;
  $("compare-button").hidden = !supported;
  $("input-unavailable").hidden = supported;
  $("input-unavailable").textContent = supported
    ? ""
    : `No podemos comparar esta presentación. ${unavailableReason(current)} Elegí otro producto o revisá la fuente de la compra.`;
  $("case-detail").textContent = history
    ? `${current.title || "Compra histórica"} · ${current.buyer || "Institución no disponible"} · ${dateText(current.date)}`
    : "";
  $("case-links").textContent = "";
  if (history) {
    addLink(
      $("case-links"),
      current.process_id
        ? `Ver ficha DNCP · ID ${current.process_id}`
        : "Ver ficha DNCP",
      current.portal_url,
    );
    addLink($("case-links"), "Pliego oficial (JSON)", current.tender_url);
  }
  const published = history && validPrice(current.reference);
  $("published-reference").hidden = !published;
  $("use-reference").hidden =
    !published || !Number.isSafeInteger(current.reference) || !supported;
  $("published-reference").textContent = published
    ? `Precio referencial publicado: ${money(current.reference)} por ${current.raw_unit || "presentación"}.`
    : "";
  const example = exampleAmount(current);
  $("example-button").hidden = history || !validPrice(example);
  if (validPrice(example))
    $("example-button").textContent =
      `Probar ejemplo: ${money(example)} por ${current.raw_unit}`;
  $("method-tag").textContent = validPrice(current.estimate)
    ? (current.method || "Referencia").toUpperCase()
    : "SIN MEDIANA";
  $("outcome").hidden = !history;
  $("outcome").open = false;
  $("outcome-content").textContent = "";
  if (history) {
    const outcome = validPrice(current.observed)
      ? `Precio adjudicado: ${money(current.observed)} por ${unit(current)}.`
      : "El precio adjudicado comparable no está disponible.";
    $("outcome-content").append(text("p", outcome));
    const links = text("div", null, "source-links");
    addLink(links, "Registro oficial (JSON)", current.source_url);
    $("outcome-content").append(links);
  }
  renderPeers(current.peers || []);
  renderInitial();
}
function addEarlierCutoffAction(result) {
  if (mode !== "quote") return;
  const earlier = catalogCases()
    .filter(
      (item) =>
        productKey(item) === productKey(current) &&
        presentationKey(item) === presentationKey(current) &&
        item.date < current.date &&
        validPrice(item.estimate),
    )
    .sort((a, b) => b.date.localeCompare(a.date))[0];
  if (!earlier) return;
  const button = text(
    "button",
    `Ver la mediana al ${dateText(earlier.date)}`,
    "example-button",
  );
  button.type = "button";
  button.addEventListener("click", () => {
    const entered = $("quote").value;
    const wasExample = isExample;
    $("cutoff-select").value = earlier.date;
    selectCurrent();
    $("quote").value = entered;
    isExample = wasExample;
    updateInterpretation();
    const parsed = parseMoney(entered);
    if (!parsed.error) renderResult(parsed.value);
    $("result").focus();
  });
  result.append(button);
}
function renderInitial() {
  const result = $("result");
  result.textContent = "";
  if (!validPrice(current.divisor)) {
    result.append(
      text("p", "Comparación no disponible", "result-message"),
      text("p", unavailableReason(current), "result-explanation"),
    );
  } else if (!validPrice(current.estimate)) {
    result.append(
      text(
        "p",
        "Todavía no hay una mediana para esta presentación",
        "result-message",
      ),
      text("p", unavailableReason(current), "result-explanation"),
    );
    addEarlierCutoffAction(result);
  } else {
    result.append(
      text(
        "p",
        "Ingresá una oferta para compararla con los precios anteriores.",
        "result-explanation",
      ),
    );
  }
}
function renderPeers(peers) {
  const list = $("peers");
  list.textContent = "";
  const count = current.peer_count;
  $("peer-count").textContent = Number.isFinite(count)
    ? `Mostrando ${peers.length} de ${count} compras`
    : `${peers.length} ${peers.length === 1 ? "compra" : "compras"}`;
  if (!peers.length) {
    list.append(
      text(
        "p",
        "No hay compras anteriores disponibles para mostrar.",
        "result-explanation",
      ),
    );
    return;
  }
  for (const peer of peers) {
    const row = text("div", null, "peer");
    const content = text("div");
    content.append(text("div", peer.title || "Compra anterior", "peer-title"));
    const quantity = validPrice(peer.quantity)
      ? ` · Cantidad: ${numberFormat.format(peer.quantity)}${peer.raw_unit ? ` ${peer.raw_unit}` : ""}`
      : "";
    content.append(
      text(
        "p",
        `${peer.buyer || "Institución no disponible"} · ${dateText(peer.date)}${quantity}`,
      ),
    );
    const links = text("div", null, "source-links");
    addLink(
      links,
      peer.process_id
        ? `Ver ficha DNCP · ID ${peer.process_id}`
        : "Ver ficha DNCP",
      peer.portal_url,
    );
    addLink(
      links,
      peer.process_id
        ? `Registro oficial (JSON) · ID ${peer.process_id}`
        : "Registro oficial (JSON)",
      peer.url,
    );
    addLink(links, "Pliego de la presentación (JSON)", peer.presentation_url);
    content.append(links);
    const price = text("div", money(peer.price), "peer-price");
    price.append(text("small", `por ${unit(current)}`));
    row.append(content, price);
    list.append(row);
  }
}
function renderResult(offer) {
  const result = $("result");
  result.textContent = "";
  const normalized = offer / current.divisor;
  result.append(
    text(
      "div",
      isExample ? "EJEMPLO · TU OFERTA" : "TU OFERTA",
      "result-kicker",
    ),
  );
  const value = text("div", money(normalized), "result-value");
  value.append(text("small", ` por ${unit(current)}`));
  result.append(value);
  result.append(
    text(
      "p",
      `Ingresaste ${money(offer)} por ${current.raw_unit || "presentación"}.`,
      "result-explanation",
    ),
  );
  if (!validPrice(current.estimate)) {
    result.append(
      text("p", "Sin mediana comparable", "result-message"),
      text("p", unavailableReason(current), "result-explanation"),
    );
    addEarlierCutoffAction(result);
    return;
  }
  const delta = normalized - current.estimate;
  const relative = Math.abs(delta / current.estimate);
  const historicalMedian = /^mediana/i.test(current.method || "");
  const referenceName = historicalMedian ? "mediana" : "referencia";
  if (Math.abs(delta) < 0.000001) {
    result.append(text("p", `Igual a la ${referenceName}.`, "result-message"));
  } else {
    const direction = delta > 0 ? "más" : "menos";
    result.append(
      text(
        "p",
        `${money(Math.abs(delta))} ${direction} por ${unit(current)} que la ${referenceName} (${percentFormat.format(relative)}). En tu ${current.raw_unit || "presentación"}, la diferencia equivale a ${money(Math.abs(delta) * current.divisor)}.`,
        "result-message",
      ),
    );
  }
  result.append(
    text(
      "p",
      `${historicalMedian ? "Mediana" : current.method || "Referencia"}: ${money(current.estimate)} por ${unit(current)}${current.divisor !== 1 ? ` · ${money(current.estimate * current.divisor)} por ${current.raw_unit || "presentación"}` : ""}.`,
      "result-explanation",
    ),
  );
  if (
    validPrice(current.low) &&
    validPrice(current.high) &&
    current.high >= current.low
  ) {
    const rangeName = historicalMedian
      ? "rango histórico"
      : "rango de referencia";
    const reading =
      normalized < current.low
        ? `Por debajo del ${rangeName}`
        : normalized > current.high
          ? `Por encima del ${rangeName}`
          : `Dentro del ${rangeName}`;
    result.append(
      text(
        "p",
        `${reading}: ${money(current.low)} a ${money(current.high)} por ${unit(current)}${current.divisor !== 1 ? ` · ${money(current.low * current.divisor)} a ${money(current.high * current.divisor)} por ${current.raw_unit || "presentación"}` : ""}.`,
        "result-explanation",
      ),
    );
    const max = Math.max(current.high, current.estimate, normalized) * 1.1;
    const track = text("div", null, "range-track");
    track.setAttribute("aria-hidden", "true");
    const band = text("span", null, "range-band");
    band.style.left = `${(current.low / max) * 100}%`;
    band.style.width = `${((current.high - current.low) / max) * 100}%`;
    const median = text("span", null, "range-marker median");
    median.style.left = `${(current.estimate / max) * 100}%`;
    const marker = text("span", null, "range-marker");
    marker.style.left = `${(normalized / max) * 100}%`;
    track.append(band, median, marker);
    const labels = text("div", null, "range-labels");
    labels.append(
      text("span", `Naranja: ${referenceName}`),
      text("span", "Verde: tu oferta"),
    );
    result.append(track, labels);
  }
  const count =
    Number.isFinite(current.peer_count) &&
    Number.isFinite(current.peer_buyer_count)
      ? `${current.peer_count} compras de ${current.peer_buyer_count} instituciones`
      : "Compras públicas comparables";
  result.append(
    text(
      "p",
      `${count} en los 365 días anteriores al ${dateText(current.date)}.`,
      "result-explanation",
    ),
  );
}
function renderMetrics(metrics) {
  if (!metrics) {
    $("metrics-summary").textContent =
      "No hay resultados de evaluación disponibles.";
    return;
  }
  $("metrics-summary").textContent =
    Number.isFinite(metrics.served) && Number.isFinite(metrics.total)
      ? `En una prueba histórica de ${metrics.total} líneas de convocatoria, ${metrics.served} contaban con evidencia suficiente para calcular una mediana automática. Las referencias disponibles muestran precios de adjudicaciones anteriores.`
      : "Las referencias disponibles muestran precios de adjudicaciones anteriores.";
  $("metrics-detail").textContent = metrics.detail || "";
  $("experiment-detail").textContent = metrics.experiment || "";
  const tbody = $("metrics-windows");
  tbody.textContent = "";
  for (const item of metrics.windows || []) {
    const row = document.createElement("tr");
    const values = [
      item.label || "—",
      Number.isFinite(item.eligible)
        ? `${item.trailing_served} / ${item.eligible}`
        : "—",
      Number.isFinite(item.n) ? String(item.n) : "—",
      Number.isFinite(item.model_error)
        ? numberFormat.format(item.model_error)
        : "—",
      Number.isFinite(item.baseline_error)
        ? numberFormat.format(item.baseline_error)
        : "—",
      Number.isFinite(item.gain) ? percentFormat.format(item.gain) : "—",
    ];
    for (const value of values) row.append(text("td", value));
    tbody.append(row);
  }
}
function setMode(next) {
  mode = next;
  $("quote-mode").setAttribute("aria-pressed", String(mode === "quote"));
  $("history-mode").setAttribute("aria-pressed", String(mode === "history"));
  $("catalog-fields").hidden = mode !== "quote";
  $("history-fields").hidden = mode !== "history";
  selectCurrent();
}
$("product-select").addEventListener("change", () => updatePresentations());
$("presentation-select").addEventListener("change", () => updateCutoffs());
$("cutoff-select").addEventListener("change", selectCurrent);
$("case-select").addEventListener("change", selectCurrent);
$("quote-mode").addEventListener("click", () => setMode("quote"));
$("history-mode").addEventListener("click", () => setMode("history"));
$("quote").addEventListener("input", () => {
  isExample = false;
  clearError();
  updateInterpretation();
  renderInitial();
});
$("use-reference").addEventListener("click", () => {
  $("quote").value = moneyFormat.format(current.reference);
  isExample = false;
  clearError();
  updateInterpretation();
  renderResult(current.reference);
  $("result").focus();
});
$("example-button").addEventListener("click", () => {
  $("quote").value = moneyFormat.format(exampleAmount(current));
  isExample = true;
  clearError();
  updateInterpretation();
  renderResult(exampleAmount(current));
  $("result").focus();
});
$("quote-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const parsed = parseMoney($("quote").value);
  if (parsed.error) {
    $("quote-error").textContent = parsed.error;
    $("quote").setAttribute("aria-invalid", "true");
    $("quote").setAttribute("aria-describedby", "quote-hint quote-error");
    $("quote").focus();
    return;
  }
  clearError();
  updateInterpretation();
  renderResult(parsed.value);
  $("result").focus();
});
async function loadReport() {
  const embedded = $("report-data");
  if (embedded) return JSON.parse(embedded.textContent);
  const response = await fetch("data.json");
  if (!response.ok) throw new Error("Data unavailable");
  return response.json();
}
loadReport()
  .then((loaded) => {
    if (!Array.isArray(loaded.cases) || !loaded.cases.length)
      throw new Error("No cases");
    data = loaded;
    $("as-of").textContent = loaded.as_of
      ? `Muestra hasta ${dateText(loaded.as_of)}`
      : "Datos históricos";
    const catalog = catalogCases();
    if (catalog.length) {
      addOptions(
        $("product-select"),
        uniqueOptions(
          catalog,
          productKey,
          (item) => item.product_label || item.family,
        ),
        catalog.some((item) => item.product_id === "papel")
          ? "papel"
          : productKey(catalog[0]),
      );
    }
    const history = loaded.cases.filter((item) => item.kind !== "catalog");
    addOptions(
      $("case-select"),
      history.map((item) => [
        String(item.id),
        `${item.family} · ${item.title || item.id} · ${dateText(item.date)}`,
      ]),
    );
    $("history-mode").hidden = !history.length;
    renderMetrics(loaded.metrics);
    $("quote-mode").hidden = !catalog.length;
    if (catalog.length) {
      updatePresentations(
        catalog.some((item) => item.presentation_id === "papel-caja")
          ? "papel-caja"
          : undefined,
      );
    } else {
      setMode("history");
    }
    $("workbench").hidden = false;
  })
  .catch(() => {
    $("as-of").textContent = "Datos no disponibles";
    $("load-error").hidden = false;
    $("metrics-summary").textContent =
      "No se pudieron cargar los resultados de evaluación.";
  });
