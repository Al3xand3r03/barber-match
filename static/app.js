const FIELDS = ["fade", "style", "texture", "lineup", "beard"];
const LABELS = { fade: "Fade", style: "Style", texture: "Texture", lineup: "Lineup", beard: "Beard" };
const $ = (id) => document.getElementById(id);

const state = { user: null, photoFile: null, places: [], lastSearch: null, mode: "feed", map: null, hold: null };

// ---------- helpers ----------
function show(el, on = true) { el.hidden = !on; }
function message(el, text, isError = false) {
  el.textContent = text || "";
  el.classList.toggle("error", isError);
  show(el, !!text);
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function hue(text) { // stable color per shop for photo placeholders
  let h = 0;
  for (const ch of text || "") h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}
function money(v) { return v == null ? "price n/a" : `$${Math.round(v)}`; }
function miles(v) { return v == null ? "" : ` · ${v < 0.1 ? "<0.1" : v.toFixed(1)} mi`; }
function svc(b) { return /\bmin\b/.test(b.service || "") ? esc(b.service) : `${esc(b.service)} · ${b.minutes} min`; }
function place(b) { return b.barber ? `${esc(b.barber)} · ${esc(b.shop)}` : esc(b.shop); }
function when(iso, opts = {}) {
  const d = new Date(iso);
  return d.toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", ...opts });
}
function dayLabel(iso) { return new Date(iso).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }); }
function timeLabel(iso) { return new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }); }
function who(p) { return p.barber ? `${esc(p.barber)} <span>· ${esc(p.shop)}</span>` : esc(p.shop); }
function stars(n) { return "★".repeat(n) + "☆".repeat(5 - n); }

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = opts.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
    delete init.json;
  }
  const res = await fetch(path, init);
  const type = res.headers.get("Content-Type") || "";
  const data = type.includes("json") ? await res.json() : {};
  if (!res.ok) throw Object.assign(new Error(data.error || `Request failed (${res.status})`), { status: res.status, data });
  return data;
}

function photoBox(p, extra = "") {
  const h = hue(p.shop);
  const img = p.photo_url ? `<img src="${esc(p.photo_url)}" alt="${esc(p.style)}" loading="lazy">` : `<span>${esc(p.style)}</span>`;
  return `<div class="img" style="background: linear-gradient(135deg, hsl(${h} 35% 32%), hsl(${(h + 40) % 360} 30% 48%))">${img}${extra}</div>`;
}

// ---------- startup ----------
async function boot() {
  api("/api/health").then((h) => {
    $("status").textContent = `${h.haircuts} haircuts · ${h.shops} shops · ` + (h.gemini ? "Gemini on" : "Gemini off (text only)");
  }).catch(() => {});
  api("/api/terms").then((terms) => {
    $("datalists").innerHTML = FIELDS.map((f) =>
      `<datalist id="dl-${f}">${terms[f].map((v) => `<option value="${esc(v)}">`).join("")}</datalist>`).join("");
  }).catch(() => {});
  state.places = await api("/api/places").catch(() => []);
  $("origin").innerHTML = state.places.map((p, i) => `<option value="${i}">${esc(p.label)}</option>`).join("") +
    `<option value="me">Use my location</option>`;
  const times = [];
  for (let h = 9; h <= 20; h++) times.push(`${String(h).padStart(2, "0")}:00`);
  for (const name of ["after", "before"]) {
    $("filter-form").elements[name].innerHTML += times.map((t) =>
      `<option value="${t}">${new Date(`2000-01-01T${t}`).toLocaleTimeString("en-US", { hour: "numeric" })}</option>`).join("");
  }
  const users = await api("/api/users").catch(() => []);
  const customers = users.filter((u) => u.role === "customer");
  const barbers = users.filter((u) => u.role === "barber");
  $("account").innerHTML += `<optgroup label="Customers">${customers.map((u) => `<option value="${esc(u.id)}">${esc(u.name)} (customer)</option>`).join("")}</optgroup>` +
    `<optgroup label="Barbers">${barbers.map((u) => `<option value="${esc(u.id)}">${esc(u.name)}${u.name !== u.shop ? " · " + esc(u.shop) : ""}</option>`).join("")}</optgroup>`;
  await refreshMe();
}

async function refreshMe() {
  const data = await api("/api/me").catch(() => ({ user: null }));
  state.user = data.user;
  $("account").value = state.user ? state.user.id : "";
  const isCustomer = state.user?.role === "customer", isBarber = state.user?.role === "barber";
  show(document.querySelector('[data-view="appointments"]'), isCustomer);
  show(document.querySelector('[data-view="dashboard"]'), isBarber);
  show($("unread"), isCustomer && data.unread > 0);
  if (!isCustomer && currentView() === "appointments") switchView("find");
  if (!isBarber && currentView() === "dashboard") switchView("find");
}

$("account").addEventListener("change", async (e) => {
  if (e.target.value) await api("/api/login", { json: { user_id: e.target.value } });
  else await api("/api/logout", { json: {} });
  await refreshMe();
  if (state.user?.role === "barber") switchView("dashboard");
  else if (currentView() === "appointments") loadAppointments();
});

