"use strict";

const AREA_NAMES = ["shelter", "food", "transport", "medical", "budget", "shifts"];
const byId = (id) => document.getElementById(id);
const title = (key) => key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const money = (amount) => "Rs " + new Intl.NumberFormat("en-PK").format(amount);
const formatted = (value) => (typeof value === "string" ? value : JSON.stringify(value, null, 2));

const plan = { areas: {}, trace: [], rejections: [], blockers: [] };

// Theme toggle (MTM_groots style)
const themeToggle = byId("theme-toggle");
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
  themeToggle.textContent = theme === "dark" ? "\u2600" : "\u263E";
  themeToggle.setAttribute("aria-label", theme === "dark" ? "Switch to light theme" : "Switch to dark theme");
}
applyTheme(document.documentElement.dataset.theme || "light");
themeToggle.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(next);
  try { localStorage.setItem("relief-theme", next); } catch {}
});

// Tab navigation
const tabs = [...document.querySelectorAll("#navigation [data-tab]")];
const panels = {
  overview: byId("panel-overview"),
  plan: byId("panel-plan"),
  updates: byId("panel-updates"),
  trace: byId("panel-trace"),
  decisions: byId("panel-decisions"),
};

function showTab(name) {
  if (!panels[name]) return;
  for (const tab of tabs) {
    tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
  }
  for (const [key, panel] of Object.entries(panels)) {
    panel.hidden = key !== name;
  }
}

for (const tab of tabs) {
  tab.addEventListener("click", () => showTab(tab.dataset.tab));
}
for (const btn of document.querySelectorAll("[data-jump]")) {
  btn.addEventListener("click", () => showTab(btn.dataset.jump));
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function attachTilt(card) {
  card.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || event.target.closest(".card") !== card) return;
    const bounds = card.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width - 0.5;
    const y = (event.clientY - bounds.top) / bounds.height - 0.5;
    card.style.setProperty("--tile-x", -y * 4 + "deg");
    card.style.setProperty("--tile-y", x * 4 + "deg");
  });
  card.addEventListener("pointerleave", () => {
    card.style.removeProperty("--tile-x");
    card.style.removeProperty("--tile-y");
  });
  return card;
}

function details(label, data) {
  const section = el("details");
  section.append(el("summary", "", label), el("pre", "", formatted(data)));
  return section;
}

function areaMetric(area, data) {
  const alloc = data.allocations ?? {};
  switch (area) {
    case "shelter":
      return Object.keys(alloc.camps ?? {}).length + " camps · " + (alloc.bedding_kits ?? 0) + " kits";
    case "food":
      return (alloc.required_kg ?? "—") + " kg · " + money(data.cost ?? 0);
    case "transport":
      return (alloc.trips?.length ?? 0) + " trips · " + money(data.cost ?? 0);
    case "medical":
      return (alloc.medicine_packs ?? "—") + " packs · " + money(data.cost ?? 0);
    case "budget":
      return money(data.cost ?? 0) + " total spend";
    case "shifts":
      return (alloc.shifts?.length ?? 0) + " shift slots";
    default:
      return "—";
  }
}

