"use strict";

const $ = (id) => document.getElementById(id);
const moneyFormat = new Intl.NumberFormat("es-PY", {
  maximumFractionDigits: 2,
});
const numberFormat = new Intl.NumberFormat("es-PY", {
  maximumFractionDigits: 3,
});
const percentFormat = new Intl.NumberFormat("es-PY", {
  style: "percent",
  maximumFractionDigits: 1,
});
const money = (value) =>
  Number.isFinite(value) ? `₲ ${moneyFormat.format(value)}` : "No disponible";
const validPrice = (value) => Number.isFinite(value) && value > 0;
const unit = (item) => item.unit || "unidad normalizada";
const dateText = (value) => {
  if (!value) return "Fecha no disponible";
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${match[3]}/${match[2]}/${match[1]}` : String(value);
};
const text = (tag, content, className) => {
  const node = document.createElement(tag);
  if (content !== null && content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
};
const safeLink = (node, url) => {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:")
      throw new Error("Invalid URL");
    node.href = parsed.href;
    node.hidden = false;
  } catch {
    node.removeAttribute("href");
    node.hidden = true;
  }
};
let data;
let current;

function resetResult() {
  $("result").replaceChildren();
  const empty = text("div", null, "empty-state");
  const icon = text("div", null, "empty-icon");
  icon.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i++) icon.append(text("span"));
  icon.append(text("i"));
  empty.append(
    icon,
    text(
      "p",
      "Ingresá una oferta para llevarla a la misma unidad que los antecedentes y compararla.",
    ),
  );
  $("result").append(empty);
}

function selectCase() {
  current = data.cases.find(
    (item) => String(item.id) === $("case-select").value,
  );
  if (!current) return;
  $("case-title").textContent = current.title || "Caso sin título";
  $("case-buyer").textContent = current.kind === "catalog" ? "Consulta de precios publicados" : (current.buyer || "Comprador no disponible");
  $("case-date").textContent = dateText(current.date);
  safeLink($("case-link"), current.tender_url);
  $("method-tag").textContent = current.method || "SIN REFERENCIA";
  $("quote-hint").textContent =
    `Monto en guaraníes por ${current.raw_unit || "presentación original"}.`;
  const divisor = current.divisor;
  $("unit-note").textContent = validPrice(divisor)
    ? `Se divide por ${numberFormat.format(divisor)} para expresar la oferta por ${unit(current)}.`
    : `No hay una conversión disponible para expresar esta presentación por ${unit(current)}.`;
  $("published-reference").textContent = validPrice(current.reference)
    ? `Precio referencial publicado: ${money(current.reference)} por ${current.raw_unit || "presentación original"}. Se cargó como ejemplo; podés reemplazarlo.`
    : "Precio referencial publicado no disponible. Ingresá una oferta para compararla.";
  $("quote").value = validPrice(current.reference)
    ? String(current.reference)
    : "";
  $("quote").removeAttribute("aria-invalid");
  $("quote-error").textContent = "";
  $("outcome-content").replaceChildren();
  const outcome = text("p");
  if (validPrice(current.observed)) {
    outcome.append(
      "Precio adjudicado: ",
      text("strong", `${money(current.observed)} por ${unit(current)}`),
      ".",
    );
  } else
    outcome.textContent =
      "El precio adjudicado normalizado no está disponible para este caso.";
  $("outcome-content").append(outcome);
  if (current.source_url) {
    const link = text("a", "Consultar la adjudicación en la DNCP ↗");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    safeLink(link, current.source_url);
    $("outcome-content").append(link);
  }
  const outcomePanel = document.querySelector(".outcome");
  outcomePanel.open = false;
  outcomePanel.hidden = current.kind === "catalog";
  if (current.kind === "catalog") {
    $("published-reference").textContent = "Ingresá el precio de tu proveedor para esta presentación.";
  }
  renderPeers(current.peers || []);
  if (validPrice(current.reference)) renderResult(current.reference);
  else if (!validPrice(current.divisor)) {
    $("result").replaceChildren();
    const summary = text("div", null, "result-summary");
    summary.append(
      text("div", "COMPARACIÓN NO DISPONIBLE", "result-kicker"),
      text("p", "No se puede normalizar una oferta.", "result-message"),
      text(
        "p",
        current.reason ||
          "Falta la cantidad de unidades base en la presentación original. Revisá la fuente antes de comparar.",
        "result-explanation",
      ),
    );
    $("result").append(summary);
  } else if (validPrice(current.estimate)) {
    const summary = text("div", null, "result-summary");
    summary.append(
      text("div", "MEDIANA DE PRECIOS ANTERIORES", "result-kicker"),
      text("div", money(current.estimate), "result-value"),
      text("p", `Por ${unit(current)} al ${dateText(current.date)}.`, "result-message"),
      text("p", current.reason, "result-explanation"),
    );
    $("result").replaceChildren(summary);
  } else resetResult();
}

function renderPeers(peers) {
  const list = $("peers");
  list.replaceChildren();
  $("peer-count").textContent =
    `${peers.length} ${peers.length === 1 ? "ANTECEDENTE" : "ANTECEDENTES"}`;
  if (!peers.length) {
    list.append(
      text(
        "p",
        "No hay antecedentes disponibles para mostrar en este caso.",
        "no-peers",
      ),
    );
    return;
  }
  peers.forEach((peer, index) => {
    const row = text("div", null, "peer");
    const content = text("div");
    const link = text("a", `${peer.title || "Adjudicación anterior"} ↗`);
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    safeLink(link, peer.url);
    if (link.hidden)
      content.append(text("strong", peer.title || "Adjudicación anterior"));
    else content.append(link);
    content.append(
      text(
        "p",
        `${peer.buyer || "Comprador no disponible"} · ${dateText(peer.date)}`,
      ),
    );
    const price = text("div", money(peer.price), "peer-price");
    price.append(text("small", `por ${unit(current)}`));
    row.append(
      text("span", String(index + 1).padStart(2, "0"), "peer-number"),
      content,
      price,
    );
    list.append(row);
  });
}

function renderResult(offer) {
  const result = $("result");
  result.replaceChildren();
  const summary = text("div", null, "result-summary");
  if (!validPrice(current.divisor)) {
    summary.append(
      text("div", "COMPARACIÓN NO DISPONIBLE", "result-kicker"),
      text("p", "No se puede normalizar esta oferta.", "result-message"),
      text(
        "p",
        current.reason ||
          "Falta la cantidad de unidades base en la presentación original. Revisá la fuente antes de comparar.",
        "result-explanation",
      ),
    );
    result.append(summary);
    return;
  }
  const normalized = offer / current.divisor;
  const value = text("div", money(normalized), "result-value");
  value.append(text("small", ` / ${unit(current)}`));
  summary.append(text("div", "OFERTA NORMALIZADA", "result-kicker"), value);
  const low = current.low,
    high = current.high,
    estimate = current.estimate;
  const hasRange = validPrice(low) && validPrice(high) && high >= low;
  if (hasRange) {
    const reading =
      normalized < low
        ? "Por debajo del rango histórico"
        : normalized > high
          ? "Por encima del rango histórico"
          : "Dentro del rango histórico";
    summary.append(text("p", reading, "result-message"));
    summary.append(
      text(
        "p",
        `Rango de referencia: ${money(low)} a ${money(high)} por ${unit(current)}.`,
        "result-explanation",
      ),
    );
    const max = Math.max(high, normalized) * 1.1;
    const track = text("div", null, "range-track");
    track.setAttribute("aria-hidden", "true");
    const band = text("span", null, "range-band");
    band.style.left = `${(low / max) * 100}%`;
    band.style.width = `${((high - low) / max) * 100}%`;
    const marker = text("span", null, "range-marker");
    marker.style.left = `${(normalized / max) * 100}%`;
    track.append(band, marker);
    const labels = text("div", null, "range-labels");
    labels.append(
      text("span", `Rango: ${money(low)} – ${money(high)}`),
      text("span", "│ Tu oferta"),
    );
    summary.append(track, labels);
  } else if (validPrice(estimate)) {
    const diff = normalized / estimate - 1;
    const reading =
      Math.abs(diff) < 0.0001
        ? "Igual a la referencia"
        : `${percentFormat.format(Math.abs(diff))} ${diff > 0 ? "por encima" : "por debajo"} de la referencia`;
    summary.append(
      text("p", reading, "result-message"),
      text(
        "p",
        "La comparación usa la referencia puntual disponible.",
        "result-explanation",
      ),
    );
  } else {
    summary.append(
      text("p", "Sin referencia comparable", "result-message"),
      text(
        "p",
        current.reason ||
          "No hay evidencia suficiente para calcular una referencia para este caso.",
        "result-explanation",
      ),
    );
  }
  if (validPrice(estimate)) {
    const ref = text("div", null, "reference-line");
    ref.append(
      text("span", current.method || "Referencia puntual"),
      text("strong", `${money(estimate)} / ${unit(current)}`),
    );
    summary.append(ref);
  }
  if (current.reason && (hasRange || validPrice(estimate)))
    summary.append(text("p", current.reason, "result-explanation"));
  result.append(summary);
}

function renderMetrics(metrics) {
  if (!metrics) {
    $("metrics-detail").textContent =
      "No hay resultados de evaluación disponibles.";
    return;
  }
  $("metrics-detail").textContent =
    metrics.detail || "Resultados de evaluación histórica disponibles.";
  $("experiment-detail").textContent = metrics.experiment || "";
  const status = text("div", null, "quality-status");
  status.textContent = [
    metrics.status,
    Number.isFinite(metrics.served) && Number.isFinite(metrics.total)
      ? `${metrics.served} de ${metrics.total} casos con referencia`
      : null,
  ]
    .filter(Boolean)
    .join(" · ");
  $("metrics-status").replaceChildren(status);
  const tbody = $("metrics-windows");
  tbody.replaceChildren();
  const windows = Array.isArray(metrics.windows) ? metrics.windows : [];
  if (!windows.length) {
    const row = document.createElement("tr");
    const cell = text("td", "Sin resultados por ventana disponibles.");
    cell.colSpan = 6;
    row.append(cell);
    tbody.append(row);
  }
  windows.forEach((window) => {
    const row = document.createElement("tr");
    const values = [
      window.label || "—",
      Number.isFinite(window.eligible) ? `${window.trailing_served} / ${window.eligible}` : "—",
      Number.isFinite(window.n) ? String(window.n) : "—",
      Number.isFinite(window.model_error)
        ? numberFormat.format(window.model_error)
        : "—",
      Number.isFinite(window.baseline_error)
        ? numberFormat.format(window.baseline_error)
        : "—",
      Number.isFinite(window.gain) ? percentFormat.format(window.gain) : "—",
    ];
    values.forEach((value) => row.append(text("td", value)));
    tbody.append(row);
  });
}

$("quote-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const value = $("quote").valueAsNumber;
  if (!validPrice(value)) {
    $("quote-error").textContent = "Ingresá un monto mayor que cero.";
    $("quote").setAttribute("aria-invalid", "true");
    $("quote").focus();
    return;
  }
  $("quote-error").textContent = "";
  $("quote").removeAttribute("aria-invalid");
  renderResult(value);
});
$("quote").addEventListener("input", () => {
  $("quote-error").textContent = "";
  $("quote").removeAttribute("aria-invalid");
});
$("case-select").addEventListener("change", selectCase);

async function loadReport() {
  const embedded = document.getElementById("report-data");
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
      ? `DATOS AL ${dateText(loaded.as_of)}`
      : "DATOS HISTÓRICOS";
    const groups = [
      ["Cotizar un producto", loaded.cases.filter((item) => item.kind === "catalog")],
      ["Reproducir una compra histórica", loaded.cases.filter((item) => item.kind !== "catalog")],
    ];
    for (const [label, cases] of groups) {
      if (!cases.length) continue;
      const group = document.createElement("optgroup");
      group.label = label;
      for (const item of cases) {
        const option = text("option", `${item.family} · ${item.title || item.id} · ${dateText(item.date)}`);
        option.value = String(item.id);
        group.append(option);
      }
      $("case-select").append(group);
    }
    renderMetrics(loaded.metrics);
    selectCase();
    $("workbench").hidden = false;
  })
  .catch(() => {
    $("as-of").textContent = "DATOS NO DISPONIBLES";
    $("load-error").hidden = false;
    $("metrics-detail").textContent =
      "No se pudieron cargar los resultados de evaluación.";
  });