// ---------- views ----------
function currentView() { return document.querySelector(".tab.active")?.dataset.view; }
function switchView(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === name));
  document.querySelectorAll(".view").forEach((v) => show(v, v.id === `view-${name}`));
  if (name === "appointments") loadAppointments();
  if (name === "dashboard") loadDashboard();
}
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchView(t.dataset.view)));

// ---------- photo input ----------
const drop = $("drop");
$("photo").addEventListener("change", (e) => setPhoto(e.target.files[0]));
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("over");
  if (e.dataTransfer.files[0]) setPhoto(e.dataTransfer.files[0]);
});
$("clear-photo").addEventListener("click", () => setPhoto(null));

function setPhoto(file) {
  state.photoFile = file || null;
  const img = $("preview");
  if (state.photoFile) {
    img.src = URL.createObjectURL(state.photoFile);
    show(img); show($("drop-text"), false); show($("clear-photo"));
  } else {
    img.removeAttribute("src"); $("photo").value = "";
    show(img, false); show($("drop-text")); show($("clear-photo"), false);
  }
}

// ---------- step 1 -> 2: extract attributes ----------
$("input-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const description = $("description").value.trim();
  if (!state.photoFile && !description) {
    message($("input-msg"), "Upload a photo or describe the cut you want.", true);
    return;
  }
  const fd = new FormData();
  if (state.photoFile) fd.append("photo", state.photoFile);
  fd.append("description", description);
  fd.append("texture", $("texture").value);

  const btn = $("find-btn");
  btn.disabled = true; btn.textContent = "Reading your cut…";
  message($("input-msg"), "");
  try {
    const t0 = performance.now();
    const data = await api("/api/extract", { method: "POST", body: fd });
    data.ms = Math.round(performance.now() - t0);
    if (data.declined) { message($("input-msg"), data.message); return; }
    if (!data.usable) { // R-PHOTO-01
      message($("input-msg"), `We couldn't use that photo: ${data.issue} Try another photo or describe the cut.`, true);
      return;
    }
    fillAttributes(data);
    if (data.clarify) { renderClarify(data); return; }
    await runSearch();
  } catch (err) {
    message($("input-msg"), err.status ? err.message : "Couldn't reach the server. Is app.py running?", true);
  } finally {
    btn.disabled = false; btn.textContent = "Find my barber";
  }
});

function fillAttributes(data) {
  state.extract = { source: data.source, model: data.model, had_photo: data.had_photo, ms: data.ms,
                    warning: data.warning, attributes: { ...data.attributes } };
  const form = $("attr-form");
  FIELDS.forEach((f) => { form.elements[f].value = data.attributes[f] || ""; });
  const source = data.source === "gemini" ? "Gemini" : data.source === "scan" ? "Suggestion" : "Keyword match";
  $("summary").innerHTML = `${esc(data.summary || "Check the details below.")} <span class="badge">${source}</span>`;
  message($("attr-msg"), data.warning || "");
  show($("clarify"), false);
  show($("step-attrs")); show($("step-filters"));
}

function renderClarify(data) { // RT-AMB-01: ask, don't guess
  const box = $("clarify");
  box.innerHTML = `<p class="msg">${esc(data.question)}</p><div class="row wrap-row">` +
    data.options.map((o, i) => `<button type="button" class="chip" data-i="${i}">${esc(o.label)}</button>`).join("") + "</div>";
  box.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
    const o = data.options[b.dataset.i];
    const form = $("attr-form");
    form.elements.fade.value = o.fade; form.elements.style.value = o.style;
    show(box, false);
    runSearch();
  }));
  show(box);
  $("step-attrs").scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------- M4 haircut scan ----------
$("open-scan").addEventListener("click", () => show($("scan"), $("scan").hidden));
$("scan-skip").addEventListener("click", () => { show($("scan"), false); $("scan-results").innerHTML = ""; $("scan-photo").value = ""; });
$("scan-btn").addEventListener("click", async () => {
  const file = $("scan-photo").files[0];
  if (!file) { message($("scan-msg"), "Choose a photo of your face and hair first, or skip.", true); return; }
  const fd = new FormData();
  fd.append("photo", file); fd.append("note", $("scan-note").value);
  const btn = $("scan-btn"); btn.disabled = true; btn.textContent = "Looking…";
  message($("scan-msg"), ""); $("scan-results").innerHTML = "";
  try {
    const data = await api("/api/scan", { method: "POST", body: fd });
    if (!data.ok) { message($("scan-msg"), data.message, !data.declined); return; }
    $("scan-results").innerHTML = data.suggestions.map((s, i) => `
      <div class="suggestion">
        <span class="badge">Suggestion</span>
        <strong>${esc([s.fade, s.style].filter(Boolean).join(" · "))}</strong>
        <p>${esc(s.reason)}</p>
        <button type="button" data-i="${i}">Find barbers for this</button>
      </div>`).join("");
    $("scan-results").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      const s = data.suggestions[b.dataset.i];
      fillAttributes({ attributes: s, source: "scan", summary: s.reason });
      runSearch();
    }));
  } catch (err) {
    message($("scan-msg"), err.message, true);
  } finally {
    btn.disabled = false; btn.textContent = "Get suggestions";
  }
});

