"use strict";

const viewNames = ["shelter", "food", "transport", "medical", "budget", "shifts"];
const byId = (id) => document.getElementById(id);
const title = (key) => key.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
const money = (amount) => "Rs " + new Intl.NumberFormat("en-PK").format(amount);
const formatted = (value) => typeof value === "string" ? value : JSON.stringify(value, null, 2);
const plan = { areas: {}, trace: [], rejections: [], blockers: [] };

function element(tag, text, cssClass) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cssClass) node.className = cssClass;
  return node;
}

function details(label, data) {
  const section = element("details");
  section.append(element("summary", label), element("pre", formatted(data)));
  return section;
}

function metric(area, data) {
  const values = data.allocations ?? {};
  switch (area) {
    case "shelter": return Object.keys(values.camps ?? {}).length + " camps";
    case "food": return (values.required_kg ?? "—") + " kg required";
    case "transport": return (values.trips?.length ?? 0) + " planned trips";
    case "medical": return (values.medicine_packs ?? "—") + " medicine packs";
    case "budget": return data.cost === undefined ? "—" : money(data.cost) + " planned";
    case "shifts": return (values.shifts?.length ?? 0) + " shift assignments";
  }
}

function render() {
  byId("plan-status").textContent = plan.timestamp
    ? "Updated " + new Date(plan.timestamp).toLocaleString()
    : (Object.keys(plan.areas).length ? "Plan loaded." : "Waiting for a plan.");
  const expanded = new Set([...document.querySelectorAll("details[open]")].map((node) => node.dataset.key));
  const retain = (node, key) => {
    node.dataset.key = key;
    node.open = expanded.has(key);
    return node;
  };
  byId("areas").replaceChildren(...viewNames.map((area) => {
    const card = element("article", undefined, "panel");
    card.id = area;
    card.append(element("h2", title(area)));
    const data = plan.areas[area];
    if (!data) {
      card.append(element("p", "Awaiting data", "muted"));
      return card;
    }
    card.append(element("p", metric(area, data), "metric"));
    for (const [name, values] of Object.entries(data.allocations ?? {})) {
      const source = data.provenance?.[name];
      const detail = details(title(name), values);
      if (source?.length) {
        detail.append(element("p", "Source messages " + source.map((id) => "#" + id).join(", "), "muted"));
      }
      card.append(retain(detail, area + "." + name));
    }
    for (const [key, label] of [["shortfalls", "Shortfalls"], ["assumptions", "Assumptions"]]) {
      if (data[key]?.length) card.append(retain(details(label, data[key].join("\n")), area + "." + key));
    }
    return card;
  }));

  const trace = Array.isArray(plan.trace) ? plan.trace : (plan.trace.calls ?? []);
  const reported = trace.filter((call) => Number.isFinite(call.tokens_total));
  const total = reported.reduce((sum, call) => sum + call.tokens_total, 0);
  byId("token-summary").textContent = trace.length
    ? total.toLocaleString() + " reported total tokens across " + trace.length + (trace.length === 1 ? " call" : " calls") +
      (reported.length < trace.length ? " · usage unavailable for " + (trace.length - reported.length) : "")
    : "No model calls recorded.";
  const entries = trace.map((call, index) => retain(details(
    "#" + (call.seq ?? index + 1) + " · " + (call.model ?? "Model") + " · " + (call.area ?? "reading") +
      " · " + (call.tokens_total ?? "not reported") + " tokens",
    call
  ), "call." + (call.seq ?? index + 1)));
  byId("trace-list").replaceChildren(...entries);
  const flags = [["Rejection", plan.rejections], ["Stale", plan.stale], ["Blocker", plan.blockers]]
    .flatMap(([label, list]) => (list ?? []).map((entry, index) => retain(details(
      label + (entry.msg_id ? " #" + entry.msg_id : "") + (entry.reason ? " · " + entry.reason : ""),
      entry
    ), label + "." + index)));
  byId("decision-list").replaceChildren(...(flags.length ? flags : [element("p", "No flagged messages.", "muted")]));
}

function receive(data) {
  const latest = data.plan ?? data;
  if (latest.areas && !Array.isArray(latest.areas)) {
    Object.assign(plan, latest);
  } else if (data.area && data.partial_result) {
    plan.areas[data.area] = data.partial_result;
  } else if (data.call) {
    plan.trace = [...(Array.isArray(plan.trace) ? plan.trace : []), data.call];
  } else {
    return;
  }
  render();
}

async function request(path, payload) {
  const options = payload && { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload) };
  const response = await fetch(path, options);
  if (!response.ok) throw new Error("Server returned " + response.status + ".");
  return response.json();
}

async function refreshRoles() {
  const data = await request("/roles");
  const entries = Array.isArray(data) ? data : data.roles;
  if (!Array.isArray(entries)) return;
  const role = byId("role");
  const previous = role.value;
  role.replaceChildren(new Option("Detect from message", ""), ...entries.map((entry) =>
    new Option(entry.name ?? entry, entry.id ?? entry.name ?? entry)));
  role.value = [...role.options].some((option) => option.value === previous) ? previous : "";
  byId("role-field").hidden = false;
}

function connect() {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.addEventListener("open", () => {
    byId("connection").textContent = "Live";
    byId("connection").dataset.live = "true";
  });
  socket.addEventListener("message", (event) => {
    try { receive(JSON.parse(event.data)); } catch { /* Ignore an invalid or non-JSON event. */ }
  });
  socket.addEventListener("close", () => {
    byId("connection").textContent = "Reconnecting";
    byId("connection").dataset.live = "false";
    setTimeout(connect, 3500);
  });
}

byId("message-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("message");
  if (!input.value.trim()) return;
  const submit = event.submitter;
  const status = byId("update-status");
  submit.disabled = true;
  status.textContent = "Processing message…";
  try {
    const payload = { message: input.value };
    if (byId("role").value) payload.role = byId("role").value;
    receive(await request("/update", payload));
    input.value = "";
    status.textContent = "Update processed.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

byId("toggle-role").addEventListener("click", (event) => {
  const form = byId("role-form");
  form.hidden = !form.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!form.hidden));
  if (!form.hidden) byId("new-role").focus();
});

byId("role-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("new-role");
  if (!input.value.trim()) return;
  try {
    await request("/roles", {name: input.value.trim()});
    await refreshRoles();
    input.value = "";
    byId("role-status").textContent = "Role saved.";
  } catch (error) {
    byId("role-status").textContent = error.message;
  }
});

function highlight() {
  for (const link of byId("navigation").querySelectorAll("a")) {
    if (link.hash === (location.hash || "#overview")) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
}

window.addEventListener("hashchange", highlight);
highlight();
render();
request("/export?fmt=json").then(receive).catch(() => {});
refreshRoles().catch(() => {});
if (["http:", "https:"].includes(location.protocol)) connect();