function renderOverview() {
  const shelter = plan.areas.shelter?.allocations ?? {};
  const food = plan.areas.food?.allocations ?? {};
  const budget = plan.areas.budget;
  const trace = Array.isArray(plan.trace) ? plan.trace : [];
  const totalTokens = trace
    .filter((c) => Number.isFinite(c.tokens_total))
    .reduce((sum, c) => sum + c.tokens_total, 0);

  const totalFamilies = Object.values(shelter.camps ?? {}).reduce((s, c) => s + (c.families ?? 0), 0);
  const totalPeople = Object.values(shelter.camps ?? {}).reduce((s, c) => s + (c.people ?? 0), 0);

  byId("kpi-families").textContent = totalFamilies ? `${totalFamilies} (${totalPeople} ppl)` : "—";
  byId("kpi-ration").textContent = food.required_kg ? `${food.required_kg} kg` : "—";
  byId("kpi-cost").textContent = budget ? money(budget.cost ?? 0) : "—";
  byId("kpi-calls").textContent = String(trace.length);
  byId("kpi-tokens").textContent = totalTokens.toLocaleString();

  const areaCount = Object.keys(plan.areas).length;
  byId("brief-summary").textContent = areaCount
    ? `Active 5-day plan covers ${areaCount}/6 areas with ${totalFamilies} families allocated and ${plan.rejections.length} rejected message(s).`
    : "Load a message pack via CLI or submit a live update to inspect the 5-day allocation.";

  const rejCount = (plan.rejections ?? []).length;
  const blkCount = (plan.blockers ?? []).length;
  const okCount = Math.max(areaCount, 1);
  const totalHealth = okCount + rejCount + blkCount;

  const strip = byId("health-strip").children;
  strip[0].style.width = ((okCount / totalHealth) * 100) + "%";
  strip[1].style.width = ((rejCount / totalHealth) * 100) + "%";
  strip[2].style.width = ((blkCount / totalHealth) * 100) + "%";

  byId("health-copy").textContent = areaCount
    ? `${areaCount} areas valid · ${rejCount} rejected · ${blkCount} blocker(s).`
    : "No run loaded yet.";

  byId("health-pills").replaceChildren(
    el("span", "pill accepted", `${areaCount} Areas Valid`),
    el("span", rejCount ? "pill rejected" : "pill", `${rejCount} Rejected`),
    el("span", blkCount ? "pill unresolved" : "pill", `${blkCount} Blockers`),
  );
}

function render() {
  byId("plan-status").textContent = plan.timestamp
    ? "Updated " + new Date(plan.timestamp).toLocaleString()
    : Object.keys(plan.areas).length
      ? "Plan loaded."
      : "Waiting for a plan.";

  renderOverview();

  const expanded = new Set([...document.querySelectorAll("details[open]")].map((n) => n.dataset.key));
  const retain = (node, key) => {
    node.dataset.key = key;
    node.open = expanded.has(key);
    return node;
  };

  byId("areas").replaceChildren(
    ...AREA_NAMES.map((area) => {
      const card = attachTilt(el("article", "card" + (area === "budget" ? " budget-panel" : "")));
      card.id = area;
      const head = el("div", "row");
      head.style.justifyContent = "space-between";
      head.append(el("h2", "", title(area)));
      const data = plan.areas[area];
      head.append(el("span", data ? "pill accepted" : "pill", data ? "VALID" : "PENDING"));
      card.append(head);

      if (!data) {
        card.append(el("p", "muted", "Awaiting data from CLI or live update."));
        return card;
      }

      const summary = el("dl");
      summary.append(
        el("dt", "", "Summary"),
        el("dd", "", areaMetric(area, data)),
        el("dt", "", "Area Cost"),
        el("dd", "", money(data.cost ?? 0)),
      );
      card.append(summary);

      for (const [name, values] of Object.entries(data.allocations ?? {})) {
        const source = data.provenance?.[name];
        const detail = details(title(name), values);
        if (source?.length) {
          detail.append(el("p", "muted", "Source messages: " + source.map((id) => "#" + id).join(", ")));
        }
        card.append(retain(detail, area + "." + name));
      }

      for (const [key, label] of [["shortfalls", "Shortfalls"], ["assumptions", "Assumptions"]]) {
        if (data[key]?.length) {
          card.append(retain(details(label, data[key].join("\n")), area + "." + key));
        }
      }
      return card;
    }),
  );

  const trace = Array.isArray(plan.trace) ? plan.trace : [];
  const reported = trace.filter((call) => Number.isFinite(call.tokens_total));
  const total = reported.reduce((sum, call) => sum + call.tokens_total, 0);
  byId("token-summary").textContent = trace.length
    ? `${total.toLocaleString()} reported tokens across ${trace.length} call(s)`
    : "No model calls recorded.";

  byId("trace-list").replaceChildren(
    ...(trace.length
      ? trace.map((call, idx) => {
          const card = attachTilt(el("article", "card"));
          const header = el("div", "row");
          header.style.justifyContent = "space-between";
          header.append(
            el("strong", "", `#${call.seq ?? idx + 1} · ${call.model ?? "Model"}`),
            el("span", "pill", `${call.area ?? "reading"} · ${call.tokens_total ?? "not reported"} tok`),
          );
          card.append(
            header,
            retain(details("Input / Output", call), "call." + (call.seq ?? idx + 1)),
          );
          return card;
        })
      : [el("p", "muted", "No model calls recorded yet.")]),
  );

  const flags = [
    ["Rejected", "rejected", plan.rejections],
    ["Stale", "unresolved", plan.stale],
    ["Blocker", "unresolved", plan.blockers],
  ].flatMap(([label, badgeClass, list]) =>
    (list ?? []).map((entry, idx) => {
      const card = attachTilt(el("article", "card"));
      const header = el("div", "row");
      header.append(
        el("span", "pill " + badgeClass, label.toUpperCase()),
        el("strong", "", entry.msg_id ? `Message #${entry.msg_id}` : label),
      );
      card.append(header);
      if (entry.reason || entry.description) {
        card.append(el("p", "muted", entry.reason ?? entry.description));
      }
      card.append(retain(details("Details", entry), `${label}.${idx}`));
      return card;
    }),
  );
  byId("decision-list").replaceChildren(...(flags.length ? flags : [el("p", "muted", "No flagged messages.")]));
}