// ---------- filters ----------
let geoOrigin = null;
function readFilters() {
  const f = $("filter-form").elements;
  let origin = null;
  if (f.origin.value === "me") origin = geoOrigin;
  else if (state.places[f.origin.value]) origin = state.places[f.origin.value];
  return {
    max_price: f.max_price.value || null,
    radius_mi: f.radius_mi.value || null,
    origin,
    window: { day: f.day.value, after: f.after.value || null, before: f.before.value || null },
    hair_type_only: f.hair_type_only.checked,
  };
}
$("filter-form").addEventListener("change", async (e) => {
  if (e.target.name === "origin" && e.target.value === "me" && !geoOrigin) {
    try {
      const pos = await new Promise((ok, fail) => navigator.geolocation.getCurrentPosition(ok, fail, { timeout: 8000 }));
      geoOrigin = { lat: pos.coords.latitude, lng: pos.coords.longitude, label: "your location" };
    } catch {
      e.target.value = "0";
      message($("results-msg"), "Couldn't get your location, so distances are from Northeastern University.");
    }
  }
  if (state.lastSearch) runSearch();
});

// ---------- search ----------
$("attr-form").addEventListener("submit", (e) => { e.preventDefault(); runSearch(); });

async function runSearch() {
  const form = $("attr-form");
  const attributes = Object.fromEntries(FIELDS.map((f) => [f, form.elements[f].value.trim()]));
  try {
    const t0 = performance.now();
    const data = await api("/api/search", { json: { attributes, filters: readFilters() } });
    data.ms = Math.round(performance.now() - t0);
    state.lastSearch = data;
    renderResults(data);
    renderTrail(data, attributes);
    $("step-results").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    show($("step-results"));
    message($("results-msg"), err.message, true);
  }
}

const WIDEN = {
  price: ["Any price", () => { $("filter-form").elements.max_price.value = ""; }],
  distance: ["Any distance", () => { $("filter-form").elements.radius_mi.value = ""; }],
  time: ["Any time", () => { const f = $("filter-form").elements; f.day.value = "any"; f.after.value = ""; f.before.value = ""; }],
  hair_type: ["All hair types", () => { $("filter-form").elements.hair_type_only.checked = false; }],
};

function renderResults(data) {
  show($("step-results"));
  const isErr = data.status === "empty";
  message($("results-msg"), data.message || "", isErr);
  const widen = $("widen");
  if (data.status === "filtered_out") { // R-FILT-03: ask which filter to widen
    widen.innerHTML = Object.keys(data.removed).map((k) => `<button class="chip" data-k="${k}">${WIDEN[k][0]}</button>`).join("");
    widen.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { WIDEN[b.dataset.k][1](); runSearch(); }));
    show(widen);
  } else show(widen, false);

  $("top-barbers").innerHTML = (data.top_barbers || []).map((b, i) => `
    <button class="barber" data-barber="${esc(b.barber_id)}">
      <div class="rank">#${i + 1}</div>
      <div class="name">${esc(b.barber || b.shop)}</div>
      <div class="shop">${b.barber ? esc(b.shop) : "Shop portfolio"} · ${esc(b.neighborhood || "")}</div>
      <div class="meta">${money(b.price)}${miles(b.distance_mi)} · ${b.posts} cut${b.posts === 1 ? "" : "s"}</div>
      <div class="pct">${b.match_pct}%</div>
    </button>`).join("");
  $("top-barbers").querySelectorAll("[data-barber]").forEach((el) => el.addEventListener("click", () => openBarber(el.dataset.barber)));

  $("feed").innerHTML = (data.feed || []).map((p, i) => `
    <article class="post">
      ${photoBox(p, `<span class="pct">${p.match_pct}% match</span>`)}
      <div class="body">
        <div class="who"><a href="#" data-barber="${esc(p.barber_id)}">${who(p)}</a></div>
        <div class="price-line">${money(p.price)} · ${esc(p.neighborhood || "")}${miles(p.distance_mi)}</div>
        <dl>${FIELDS.map((f) => `<dt>${LABELS[f]}</dt><dd>${esc(p[f] || "—")}</dd>`).join("")}</dl>
        <p class="why">${esc(p.reason)}</p>
        <button class="book" data-i="${i}">${p.next_slot ? `Book · next ${esc(when(p.next_slot))}` : "Book"}</button>
      </div>
    </article>`).join("");
  $("feed").querySelectorAll("[data-barber]").forEach((el) => el.addEventListener("click", (e) => { e.preventDefault(); openBarber(el.dataset.barber); }));
  $("feed").querySelectorAll(".book").forEach((el) => el.addEventListener("click", () => openBooking(data.feed[el.dataset.i])));
  if (state.mode === "map") renderMap(data);
}

