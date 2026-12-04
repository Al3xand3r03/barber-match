const FIELDS = ["fade", "style", "texture", "lineup", "beard"];
const LABELS = { fade: "Fade", style: "Style", texture: "Texture", lineup: "Lineup", beard: "Beard" };
const $ = (id) => document.getElementById(id);

let photoFile = null;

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
  for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

// ---------- startup ----------
fetch("/api/health").then((r) => r.json()).then((h) => {
  $("status").textContent = `${h.haircuts} haircuts · ${h.shops} shops · ` +
    (h.gemini ? "Gemini on" : "Gemini off (text only)");
}).catch(() => {});

fetch("/api/terms").then((r) => r.json()).then((terms) => {
  $("datalists").innerHTML = FIELDS.map((f) =>
    `<datalist id="dl-${f}">${terms[f].map((v) => `<option value="${esc(v)}">`).join("")}</datalist>`).join("");
}).catch(() => {});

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
  photoFile = file || null;
  const img = $("preview");
  if (photoFile) {
    img.src = URL.createObjectURL(photoFile);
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
  if (!photoFile && !description) {
    message($("input-msg"), "Upload a photo or describe the cut you want.", true);
    return;
  }
  const fd = new FormData();
  if (photoFile) fd.append("photo", photoFile);
  fd.append("description", description);
  fd.append("texture", $("texture").value);

  const btn = $("find-btn");
  btn.disabled = true; btn.textContent = "Reading your cut…";
  message($("input-msg"), "");
  try {
    const res = await fetch("/api/extract", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) { message($("input-msg"), data.error || "Something went wrong.", true); return; }
    if (!data.usable) { // R-PHOTO-01
      message($("input-msg"), `We couldn't use that photo: ${data.issue} Try another photo or describe the cut.`, true);
      return;
    }
    fillAttributes(data);
    await runMatch();
  } catch (err) {
    message($("input-msg"), "Couldn't reach the server. Is app.py running?", true);
  } finally {
    btn.disabled = false; btn.textContent = "Find my barber";
  }
});

function fillAttributes(data) {
  const form = $("attr-form");
  FIELDS.forEach((f) => { form.elements[f].value = data.attributes[f] || ""; });
  const source = data.source === "gemini" ? "Gemini" : "Keyword match";
  $("summary").innerHTML = `${esc(data.summary || "Check the details below.")} <span class="badge">${source}</span>`;
  message($("attr-msg"), data.warning || "");
  show($("step-attrs"));
}

// ---------- step 2 -> 3: match ----------
$("attr-form").addEventListener("submit", (e) => { e.preventDefault(); runMatch(); });

async function runMatch() {
  const form = $("attr-form");
  const body = Object.fromEntries(FIELDS.map((f) => [f, form.elements[f].value.trim()]));
  const res = await fetch("/api/match", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json();
  renderResults(data);
  $("step-results").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderResults(data) {
  show($("step-results"));
  message($("results-msg"), data.status === "ok" ? "" : data.message, data.status === "empty");

  $("top-barbers").innerHTML = (data.top_barbers || []).map((b, i) => `
    <div class="barber">
      <div class="rank">#${i + 1}</div>
      <div class="name">${esc(b.barber || b.shop)}</div>
      <div class="shop">${b.barber ? esc(b.shop) : "Shop portfolio"} · ${b.posts} cuts</div>
      <div class="pct">${b.match_pct}%</div>
    </div>`).join("");

  $("feed").innerHTML = (data.feed || []).map((p) => {
    const h = hue(p.shop);
    const img = p.photo_url
      ? `<img src="${esc(p.photo_url)}" alt="${esc(p.style)}">`
      : `<span>${esc(p.style)}</span>`;
    return `
    <article class="post">
      <div class="img" style="background: linear-gradient(135deg, hsl(${h} 35% 32%), hsl(${(h + 40) % 360} 30% 48%))">
        ${img}<span class="pct">${p.match_pct}% match</span>
      </div>
      <div class="body">
        <div class="who">${esc(p.barber || p.shop)} ${p.barber ? `<span>· ${esc(p.shop)}</span>` : ""}</div>
        <dl>${FIELDS.map((f) => `<dt>${LABELS[f]}</dt><dd>${esc(p[f] || "—")}</dd>`).join("")}</dl>
        <p class="why">${esc(p.reason)}</p>
      </div>
    </article>`;
  }).join("");
}
