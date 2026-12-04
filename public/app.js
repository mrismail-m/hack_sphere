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

function makeTable(headers, rows) {
  const wrap = el("div", "table-scroll");
  const table = el("table", "data-table");
  const thead = el("thead");
  const trHead = el("tr");
  for (const h of headers) trHead.append(el("th", "", h));
  thead.append(trHead);
  const tbody = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    for (const cell of row) {
      const td = el("td");
      if (cell instanceof Node) td.append(cell);
      else td.textContent = String(cell ?? "—");
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  return wrap;
}

function progressBar(used, total) {
  const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0;
  const track = el("div", "bar-track");
  const fill = el("div", "bar-fill");
  fill.style.width = pct + "%";
  track.append(fill);
  return track;
}

function renderAreaVisual(area, data) {
  const alloc = data.allocations ?? {};
  const frag = document.createDocumentFragment();

  if (area === "shelter" && alloc.camps) {
    const rows = Object.entries(alloc.camps).map(([name, c]) => {
      const capCell = el("div");
      capCell.append(el("span", "", `${c.people ?? 0} / ${c.capacity ?? 0}`), progressBar(c.people ?? 0, c.capacity ?? 0));
      const accessPill = el("span", c.vehicle_accessible ? "pill accepted" : "pill unresolved", c.vehicle_accessible ? "Road Open" : "Pickup Only");
      return [name, c.families ?? 0, capCell, `${c.women_and_children ?? 0} (70%)`, accessPill];
    });
    frag.append(makeTable(["Camp", "Families", "Occupancy", "Women & Children", "Access"], rows));
    return frag;
  }

  if (area === "food" && Array.isArray(alloc.days)) {
    const rows = alloc.days.map((d) => [
      d.day,
      `${d.funded_kg ?? 0} / ${d.required_kg ?? 0} kg`,
      money(d.rate ?? 0),
      money(d.cost ?? 0),
      money(d.released ?? 0),
    ]);
    frag.append(makeTable(["Day", "Ration (Funded/Req)", "Rate/kg", "Day Cost", "Pool Released"], rows));
    return frag;
  }

  if (area === "transport" && Array.isArray(alloc.trips)) {
    const rows = alloc.trips.map((t) => [
      t.camp,
      t.vehicle,
      el("span", t.kind === "cold_chain" ? "pill accepted" : "pill", t.kind === "cold_chain" ? "Cold Chain" : "Food"),
      t.load_kg != null ? `${t.load_kg} / ${t.capacity_kg} kg` : `Max ${t.capacity_kg} kg`,
      money(t.cost ?? 0),
    ]);
    frag.append(makeTable(["Camp", "Vehicle", "Cargo", "Load / Cap", "Cost"], rows));
    return frag;
  }

  if (area === "medical") {
    if (alloc.referrals && Object.keys(alloc.referrals).length) {
      const refText = Object.entries(alloc.referrals)
        .map(([from, to]) => `${from} → ${to.join(", ")}`)
        .join(" | ");
      const note = el("p", "muted", "Cold-chain referral: " + refText);
      note.style.marginTop = "10px";
      frag.append(note);
    }
    if (Array.isArray(alloc.doctor_rota)) {
      const rows = alloc.doctor_rota.map((r) => [
        r.day,
        r.camp,
        `${String(Math.floor(r.start)).padStart(2, "0")}:00 – ${String(Math.floor(r.end)).padStart(2, "0")}:00`,
      ]);
      frag.append(makeTable(["Day", "Camp", "Doctor Window"], rows));
    }
    return frag;
  }

  if (area === "budget" && alloc.pools) {
    const grid = el("div", "pool-grid");
    for (const [poolName, p] of Object.entries(alloc.pools)) {
      const box = el("div", "pool-card");
      box.append(
        el("strong", "", title(poolName)),
        el("p", "muted", `${money(p.spent ?? 0)} spent of ${money(p.released ?? 0)} released`),
        progressBar(p.spent ?? 0, p.released ?? p.committed ?? 1),
        el("p", "muted", `Balance: ${money(p.balance ?? 0)}`),
      );
      grid.append(box);
    }
    frag.append(grid);
    return frag;
  }

  if (area === "shifts" && Array.isArray(alloc.shifts)) {
    const rows = alloc.shifts.slice(0, 12).map((s) => [
      s.day,
      s.camp,
      `${String(Math.floor(s.start)).padStart(2, "0")}:00–${String(Math.floor(s.end)).padStart(2, "0")}:00`,
      `${(s.volunteers ?? []).length} / ${s.required ?? 4}`,
    ]);
    frag.append(makeTable(["Day", "Camp", "Shift", "Volunteers"], rows));
    if (alloc.shifts.length > 12) {
      frag.append(el("p", "muted", `Showing first 12 of ${alloc.shifts.length} shifts.`));
    }
    return frag;
  }

  return frag;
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
      card.append(summary, renderAreaVisual(area, data));

      const provenanceIds = [...new Set(Object.values(data.provenance ?? {}).flat())].sort((a, b) => a - b);
      if (provenanceIds.length) {
        const prov = el("p", "muted", "Source messages: " + provenanceIds.map((id) => "#" + id).join(", "));
        prov.style.marginTop = "10px";
        card.append(prov);
      }

      for (const [key, label] of [["shortfalls", "Shortfalls"], ["assumptions", "Assumptions"]]) {
        if (data[key]?.length) {
          card.append(retain(details(label, data[key].join("\n")), area + "." + key));
        }
      }
      card.append(retain(details("Raw JSON", data.allocations ?? {}), area + ".raw"));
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

let toastTimer = null;
function notify(message, kind = "accepted") {
  const toast = byId("toast");
  if (!toast) return;
  toast.textContent = message;
  toast.className = "toast " + kind;
  toast.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 7000);
}

function startElapsedTimer(targetEl, prefix) {
  const started = performance.now();
  const renderTick = () => {
    const secs = ((performance.now() - started) / 1000).toFixed(1);
    targetEl.textContent = `${prefix} ${secs}s`;
  };
  renderTick();
  const id = setInterval(renderTick, 100);
  return () => {
    clearInterval(id);
    return ((performance.now() - started) / 1000).toFixed(1);
  };
}

byId("message-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("message");
  if (!input.value.trim()) return;
  const submit = event.submitter;
  const status = byId("update-status");
  submit.disabled = true;

  const prevAreas = JSON.parse(JSON.stringify(plan.areas ?? {}));
  const prevRejLen = (plan.rejections ?? []).length;
  const stopTimer = startElapsedTimer(status, "Processing update…");

  try {
    const payload = { message: input.value };
    if (byId("role").value) payload.role = byId("role").value;
    const res = await request("/update", payload);
    const elapsed = stopTimer();
    receive(res);
    input.value = "";

    const newRejLen = (plan.rejections ?? []).length;
    if (newRejLen > prevRejLen) {
      const latestRej = plan.rejections[newRejLen - 1];
      status.textContent = `Rejected in ${elapsed}s.`;
      showTab("decisions");
      byId("decision-list")?.scrollIntoView({ behavior: "smooth", block: "start" });
      notify(`Update rejected (${elapsed}s): ${latestRej.reason ?? latestRej.rule}`, "rejected");
      return;
    }

    const changed = AREA_NAMES.filter(
      (a) => JSON.stringify(prevAreas[a]) !== JSON.stringify(plan.areas?.[a]),
    );
    status.textContent = `Updated in ${elapsed}s.`;
    showTab("plan");
    if (changed.length) {
      const targetCard = byId(changed[0]);
      if (targetCard) {
        targetCard.scrollIntoView({ behavior: "smooth", block: "center" });
        targetCard.classList.add("updated-flash");
        setTimeout(() => targetCard.classList.remove("updated-flash"), 3500);
      }
      notify(`Updated ${changed.map(title).join(", ")} in ${elapsed}s.`, "accepted");
    } else {
      notify(`Update processed in ${elapsed}s (no area figures changed).`, "accepted");
    }
  } catch (error) {
    const elapsed = stopTimer();
    status.textContent = `${error.message} (${elapsed}s)`;
    notify(error.message, "rejected");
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
  try {
    await request("/roles", { name, allowed_areas: ["all"] });
    await refreshRoles();
    byId("role").value = name;
    input.value = "";
    byId("role-status").textContent = "Role saved and selected.";
  } catch (error) {
    byId("role-status").textContent = error.message;
  }
});

byId("pack-upload").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  const label = byId("upload-label");
  const status = byId("plan-status");
  label.textContent = "Running pack…";
  const stopTimer = startElapsedTimer(status, `Processing ${file.name}…`);
  try {
    const pack_text = await file.text();
    receive(await request("/run", { pack_text, filename: file.name }));
    const elapsed = stopTimer();
    showTab("plan");
    notify(`Loaded ${file.name} in ${elapsed}s.`, "accepted");
  } catch (error) {
    const elapsed = stopTimer();
    status.textContent = `${error.message} (${elapsed}s)`;
    notify(error.message, "rejected");
  } finally {
    label.textContent = "Upload .txt Pack";
    event.target.value = "";
  }
});

render();
request("/export?fmt=json").then(receive).catch(() => {});
refreshRoles().catch(() => {});
if (["http:", "https:"].includes(location.protocol)) connect();