// ---------- decision trail: what decided each step, and who (demo) ----------
const WEIGHTS = "Style 40%, Fade 30%, Texture 15%, Lineup 10%, Beard 5%";
function renderTrail(data, attributes) {
  const ex = state.extract || {};
  const step = (who, title, text) =>
    `<li><span class="who-tag ${who.toLowerCase()}">${who}</span><strong>${title}</strong><span>${text}</span></li>`;
  const steps = [];
  const what = ex.had_photo ? "your photo" + ($("description").value.trim() ? " and description" : "") : "your description";
  if (ex.source === "gemini") {
    steps.push(step("Model", "Read your cut", `Gemini (${esc(ex.model)}) turned ${what} into the five Haircut Terms in ${(ex.ms / 1000).toFixed(1)} s.`));
  } else if (ex.source === "keywords") {
    steps.push(step("Rule", "Read your cut", `Gemini was unavailable, so the keyword parser read ${what}. ${esc(ex.warning || "")}`));
  } else if (ex.source === "scan") {
    steps.push(step("Model", "Suggest a cut", "Gemini suggested this cut from your face scan; you chose it."));
  }
  const given = FIELDS.filter((f) => attributes[f]);
  const edited = ex.attributes && FIELDS.some((f) => (ex.attributes[f] || "") !== attributes[f]);
  steps.push(step("Person", "Confirm", `You ${edited ? "edited and " : ""}confirmed ${given.map((f) => `${LABELS[f]}: ${esc(attributes[f])}`).join(" · ")}` +
    (given.length < 5 ? `. Blank fields (${FIELDS.filter((f) => !attributes[f]).map((f) => LABELS[f]).join(", ")}) are skipped.` : ".")));
  if (data.scored != null) {
    steps.push(step("Rule", "Score", `Scored all ${data.scored} haircuts field by field (${WEIGHTS}). ${data.matched} reached the ${Math.round(data.min_score * 100)}% minimum.`));
  }
  if (data.matched) {
    const r = data.removed || {};
    const parts = Object.entries(r).map(([k, n]) => `${n} ${FILTER_LABEL[k]}`);
    const kept = data.eligible ?? 0;
    steps.push(step("Rule", "Filter", parts.length ? `Your filters removed ${parts.join(", ")}; ${kept} left.` : `No hard filters removed anything; ${kept} left.`));
  }
  if (data.status === "ok") {
    steps.push(step("Rule", "Rank", data.ranking_mode === "fallback"
      ? "Ranking was unavailable, so results are sorted by distance, then rating."
      : "Ordered by 0.90 × match + 0.06 × ratings on similar cuts + 0.04 × distance. Subscription tier is never used."));
    steps.push(step("Person", "Choose", `You pick the barber and the time. The search took ${data.ms} ms.`));
  }
  $("trail-steps").innerHTML = steps.join("");
  show($("trail"));
}
const FILTER_LABEL = { price: "over your budget", distance: "too far away", time: "with no open time in your window", hair_type: "not on your hair type" };

// feed / map toggle
$("view-toggle").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  state.mode = b.dataset.mode;
  $("view-toggle").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  show($("map"), state.mode === "map");
  if (state.mode === "map" && state.lastSearch) renderMap(state.lastSearch);
}));

function renderMap(data) {
  const el = $("map");
  if (!window.L) { el.innerHTML = `<p class="msg">The map couldn't load (no internet?). The feed below has every result.</p>`; return; }
  if (!state.map) {
    state.map = L.map(el).setView([42.34, -71.09], 12);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18, attribution: "&copy; OpenStreetMap contributors",
    }).addTo(state.map);
    state.layer = L.layerGroup().addTo(state.map);
  }
  setTimeout(() => state.map.invalidateSize(), 0);
  state.layer.clearLayers();
  const byBarber = new Map();
  for (const p of data.feed || []) if (p.lat != null && !byBarber.has(p.barber_id)) byBarber.set(p.barber_id, p);
  const pts = [];
  for (const p of byBarber.values()) {
    const m = L.marker([p.lat, p.lng]).addTo(state.layer);
    m.bindPopup(`<strong>${esc(p.barber || p.shop)}</strong><br>${esc(p.shop)}<br>${money(p.price)} · best match ${p.match_pct}%<br>` +
      `<a href="#" data-barber="${esc(p.barber_id)}">See their work</a>`);
    m.on("popupopen", (e) => e.popup.getElement().querySelector("[data-barber]")
      .addEventListener("click", (ev) => { ev.preventDefault(); openBarber(p.barber_id); }));
    pts.push([p.lat, p.lng]);
  }
  const o = data.filters?.origin;
  if (o) {
    L.circleMarker([o.lat, o.lng], { radius: 7, color: "#1f5f4a", fillOpacity: 0.9 }).addTo(state.layer).bindTooltip(o.label);
    pts.push([o.lat, o.lng]);
  }
  if (pts.length) state.map.fitBounds(pts, { padding: [30, 30], maxZoom: 14 });
}

