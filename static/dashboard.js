"use strict";

const get = (selector) => document.querySelector(selector);
const filters = get("#filters");
const detail = get("#detail");
const initial = new URLSearchParams(location.search);
const timestamp = (value) => value ? new Date(value).toISOString().slice(0, 19).replace("T", " ") : "—";
const rate = (value) => value === null ? "—" : new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1}).format(value);
const minutes = (value) => value === null ? "—" : new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(value);
const friendly = (value) => value.toLowerCase().replaceAll("_", " ");
let shipments = [];

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "Request failed.");
  return value;
}

function action(text, callback) {
  const button = node("button", text, "row-link");
  button.type = "button";
  button.addEventListener("click", callback);
  return button;
}

function cells(values) {
  const row = node("tr");
  for (const value of values) {
    const cell = node("td");
    cell.append(value instanceof Node ? value : String(value));
    row.append(cell);
  }
  return row;
}

function emptyRow(message, columns) {
  const row = cells([message]);
  row.firstChild.colSpan = columns;
  return row;
}

function options(select, entries, label, initialLabel) {
  const chosen = select.value;
  select.replaceChildren(new Option(initialLabel, ""), ...entries.map((entry) => new Option(label(entry), entry.code)));
  if (entries.some((entry) => entry.code === chosen)) select.value = chosen;
}

function renderGroups(target, rows, names) {
  target.replaceChildren(...rows.map((row) => {
    const group = node("div", undefined, "group");
    const top = node("div");
    top.append(node("strong", names.get(row.code)), node("span", rate(row.onTimeRate)));
    group.append(top);
    if (row.onTimeRate !== null) {
      const bar = node("progress");
      bar.max = 1;
      bar.value = row.onTimeRate;
      bar.setAttribute("aria-label", `On-time rate for ${names.get(row.code)}`);
      group.append(bar);
    }
    group.append(node("small", `${row.onTimeDeliveries}/${row.eligibleDeliveries} eligible on time · ${row.openOverdue} open overdue · ${row.shipments} total`));
    return group;
  }));
  if (!rows.length) target.append(node("p", "No shipments in this report.", "empty"));
}

function renderShipments() {
  const query = get("#search").value.trim().toLowerCase();
  const rows = shipments.filter((row) => row.tracking_id.toLowerCase().includes(query));
  get("#shipments").replaceChildren(...(rows.length ? rows.map((row) => cells([
    action(row.tracking_id, () => showShipment(row.tracking_id)),
    row.route_code, friendly(row.state), timestamp(row.committed_at), timestamp(row.delivered_at),
    node("span", friendly(row.status), `status ${row.status}`),
    minutes(row.lateMinutes), minutes(row.transitMinutes)
  ])) : [emptyRow("No shipments match the current filters.", 8)]));
}

async function dashboard() {
  const query = new URLSearchParams({asOf: new Date(`${filters.elements.asOf.value}Z`).toISOString()});
  for (const key of ["route", "carrier"]) {
    const value = filters.elements[key].value || initial.get(key);
    if (value) query.set(key, value);
  }
  const data = await api(`/api/dashboard?${query}`);
  const routeName = (route) => `${route.origin} → ${route.destination}`;
  options(filters.elements.route, data.routes, routeName, "All routes");
  options(filters.elements.carrier, data.carriers, (row) => row.name, "All carriers");
  filters.elements.route.value = query.get("route") || "";
  filters.elements.carrier.value = query.get("carrier") || "";
  initial.delete("route");
  initial.delete("carrier");
  history.replaceState(null, "", `?${query}${location.hash}`);
  const totals = data.totals;
  const cards = [
    ["On-time delivery", rate(totals.onTimeRate), `${totals.onTimeDeliveries} of ${totals.eligibleDeliveries} eligible deliveries`],
    ["Open overdue", totals.openOverdue, `${totals.undelivered} undelivered in total`],
    ["Late deliveries", totals.lateDeliveries, `${totals.shipments} shipments in scope`],
    ["Missing commitment", totals.missingCommitment, `${totals.missingTransitInterval} deliveries without a transit interval`]
  ];
  get("#metrics").replaceChildren(...cards.map(([label, value, description]) => {
    const card = node("article", undefined, "metric");
    card.append(node("h2", label), node("b", value), node("p", description));
    return card;
  }));
  const freshness = get("#freshness");
  freshness.className = "freshness";
  freshness.textContent = `Snapshot ${timestamp(data.asOf)} UTC · Latest import ${data.lastIngestedAt ? timestamp(data.lastIngestedAt) + " UTC" : "pending"}`;
  renderGroups(get("#routes"), data.groups.route_code, new Map(data.routes.map((row) => [row.code, routeName(row)])));
  renderGroups(get("#carriers"), data.groups.carrier_code, new Map(data.carriers.map((row) => [row.code, row.name])));
  const days = [...data.groups.booking_day].reverse();
  renderGroups(get("#days"), days, new Map(days.map((row) => [row.code, row.code])));
  shipments = data.shipments;
  renderShipments();
}

