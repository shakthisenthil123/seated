// Mobile nav toggle
const ham = document.getElementById("hamburger"), links = document.getElementById("navlinks");
if (ham) ham.addEventListener("click", () => {
  const open = links.classList.toggle("open");
  ham.setAttribute("aria-expanded", open);
});

// Seat picker
const form = document.getElementById("seatForm");
if (form) {
  const price = +form.dataset.price, chosen = new Set();
  const input = document.getElementById("seatsInput"), summary = document.getElementById("summary"), go = document.getElementById("proceed");
  form.querySelectorAll(".seat:not(.taken)").forEach(btn => btn.addEventListener("click", () => {
    const s = btn.dataset.seat;
    if (!s) return;
    if (chosen.has(s)) chosen.delete(s); else if (chosen.size < 8) chosen.add(s);
    btn.classList.toggle("picked", chosen.has(s));
    input.value = [...chosen].join(",");
    summary.textContent = chosen.size ? `${[...chosen].sort().join(", ")}: ₹${chosen.size * price}` : "Select up to 8 seats";
    go.disabled = !chosen.size;
  }));
}

// Registration role picker highlight
const roleInputs = document.querySelectorAll('input[name="role"]');
if (roleInputs.length) {
  const highlight = () => {
    const checked = document.querySelector('input[name="role"]:checked');
    document.querySelectorAll(".role-opt").forEach(o => o.classList.toggle("is-active", o.contains(checked)));
  };
  roleInputs.forEach(r => r.addEventListener("change", highlight));
  highlight();
}
const methodInputs = document.querySelectorAll('input[name="method"]');
if (methodInputs.length) {
  const showPanel = () => {
    const checked = document.querySelector('input[name="method"]:checked');
    const active = checked ? checked.value : "card";
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("hidden", p.dataset.panel !== active));
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("is-active", t.contains(checked)));
  };
  methodInputs.forEach(r => r.addEventListener("change", showPanel));
  showPanel();
}

// Dashboard tabs
document.querySelectorAll(".tab-btn").forEach(btn => btn.addEventListener("click", () => {
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  document.querySelectorAll(".tab-content").forEach(c => c.classList.toggle("hidden", c.dataset.content !== btn.dataset.target));
}));

// Card number spacing
const card = document.getElementById("card");
if (card) card.addEventListener("input", () => card.value = card.value.replace(/\D/g, "").slice(0, 16).replace(/(.{4})/g, "$1 ").trim());

// Expiry MM/YY auto-slash
const exp = document.getElementById("exp");
if (exp) exp.addEventListener("input", () => {
  let v = exp.value.replace(/\D/g, "").slice(0, 4);
  if (v.length >= 3) v = v.slice(0, 2) + "/" + v.slice(2);
  exp.value = v;
});

// Seat-hold countdown
const t = document.getElementById("timer");
if (t) {
  let n = +t.dataset.left;
  const tick = () => { t.textContent = `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`; if (n-- <= 0) location.href = "/"; };
  tick(); setInterval(tick, 1000);
}

// Confirm dialogs
document.querySelectorAll("form[data-confirm]").forEach(f => f.addEventListener("submit", e => { if (!confirm(f.dataset.confirm)) e.preventDefault(); }));