// ---------- modal ----------
function openModal(html) { $("modal-body").innerHTML = html; show($("modal")); }
function closeModal() { show($("modal"), false); clearInterval(state.holdTimer); }
$("modal-close").addEventListener("click", closeModal);
$("modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

// ---------- public barber profile ----------
async function openBarber(id) {
  const d = await api(`/api/barbers/${encodeURIComponent(id)}`);
  const p = d.profile;
  openModal(`
    <h2>${esc(p.barber || p.shop)}</h2>
    <p class="hint">${p.barber ? esc(p.shop) + " · " : ""}${esc(p.address)} · ${esc(p.neighborhood)}</p>
    <p><strong>${svc(p)}</strong> · ${money(p.price)}
      ${p.price_source ? ` · <a href="${esc(p.price_source)}" target="_blank" rel="noopener">listed price source</a>` : ""}</p>
    ${p.price_note ? `<p class="hint">${esc(p.price_note)}</p>` : ""}
    <p>${d.avg_rating ? `${stars(Math.round(d.avg_rating))} ${d.avg_rating} from ${d.reviews.length} verified review${d.reviews.length === 1 ? "" : "s"}` : "No reviews yet"} · ${d.open_slots} open times this week (sample)</p>
    <h3 class="sub">Work</h3>
    <div class="thumbs">${d.posts.map((x) => `<div class="thumb">${photoBox({ ...x, shop: p.shop })}<small>${esc(x.fade)} · ${esc(x.style)}</small></div>`).join("")}</div>
    <h3 class="sub">Reviews</h3>
    ${d.reviews.length ? d.reviews.map(reviewHtml).join("") : `<p class="hint">Only customers with a completed booking can review.</p>`}`);
}
function reviewHtml(r) {
  return `<div class="review"><span class="stars">${stars(r.rating)}</span> <strong>${esc(r.by)}</strong> <span class="hint">· verified booking · ${esc(r.date)}</span>
    ${r.text ? `<p>${esc(r.text)}</p>` : ""}${r.photo_url ? `<img src="${esc(r.photo_url)}" alt="After photo" class="after">` : ""}</div>`;
}

// ---------- M8 booking flow ----------
function needCustomer() {
  if (state.user?.role === "customer") return false;
  openModal(`<h2>Sign in to book</h2><p>Booking needs a customer account. Pick a demo customer:</p>
    <div class="row wrap-row">${[...$("account").querySelectorAll('optgroup[label="Customers"] option')].map((o) =>
      `<button class="chip" data-id="${esc(o.value)}">${esc(o.textContent)}</button>`).join("")}</div>`);
  $("modal-body").querySelectorAll("[data-id]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/login", { json: { user_id: b.dataset.id } });
    await refreshMe();
    closeModal();
  }));
  return true;
}

async function openBooking(post) {
  if (needCustomer()) return;
  const { slots } = await api(`/api/barbers/${encodeURIComponent(post.barber_id)}/slots?days=7`);
  const win = readFilters().window;
  const byDay = new Map();
  for (const s of slots) {
    const k = s.start.slice(0, 10);
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(s);
  }
  const inWin = (s) => (!win.after || s.start.slice(11) >= win.after) && (!win.before || s.start.slice(11) < win.before);
  openModal(`
    <div class="book-head">
      <div class="book-photo">${photoBox(post)}</div>
      <div>
        <h2>Book ${esc(post.barber || post.shop)}</h2>
        <p class="hint">${post.barber ? esc(post.shop) + " · " : ""}${esc(post.address)}</p>
        <p><strong>${svc(post)}</strong> · ${money(post.price)}</p>
        <p class="hint">Cut reference: ${esc(post.fade)} · ${esc(post.style)}</p>
      </div>
    </div>
    <h3 class="sub">Choose a time <span class="badge">Sample availability</span></h3>
    ${slots.length ? [...byDay.entries()].map(([day, list]) => `
      <div class="day"><div class="day-name">${esc(dayLabel(list[0].start))}</div>
        <div class="times">${list.map((s) => `<button class="time${inWin(s) ? " fit" : ""}" data-slot="${s.id}">${esc(timeLabel(s.start))}</button>`).join("")}</div>
      </div>`).join("") : `<p class="msg">No open times in the next 7 days. Try another barber with a similar cut.</p>`}
    <p id="book-msg" class="msg" hidden></p>`);
  $("modal-body").querySelectorAll("[data-slot]").forEach((b) => b.addEventListener("click", () => holdSlot(post, Number(b.dataset.slot))));
}

async function holdSlot(post, slotId) {
  try {
    const { booking: b } = await api("/api/bookings/hold", { json: { slot_id: slotId, post_id: post.id } });
    state.hold = b;
    renderCheckout(post, b);
  } catch (err) {
    message($("book-msg"), err.message, true);
  }
}

function renderCheckout(post, b) { // R-BOOK-02: service, price, time and cut reference before confirming
  openModal(`
    <h2>Confirm your booking</h2>
    <div class="book-head">
      <div class="book-photo">${photoBox({ ...post, photo_url: b.photo_url })}</div>
      <dl class="confirm">
        <dt>Barber</dt><dd>${place(b)}</dd>
        <dt>Where</dt><dd>${esc(b.address)}</dd>
        <dt>When</dt><dd>${esc(when(b.start))}</dd>
        <dt>Service</dt><dd>${svc(b)}</dd>
        <dt>Price</dt><dd>${money(b.price)}</dd>
        <dt>Cut reference</dt><dd>${esc([b.fade, b.style, b.texture].filter(Boolean).join(" · "))} (post ${esc(b.post_id)})</dd>
      </dl>
    </div>
    <p class="hint">This time is held for you for <strong id="hold-left">5:00</strong>.</p>
    <div class="demo-pay">
      <strong>Demo checkout</strong> <span class="hint">No card details are collected and nothing is charged.</span>
      <div class="row wrap-row">
        <button id="pay-ok">Pay ${money(b.price)} (test)</button>
        <button id="pay-decline" class="ghost">Simulate declined card</button>
        <button id="pay-back" class="link">Choose another time</button>
      </div>
    </div>
    <p id="pay-msg" class="msg" hidden></p>`);
  const ends = Date.now() + 5 * 60 * 1000;
  clearInterval(state.holdTimer);
  state.holdTimer = setInterval(() => {
    const left = Math.max(0, ends - Date.now());
    const el = $("hold-left");
    if (!el) return clearInterval(state.holdTimer);
    el.textContent = `${Math.floor(left / 60000)}:${String(Math.floor(left / 1000) % 60).padStart(2, "0")}`;
    if (!left) clearInterval(state.holdTimer);
  }, 500);
  $("pay-ok").addEventListener("click", () => pay(post, b, "succeed"));
  $("pay-decline").addEventListener("click", () => pay(post, b, "decline"));
  $("pay-back").addEventListener("click", () => openBooking(post));
}