async function showDetail(title, path, renderer) {
  get("#detail-title").textContent = title;
  const content = get("#detail-content");
  content.replaceChildren(node("p", "Loading…"));
  if (!detail.open) detail.showModal();
  try {
    const result = await api(path);
    if (detail.open && get("#detail-title").textContent === title) content.replaceChildren(...renderer(result));
  } catch (error) {
    if (detail.open && get("#detail-title").textContent === title) content.replaceChildren(node("p", error.message, "error"));
  }
}

function showShipment(id) {
  showDetail(`Shipment ${id}`, `/api/shipments/${encodeURIComponent(id)}`, ({shipment, events}) => {
    const overview = node("p", `${shipment.route_code} · ${shipment.carrier_code} · Booked ${timestamp(shipment.booked_at)} UTC`);
    const cutoff = Date.parse(`${filters.elements.asOf.value}Z`);
    const list = node("ol", undefined, "events");
    for (const event of events) {
      const entry = node("li");
      entry.append(node("strong", `${friendly(event.milestone)} · ${event.location}`),
        node("small", `${timestamp(event.occurred_at)} UTC · ${event.source}/${event.event_id}${Date.parse(event.occurred_at) > cutoff ? " · after report cutoff" : ""}`),
        action(`Batch #${event.batch_id}`, () => showBatch(event.batch_id)));
      list.append(entry);
    }
    return [overview, events.length ? list : node("p", "No tracking events have been received.", "empty")];
  });
}

function showBatch(id) {
  showDetail(`Import batch #${id}`, `/api/batches/${id}`, (batch) => {
    const scroll = node("div", undefined, "scroll");
    const table = node("table");
    const header = node("thead");
    const headings = node("tr");
    for (const title of ["Row", "Disposition", "Issue", "Source payload"]) headings.append(node("th", title));
    header.append(headings);
    const body = node("tbody");
    for (const row of batch.rows) {
      body.append(cells([row.row_number, row.disposition, row.issue || "—",
        node("code", JSON.stringify(row.payload), "payload")]));
    }
    table.append(header, body);
    scroll.append(table);
    return [node("p", `SHA-256 ${batch.digest}`, "digest"), scroll];
  });
}

async function batches() {
  const values = await api("/api/batches");
  get("#batches").replaceChildren(...(values.length ? values.map((row) => cells([
    action(`#${row.batchId}`, () => showBatch(row.batchId)),
    timestamp(row.received_at), row.accepted, row.duplicate, row.quarantined
  ])) : [emptyRow("No import batches yet.", 5)]));
}

function showError(element, error) {
  element.classList.add("error");
  element.textContent = error.message;
}

filters.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = filters.querySelector("button");
  button.disabled = true;
  try { await dashboard(); } catch (error) { showError(get("#freshness"), error); }
  finally { button.disabled = false; }
});
get("#search").addEventListener("input", renderShipments);
get("#upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  const status = get("#import-status");
  const file = get("#file").files[0];
  button.disabled = true;
  try {
    if (!file || file.size > 2 * 1024 * 1024) throw new Error("Choose a JSON file up to 2 MiB.");
    const result = await api("/api/batches", {method: "POST", headers: {"Content-Type": "application/json"}, body: file});
    status.classList.remove("error");
    status.textContent = `Batch #${result.batchId}${result.replay ? " already imported" : " imported"} · ${result.accepted} accepted · ${result.duplicate} duplicate · ${result.quarantined} quarantined`;
    await batches();
    await dashboard();
  } catch (error) { showError(status, error); }
  finally { button.disabled = false; }
});

const initialDate = new Date(initial.get("asOf") || Date.now());
filters.elements.asOf.value = (Number.isNaN(initialDate.getTime()) ? new Date() : initialDate).toISOString().slice(0, 19);
dashboard().catch((error) => showError(get("#freshness"), error));
batches().catch((error) => showError(get("#import-status"), error));