function receive(data) {
  const latest = data.plan ?? data;
  if (latest.areas && !Array.isArray(latest.areas)) {
    Object.assign(plan, latest);
  } else if (data.area && data.partial_result) {
    plan.areas[data.area] = data.partial_result;
  } else {
    return;
  }
  render();
}

async function request(path, payload) {
  const options = payload
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }
    : undefined;
  const response = await fetch(path, options);
  if (!response.ok) {
    const err = await response.json().catch(() => ({}));
    throw new Error(err.detail || "Server returned " + response.status + ".");
  }
  return response.json();
}

async function refreshRoles() {
  const data = await request("/roles");
  const entries = Array.isArray(data) ? data : data.roles;
  if (!Array.isArray(entries)) return;

  const select = byId("role");
  const previous = select.value;
  select.replaceChildren(
    new Option("Detect from message", ""),
    ...entries.map((entry) => {
      const name = entry.name ?? entry;
      const areas = Array.isArray(entry.allowed_areas) ? ` (${entry.allowed_areas.join(", ")})` : "";
      return new Option(name + areas, name);
    }),
  );
  select.value = [...select.options].some((o) => o.value === previous) ? previous : "";

  byId("role-list").replaceChildren(
    ...entries.map((entry) =>
      el("span", entry.is_custom ? "pill accepted" : "pill", entry.name ?? entry),
    ),
  );
}

function connect() {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.addEventListener("open", () => {
    byId("connection").textContent = "Live";
    byId("connection").className = "pill accepted";
  });
  socket.addEventListener("message", (event) => {
    try { receive(JSON.parse(event.data)); } catch {}
  });
  socket.addEventListener("close", () => {
    byId("connection").textContent = "Reconnecting";
    byId("connection").className = "pill unresolved";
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
  status.textContent = "Processing update…";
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
  const name = input.value.trim();
  if (!name) return;
  const checked = [...document.querySelectorAll("#role-areas input:checked")].map((c) => c.value);
  const allowed_areas = checked.length ? checked : ["all"];
  try {
    await request("/roles", { name, allowed_areas });
    await refreshRoles();
    byId("role").value = name;
    input.value = "";
    byId("role-status").textContent = "Role saved and selected.";
  } catch (error) {
    byId("role-status").textContent = error.message;
  }
});

byId("refresh-btn").addEventListener("click", () => {
  request("/export?fmt=json").then(receive).catch(() => {});
  refreshRoles().catch(() => {});
});

render();
request("/export?fmt=json").then(receive).catch(() => {});
refreshRoles().catch(() => {});
if (["http:", "https:"].includes(location.protocol)) connect();