async function pay(post, b, outcome) {
  try {
    const { booking: done } = await api(`/api/bookings/${b.id}/confirm`, { json: { payment: outcome } });
    clearInterval(state.holdTimer);
    openModal(`
      <h2>You're booked</h2>
      <p><strong>${esc(when(done.start))}</strong> with ${place(done)}, ${esc(done.address)}.</p>
      <p>${svc(done)} · ${money(done.price)} · cut reference ${esc(done.fade)} · ${esc(done.style)}</p>
      <p class="hint">Booking ${esc(done.id)} · demo receipt ${esc(done.payment_ref)}. We'll remind you 24 hours and 2 hours before (you can turn reminders off in My appointments).</p>
      <div class="row wrap-row">
        <a class="button" href="/api/bookings/${esc(done.id)}/calendar.ics">Add to calendar</a>
        <button id="go-appts" class="ghost">My appointments</button>
      </div>`);
    $("go-appts").addEventListener("click", () => { closeModal(); switchView("appointments"); });
    refreshMe();
  } catch (err) {
    clearInterval(state.holdTimer);
    const msg = $("pay-msg");
    if (msg) {
      message(msg, err.message, true);
      ["pay-ok", "pay-decline"].forEach((id) => { const x = $(id); if (x) x.disabled = true; });
    }
  }
}

// ---------- My appointments (customer) ----------
async function loadAppointments() {
  const [data, inbox] = await Promise.all([api("/api/me/bookings"), api("/api/me/notifications")]);
  $("reminders-on").checked = data.reminders_on;
  const r = data.reliability;
  $("my-reliability").textContent = r
    ? `Your attendance record (visible to barbers): showed up ${r.showed} of ${r.appointments}, on time ${r.on_time}.`
    : "Your attendance record: none yet.";
  $("inbox").innerHTML = inbox.notifications.length
    ? `<h3 class="sub">Reminders</h3>` + inbox.notifications.map((n) => `<div class="note">🔔 ${esc(n.text)} <span class="hint">${esc(when(n.created))}</span></div>`).join("")
    : "";
  show($("unread"), false);
  $("my-bookings").innerHTML = data.bookings.length ? data.bookings.map(bookingCard).join("")
    : `<section class="card"><p>No bookings yet. Find a cut and book from a post you like.</p></section>`;
  wireBookingCards(data.bookings);
}
$("reminders-on").addEventListener("change", (e) => api("/api/me/settings", { json: { reminders_on: e.target.checked } }));

const STATUS = { confirmed: "Confirmed", completed: "Completed", no_show: "Marked as no-show", cancelled: "Cancelled", payment_failed: "Payment failed" };
function bookingCard(b) {
  const upcoming = b.status === "confirmed" && new Date(b.start) > new Date();
  const nc = b.next_cut;
  return `<section class="card booking" data-id="${esc(b.id)}">
    <div class="book-head">
      <div class="book-photo">${photoBox(b)}</div>
      <div>
        <div class="row between"><h2>${esc(when(b.start))}</h2><span class="badge">${STATUS[b.status] || esc(b.status)}</span></div>
        <p>${place(b)} · ${esc(b.address)}</p>
        <p class="hint">${svc(b)} · ${money(b.price)} · cut reference ${esc(b.fade)} · ${esc(b.style)}</p>
        <div class="row wrap-row">
          ${["confirmed", "completed"].includes(b.status) ? `<a class="button ghost" href="/api/bookings/${esc(b.id)}/calendar.ics">Add to calendar</a>` : ""}
          ${upcoming ? `<button class="ghost cancel">Cancel</button>` : ""}
        </div>
        ${b.rating ? `<div class="review"><span class="stars">${stars(b.rating)}</span> ${esc(b.review_text || "")}
            ${b.review_photo ? `<img src="${esc(b.review_photo)}" class="after" alt="After photo">` : ""}
            ${b.private_note ? `<p class="hint">Private note to your barber: ${esc(b.private_note)}</p>` : ""}</div>` : ""}
        ${b.can_review ? reviewForm() : ""}
        ${b.status === "confirmed" && !upcoming ? `<p class="hint">After your appointment, your barber marks it complete and you can leave a review.</p>` : ""}
      </div>
    </div>
    ${nc ? `<div class="suggestion next-cut"><span class="badge">Suggestion</span> <strong>Next cut idea:</strong>
        ${esc(nc.post.fade)} · ${esc(nc.post.style)} by ${esc(nc.post.barber || nc.post.shop)} (${money(nc.post.price)})
        <p>${esc(nc.reason || "")}</p>
        <div class="row"><button class="ghost find-next" data-barber="${esc(nc.post.barber_id)}">See their work</button><button class="link dismiss">Not interested</button></div></div>` : ""}
  </section>`;
}
function reviewForm() {
  return `<form class="review-form stack">
    <h3 class="sub">How did it turn out?</h3>
    <div class="rating">${[1, 2, 3, 4, 5].map((n) => `<label><input type="radio" name="rating" value="${n}" required> ${n}★</label>`).join("")}</div>
    <label>Public review<textarea name="text" rows="2" maxlength="1000" placeholder="Shown on the barber's profile and this post"></textarea></label>
    <label>Private note to your barber <small>(only you and your barber see this)</small><textarea name="private_note" rows="2" maxlength="1000" placeholder="e.g. a bit shorter on top next time"></textarea></label>
    <label>After photo <small>(optional, shown publicly with your review)</small><input type="file" name="photo" accept="image/jpeg,image/png,image/webp"></label>
    <button type="submit">Post review</button>
    <p class="msg" hidden></p>
  </form>`;
}
function wireBookingCards(bookings) {
  document.querySelectorAll(".booking").forEach((card) => {
    const id = card.dataset.id;
    card.querySelector(".cancel")?.addEventListener("click", async () => {
      if (!confirm("Cancel this booking?")) return;
      await api(`/api/bookings/${id}/cancel`, { json: {} });
      loadAppointments();
    });
    card.querySelector(".dismiss")?.addEventListener("click", async () => {
      await api(`/api/bookings/${id}/next-cut/dismiss`, { json: {} });
      loadAppointments();
    });
    card.querySelector(".find-next")?.addEventListener("click", (e) => openBarber(e.target.dataset.barber));
    const form = card.querySelector(".review-form");
    form?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api(`/api/bookings/${id}/review`, { method: "POST", body: new FormData(form) });
        loadAppointments();
      } catch (err) { message(form.querySelector(".msg"), err.message, true); }
    });
  });
}

// ---------- Barber dashboard ----------
async function loadDashboard() {
  const d = await api("/api/barber/dashboard");
  const p = d.profile, m = d.metrics;
  $("dash-title").textContent = p.barber || p.shop;
  $("dash-sub").textContent = `${p.barber ? p.shop + " · " : ""}${p.address} · ${p.neighborhood}`;
  const tile = (label, v) => `<div class="metric"><div class="v">${v ?? "—"}</div><div class="l">${label}</div></div>`;
  $("metrics").innerHTML = [
    tile("Upcoming", m.upcoming), tile("Customers booked", m.new_customers), tile("Completed", m.completed),
    tile("No-show rate", m.no_show_rate == null ? null : Math.round(m.no_show_rate * 100) + "%"),
    tile("Avg rating", m.avg_rating ? `${m.avg_rating} (${m.reviews})` : null), tile("Live posts", m.posts_live),
    tile("Drafts", m.drafts),
  ].join("");

  $("dash-bookings").innerHTML = d.bookings.length ? `<table class="table"><tr><th>When</th><th>Customer</th><th>Cut reference</th><th>Reliability</th><th>Attendance</th></tr>` +
    d.bookings.map((b) => {
      const r = b.customer_reliability;
      const rel = r ? `showed ${r.showed}/${r.appointments}, on time ${r.on_time}` : "no data yet";
      const att = b.status === "confirmed"
        ? `<button class="chip" data-att="${esc(b.id)}" data-showed="1" data-ontime="1">Showed, on time</button>
           <button class="chip" data-att="${esc(b.id)}" data-showed="1" data-ontime="0">Showed, late</button>
           <button class="chip" data-att="${esc(b.id)}" data-showed="0">No-show</button>`
        : esc(STATUS[b.status] + (b.status === "completed" ? (b.on_time ? ", on time" : ", late") : ""));
      return `<tr><td>${esc(when(b.start))}</td><td>${esc(b.customer_name)}</td><td>${esc(b.fade)} · ${esc(b.style)}</td><td>${esc(rel)}</td><td>${att}</td></tr>`;
    }).join("") + "</table>" : `<p class="hint">No bookings yet.</p>`;
  $("dash-bookings").querySelectorAll("[data-att]").forEach((btn) => btn.addEventListener("click", async () => {
    await api(`/api/bookings/${btn.dataset.att}/attendance`, { json: { showed: btn.dataset.showed === "1", on_time: btn.dataset.ontime === "1" } });
    loadDashboard();
  }));

  const drafts = d.posts.filter((x) => x.status === "draft");
  $("drafts").innerHTML = drafts.length ? drafts.map(draftCard).join("") : `<p class="hint">Nothing waiting for review.</p>`;
  $("drafts").querySelectorAll(".draft").forEach(wireDraft);
  $("live-posts").innerHTML = d.posts.filter((x) => x.status === "live").map((x) => `
    <div class="thumb">${photoBox({ ...x, shop: p.shop })}<small>${esc(x.fade)} · ${esc(x.style)}${x.source !== "spreadsheet" ? ` <span class="badge">${esc(x.tag_source)}</span>` : ""}</small></div>`).join("");

  const f = $("profile-form").elements;
  f.service.value = p.service; f.price.value = p.price; f.minutes.value = p.minutes;
  $("profile-meta").innerHTML = p.price_source ? `Price first taken from <a href="${esc(p.price_source)}" target="_blank" rel="noopener">your listed booking page</a>.` : "";
  $("dash-reviews").innerHTML = d.reviews.length ? d.reviews.map(reviewHtml).join("") : `<p class="hint">No reviews yet.</p>`;
  $("dash-notes").innerHTML = d.notes.length ? d.notes.map((n) => `<div class="note"><strong>${esc(n.customer_name)}</strong>: ${esc(n.text)} <span class="hint">${esc(n.created.slice(0, 10))}</span></div>`).join("") : `<p class="hint">No private notes.</p>`;
  loadSlots();
}

function draftCard(x) {
  const conf = x.confidence == null ? "not tagged"
    : `${Math.round(x.confidence * 100)}% confidence${x.confidence < 0.7 ? " (low: check carefully)" : ""}`;
  return `<form class="draft" data-id="${esc(x.id)}">
    <div class="thumb">${photoBox({ ...x, shop: "" })}</div>
    <div class="stack">
      <p class="hint">${x.source === "instagram" ? "Imported (needs your approval)" : "Uploaded"} · ${x.tag_source === "model" ? "AI-suggested tags: check before publishing" : "tag it yourself"} · ${conf}</p>
      ${FIELDS.map((f) => `<label>${LABELS[f]}<input name="${f}" value="${esc(x[f] || "")}" list="dl-${f}" autocomplete="off"></label>`).join("")}
      <div class="row"><button type="submit">Approve and publish</button><button type="button" class="ghost delete">Delete</button></div>
      <p class="msg" hidden></p>
    </div>
  </form>`;
}
function wireDraft(form) {
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const tags = Object.fromEntries(FIELDS.map((f) => [f, form.elements[f].value]));
    try {
      await api(`/api/barber/posts/${form.dataset.id}`, { method: "PATCH", json: { tags, approve: true } });
      loadDashboard();
    } catch (err) { message(form.querySelector(".msg"), err.message, true); }
  });
  form.querySelector(".delete").addEventListener("click", async () => {
    await api(`/api/barber/posts/${form.dataset.id}`, { method: "DELETE" });
    loadDashboard();
  });
}

async function uploadPosts(input, source) {
  if (!input.files.length) return;
  const fd = new FormData();
  [...input.files].forEach((f) => fd.append("photos", f));
  fd.append("source", source);
  message($("post-msg"), source === "instagram" ? "Importing as drafts…" : "Tagging your photos…");
  try {
    const { posts } = await api("/api/barber/posts", { method: "POST", body: fd });
    const live = posts.filter((x) => x.status === "live").length;
    const issues = [...new Set(posts.map((x) => x.issue).filter(Boolean))];
    message($("post-msg"), `${posts.length} photo${posts.length === 1 ? "" : "s"} added: ${live} published, ${posts.length - live} waiting for your review. ${issues.join(" ")}`);
    loadDashboard();
  } catch (err) { message($("post-msg"), err.message, true); }
  input.value = "";
}
$("post-upload").addEventListener("change", (e) => uploadPosts(e.target, "upload"));
$("post-import").addEventListener("change", (e) => uploadPosts(e.target, "instagram"));

$("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  try {
    await api("/api/barber/profile", { method: "PATCH", json: { service: f.service.value, price: f.price.value, minutes: f.minutes.value } });
    message($("profile-msg"), "Saved.");
  } catch (err) { message($("profile-msg"), err.message, true); }
});

async function loadSlots() {
  const { slots } = await api("/api/barber/slots");
  const byDay = new Map();
  for (const s of slots) {
    const k = s.start.slice(0, 10);
    if (!byDay.has(k)) byDay.set(k, []);
    byDay.get(k).push(s);
  }
  $("slots").innerHTML = [...byDay.values()].slice(0, 7).map((list) => `
    <div class="day"><div class="day-name">${esc(dayLabel(list[0].start))}</div><div class="times">
      ${list.map((s) => s.status === "open"
        ? `<button class="time" data-rm="${s.id}" title="Remove this open slot">${esc(timeLabel(s.start))} ×</button>`
        : `<span class="time taken" title="${s.booking_id ? "Booked by " + esc(s.customer_name) : "Taken (sample)"}">${esc(timeLabel(s.start))}</span>`).join("")}
    </div></div>`).join("") + `<p class="hint">Showing the next 7 days. Grey times are booked. Generated hours are sample availability.</p>`;
  $("slots").querySelectorAll("[data-rm]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/api/barber/slots/${b.dataset.rm}`, { method: "DELETE" }); loadSlots(); }
    catch (err) { message($("slot-msg"), err.message, true); }
  }));
}
$("slot-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/barber/slots", { json: { start: e.target.elements.start.value } });
    message($("slot-msg"), "Slot added.");
    loadSlots();
  } catch (err) { message($("slot-msg"), err.message, true); }
});

boot();
