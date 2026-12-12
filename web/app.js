"use strict";
/* Bridge Protocol demo: self-contained in-browser simulation mirroring the
   core rules in CONTRACT.md. No network, no external resources. Demand is
   pre-generated from a fixed seed per scenario, so every policy faces
   identical demand. */
const LIMIT = 12;
const DEMAND_TICKS = 900;
const TICK_MS = 130;

const POLICY_NOTES = {
  unlimited: "Unlimited: no load limit, no toll, admit everyone. Closures still happen — physics is not a policy.",
  fixed: "Fixed: hard load limit of 12 plus a flat toll of 2.0, first-in-first-out admission.",
  dynamic: "Dynamic: load limit plus a congestion toll that rises with queue and load. Value-aware admission with aging; vehicles whose toll exceeds their value may abandon, and that loss is counted.",
  managed: "Managed: dynamic toll plus resonance desync (synchronised admissions are staggered) and inspection windows shortened by scheduling into low demand.",
};
const SCENARIO_NOTES = {
  steady: "Steady: even arrivals, occasional short closures.",
  surge: "Surge: periodic arrival bursts overwhelm a naive bridge.",
  synchronised: "Synchronised: coordinated herds (striped, marked S) march in step and drive resonance.",
  inspection: "Inspection: long periodic inspection closures; queues form and discharge.",
  drawbridge: "Drawbridge: periodic drawbridge openings stop the road so batch traffic (boats) passes.",
};

function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeVehicle(rng, sync) {
  const r = rng();
  const weight = r < 0.5 ? 1 : r < 0.8 ? 2 : r < 0.95 ? 3 : 4;
  // Heavy bulk tends to be low value; light traffic is often urgent.
  const value = Math.max(2, Math.round(3 + rng() * 9 - (weight - 1) * 1.2));
  return { weight, value, sync: !!sync, crossTicks: 20 + weight * 2 };
}

function generateDemand(scenario) {
  const rng = mulberry32(42);
  const byTick = Array.from({ length: DEMAND_TICKS }, () => []);
  for (let t = 0; t < DEMAND_TICKS; t++) {
    const spawn = (sync) => byTick[t].push(makeVehicle(rng, sync));
    if (scenario === "steady") {
      if (rng() < 0.30) spawn(rng() < 0.1);
    } else if (scenario === "surge") {
      const burst = t % 180 >= 60 && t % 180 < 98;
      if (rng() < (burst ? 0.95 : 0.24)) spawn(rng() < 0.1);
      if (burst && rng() < 0.55) spawn(false);
    } else if (scenario === "synchronised") {
      if (t % 90 === 20) { for (let i = 0; i < 8; i++) spawn(true); }
      if (rng() < 0.22) spawn(false);
    } else if (scenario === "inspection") {
      if (rng() < 0.38) spawn(rng() < 0.1);
    } else if (scenario === "drawbridge") {
      if (rng() < 0.40) spawn(rng() < 0.1);
      if (t % 240 >= 166 && t % 240 < 190 && rng() < 0.5) spawn(false);
    }
  }
  return byTick;
}

/* Closure schedule: returns "open" | "inspection" | "drawbridge". */
function closureState(scenario, policy, tick) {
  if (scenario === "inspection") {
    const len = policy === "managed" ? 24 : 40;
    if (tick % 220 >= 110 && tick % 220 < 110 + len) return "inspection";
  } else if (scenario === "drawbridge") {
    if (tick % 240 >= 120 && tick % 240 < 166) return "drawbridge";
  } else {
    const len = policy === "managed" ? 11 : 18;
    if (tick % 360 >= 300 && tick % 360 < 300 + len) return "inspection";
    if (tick % 420 >= 368 && tick % 420 < 368 + 20) return "drawbridge";
  }
  return "open";
}

const state = {
  policy: "managed",
  scenario: "synchronised",
  demand: null,
  tick: 0,
  queue: [],
  crossing: [],
  exiting: [],
  nextId: 1,
  spawned: 0,
  completed: 0,
  abandoned: 0,
  totalDelay: 0,
  overloadTicks: 0,
  dangerTicks: 0,
  amplitude: 0,
  toll: 0,
  closure: "open",
  lastSyncAdmitTick: -99,
  paused: false,
  reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
};

function load() { return state.crossing.reduce((s, v) => s + v.weight, 0); }
function syncLoad() { return state.crossing.filter((v) => v.sync).reduce((s, v) => s + v.weight, 0); }

function currentToll() {
  if (state.policy === "unlimited") return 0;
  if (state.policy === "fixed") return 2;
  return Math.round((1 + state.queue.length * 0.12 + (load() / LIMIT) * 3) * 10) / 10;
}

function reset() {
  state.demand = generateDemand(state.scenario);
  state.tick = 0;
  state.queue = []; state.crossing = []; state.exiting = [];
  state.nextId = 1; state.spawned = 0; state.completed = 0;
  state.abandoned = 0; state.totalDelay = 0;
  state.overloadTicks = 0; state.dangerTicks = 0;
  state.amplitude = 0; state.toll = 0; state.closure = "open";
  state.lastSyncAdmitTick = -99;
  updatePanels(true);
}

function step() {
  const t = state.tick;
  for (const tpl of state.demand[t % DEMAND_TICKS]) {
    state.queue.push({ ...tpl, id: state.nextId++, arrival: t });
    state.spawned++;
  }
  state.closure = closureState(state.scenario, state.policy, t);
  state.toll = currentToll();

  // Elasticity: low-value vehicles abandon when the toll exceeds their
  // value. Counted, never hidden.
  if (state.policy === "dynamic" || state.policy === "managed") {
    const before = state.queue.length;
    state.queue = state.queue.filter(
      (v) => !(t - v.arrival > 25 && state.toll > v.value));
    state.abandoned += before - state.queue.length;
  }

  // Admission.
  if (state.closure === "open" && state.queue.length) {
    if (state.policy === "unlimited") {
      for (const v of state.queue) admit(v, t);
      state.queue = [];
    } else {
      let order = [...state.queue];
      if (state.policy !== "fixed") {
        order.sort((a, b) =>
          (b.value + (t - b.arrival) * 0.08) - (a.value + (t - a.arrival) * 0.08));
      }
      let admitted = 0;
      for (const v of order) {
        if (admitted >= 2) break; // entrance capacity per tick
        if (load() + v.weight > LIMIT) {
          if (state.policy === "fixed") break; // strict FIFO head blocking
          continue;
        }
        if (state.policy === "managed" && v.sync &&
            t - state.lastSyncAdmitTick < 3) continue; // desync stagger
        admit(v, t);
        if (v.sync) state.lastSyncAdmitTick = t;
        state.queue = state.queue.filter((q) => q.id !== v.id);
        admitted++;
      }
    }
  }

  // Crossing progress and completion.
  const still = [];
  for (const v of state.crossing) {
    if (t - v.admitTick >= v.crossTicks) {
      state.completed++;
      state.totalDelay += Math.max(0, t - (v.arrival + v.crossTicks));
      state.exiting.push({ ...v, exitTick: t });
    } else still.push(v);
  }
  state.crossing = still;
  state.exiting = state.exiting.filter((v) => t - v.exitTick < 10);

  // Overload and resonance accounting.
  const ld = load();
  if (ld > LIMIT) state.overloadTicks++;
  const syncFrac = ld > 0 ? syncLoad() / ld : 0;
  const drive = syncFrac * (ld / LIMIT) * 0.16;
  const damping = state.policy === "managed" ? 0.10 : 0.045;
  state.amplitude = Math.max(0,
    state.amplitude + drive - damping * state.amplitude -
    (syncLoad() === 0 ? 0.02 : 0));
  if (state.amplitude > 1) state.dangerTicks++;

  state.tick++;
  updatePanels(false);
}
function admit(v, t) { state.crossing.push({ ...v, admitTick: t }); }

/* ---------- Panels / status in words ---------- */
const $ = (id) => document.getElementById(id);
let lastStatusKey = "";
function statusText() {
  const ld = load();
  let base;
  if (state.closure === "inspection") {
    base = "Status: INSPECTION — bridge closed to road traffic. Queue forming: " +
      state.queue.length + " waiting.";
  } else if (state.closure === "drawbridge") {
    base = "Status: DRAWBRIDGE OPEN — road closed, batch boat passing. Queue forming: " +
      state.queue.length + " waiting.";
  } else {
    base = "Status: OPEN — " + state.policy + " policy, " + state.scenario +
      " scenario. Queue " + state.queue.length + ", crossing " +
      state.crossing.length + ".";
  }
  if (ld > LIMIT) base += " WARNING: OVERLOAD — deck load " + ld + " exceeds safe limit " + LIMIT + ".";
  if (state.amplitude > 1) base += " WARNING: RESONANCE DANGER — amplitude " + state.amplitude.toFixed(2) + " above 1.00.";
  return base;
}
function updatePanels(force) {
  const ld = load();
  $("loadText").textContent = ld + " / " + LIMIT + " (" + Math.round((ld / LIMIT) * 100) + "%)";
  const lb = $("loadBar");
  lb.style.width = Math.min(100, (ld / (LIMIT * 1.333)) * 100) + "%";
  lb.className = "fill load" + (ld > LIMIT ? " over" : "");
  $("loadNote").textContent = ld > LIMIT
    ? "Load state: OVERLOAD — above the safe limit (marker)."
    : "Load state: SAFE — at or below the safe limit (marker).";
  $("ampText").textContent = state.amplitude.toFixed(2);
  const ab = $("ampBar");
  ab.style.width = Math.min(100, (state.amplitude / 1.5) * 100) + "%";
  ab.className = "fill amp" + (state.amplitude > 1 ? " danger" : "");
  $("ampNote").textContent = state.amplitude > 1
    ? "Resonance state: DANGER — amplitude above 1.00, deck oscillating."
    : state.amplitude > 0.55
      ? "Resonance state: BUILDING — synchronised load is exciting the deck."
      : "Resonance state: CALM (danger above 1.00).";
  $("tollText").textContent = state.toll.toFixed(1);
  $("tollNote").textContent =
    state.policy === "unlimited" ? "Toll: none under this policy." :
    state.policy === "fixed" ? "Toll: flat 2.0 per crossing." :
    "Toll: congestion price from queue length and deck load; low-value vehicles may abandon.";
  $("cCompleted").textContent = state.completed;
  $("cDelay").textContent = state.completed
    ? (state.totalDelay / state.completed).toFixed(1) : "0.0";
  $("cOverload").textContent = state.overloadTicks;
  $("cDanger").textContent = state.dangerTicks;
  $("cQueue").textContent = state.queue.length;
  $("cAbandoned").textContent = state.abandoned;
  $("cSpawned").textContent = state.spawned;
  $("cTick").textContent = state.tick;
  // Throttle the live region: announce on state change or every ~2 seconds.
  const key = state.closure + "|" + (ld > LIMIT) + "|" + (state.amplitude > 1);
  if (force || key !== lastStatusKey || state.tick % 16 === 0) {
    $("status").textContent = statusText();
    lastStatusKey = key;
  }
}

/* ---------- Canvas scene ---------- */
const canvas = $("scene");
const ctx = canvas.getContext("2d");
const DECK_Y = 252, DECK_X0 = 130, DECK_X1 = 830;

function vehicle(x, y, v, deckOff) {
  const w = 26 + v.weight * 5, h = 15 + v.weight * 2;
  const top = y - h + deckOff;
  ctx.fillStyle = v.sync ? "#8a4b08" : v.weight >= 3 ? "#5b4a68" : "#0f5e63";
  ctx.beginPath(); ctx.roundRect(x - w / 2, top, w, h, 4); ctx.fill();
  ctx.fillStyle = "rgba(255,255,255,.85)";
  ctx.fillRect(x - w / 4, top + 3, w / 2, 6);
  if (v.sync) { // stripes + S: synchronised is never colour alone
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2;
    for (let i = -1; i <= 1; i++) {
      ctx.beginPath(); ctx.moveTo(x + i * 9 - 4, top + h); ctx.lineTo(x + i * 9 + 4, top); ctx.stroke();
    }
    ctx.fillStyle = "#fff"; ctx.font = "bold 11px system-ui";
    ctx.textAlign = "center"; ctx.fillText("S", x, top - 3);
  }
  ctx.fillStyle = "#17242e";
  for (const dx of [-w / 3, w / 3]) {
    ctx.beginPath(); ctx.arc(x + dx, y + deckOff, 4.5, 0, Math.PI * 2); ctx.fill();
  }
  ctx.fillStyle = "#fff"; ctx.font = "bold 10px system-ui"; ctx.textAlign = "center";
  ctx.fillText(String(v.weight), x, top + h - 3);
}

function draw(now, frac) {
  const W = canvas.width, H = canvas.height;
  const reduced = state.reducedMotion;
  const deckOff = reduced ? 0
    : Math.sin(now / 170) * Math.min(state.amplitude, 2) * 5;
  // Sky and hills
  const sky = ctx.createLinearGradient(0, 0, 0, 300);
  sky.addColorStop(0, "#bcd9e8"); sky.addColorStop(1, "#eef3e9");
  ctx.fillStyle = sky; ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = "#f4c95d";
  ctx.beginPath(); ctx.arc(862, 58, 26, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "rgba(255,255,255,.9)";
  for (const [cx, cy] of [[150, 56], [430, 40], [700, 70]]) {
    ctx.beginPath();
    ctx.ellipse(cx, cy, 52, 15, 0, 0, Math.PI * 2);
    ctx.ellipse(cx + 34, cy + 5, 38, 12, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.fillStyle = "#9db89a";
  ctx.beginPath(); ctx.moveTo(0, 262);
  ctx.quadraticCurveTo(220, 196, 470, 252);
  ctx.quadraticCurveTo(720, 196, 960, 256);
  ctx.lineTo(960, 300); ctx.lineTo(0, 300); ctx.fill();
  // Water
  ctx.fillStyle = "#2e7d96"; ctx.fillRect(0, 302, W, H - 302);
  ctx.strokeStyle = "rgba(255,255,255,.55)"; ctx.lineWidth = 2;
  const waveOff = reduced ? 0 : (now / 40) % 48;
  for (let row = 0; row < 4; row++) {
    ctx.beginPath();
    for (let x = -48; x < W + 48; x += 48) {
      ctx.arc(x + waveOff + (row % 2) * 24, 322 + row * 24, 15, Math.PI * 1.08, Math.PI * 1.92);
    }
    ctx.stroke();
  }
  // Banks
  ctx.fillStyle = "#7d9b6a";
  ctx.fillRect(0, 262, 150, 58); ctx.fillRect(810, 262, 150, 58);
  ctx.fillStyle = "#4c4c4c";
  ctx.fillRect(0, DECK_Y, 150, 10); ctx.fillRect(810, DECK_Y, 150, 10);
  ctx.fillStyle = "#17242e"; ctx.font = "bold 12px system-ui"; ctx.textAlign = "left";
  ctx.fillText("QUEUE", 12, 196);
  ctx.fillText("EXIT", 896, 196);

  // Boat (batch traffic) — passes while the drawbridge is open
  if (state.closure === "drawbridge") {
    const phase = (state.tick % 46) / 46;
    const bx = 330 + phase * 300, by = 338;
    ctx.fillStyle = "#7a3b2e";
    ctx.beginPath();
    ctx.moveTo(bx - 52, by); ctx.lineTo(bx + 52, by);
    ctx.lineTo(bx + 36, by + 20); ctx.lineTo(bx - 36, by + 20); ctx.fill();
    ctx.fillStyle = "#e8dcc0"; ctx.fillRect(bx - 30, by - 22, 60, 22);
    ctx.strokeStyle = "#17242e"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(bx, by - 22); ctx.lineTo(bx, by - 62); ctx.stroke();
    ctx.fillStyle = "#fff";
    ctx.beginPath(); ctx.moveTo(bx, by - 62); ctx.lineTo(bx, by - 26); ctx.lineTo(bx + 30, by - 26); ctx.fill();
    ctx.fillStyle = "#17242e"; ctx.font = "bold 11px system-ui"; ctx.textAlign = "center";
    ctx.fillText("BATCH BOAT", bx, by + 36);
  }

  // Towers, cables, piers
  ctx.strokeStyle = "#33505c"; ctx.lineWidth = 7;
  for (const tx of [300, 660]) {
    ctx.beginPath(); ctx.moveTo(tx, DECK_Y + deckOff); ctx.lineTo(tx, 104); ctx.stroke();
  }
  ctx.lineWidth = 2.5; ctx.strokeStyle = "rgba(51,80,92,.75)";
  ctx.beginPath();
  ctx.moveTo(DECK_X0, DECK_Y + deckOff);
  ctx.quadraticCurveTo(300, 96, 480, DECK_Y - 46 + deckOff);
  ctx.quadraticCurveTo(660, 96, DECK_X1, DECK_Y + deckOff);
  ctx.stroke();
  ctx.fillStyle = "#5d6d73";
  for (const px of [240, 700]) ctx.fillRect(px, DECK_Y + 8, 22, 52);

  // Deck (with a raised drawbridge segment when open)
  ctx.fillStyle = "#3d3d3d";
  if (state.closure === "drawbridge") {
    ctx.fillRect(DECK_X0, DECK_Y + deckOff, 300, 10);
    ctx.fillRect(530, DECK_Y + deckOff, DECK_X1 - 530, 10);
    ctx.save();
    ctx.translate(430, DECK_Y + deckOff);
    ctx.rotate(-0.92);
    ctx.fillRect(0, -5, 100, 10);
    ctx.restore();
    ctx.fillStyle = "#a11d1d"; ctx.font = "bold 14px system-ui"; ctx.textAlign = "center";
    ctx.fillText("DRAWBRIDGE OPEN — ROAD CLOSED", 480, 150);
  } else {
    ctx.fillRect(DECK_X0, DECK_Y + deckOff, DECK_X1 - DECK_X0, 10);
  }
  ctx.strokeStyle = "#f4c95d"; ctx.lineWidth = 2; ctx.setLineDash([16, 14]);
  ctx.beginPath(); ctx.moveTo(DECK_X0, DECK_Y + 5 + deckOff);
  ctx.lineTo(DECK_X1, DECK_Y + 5 + deckOff); ctx.stroke(); ctx.setLineDash([]);

  // Inspection barrier and sign
  if (state.closure === "inspection") {
    ctx.fillStyle = "#e07b1f";
    for (const cx of [138, 168, 198]) {
      ctx.beginPath(); ctx.moveTo(cx, DECK_Y); ctx.lineTo(cx + 9, DECK_Y - 22);
      ctx.lineTo(cx + 18, DECK_Y); ctx.fill();
    }
    ctx.fillStyle = "#fff"; ctx.strokeStyle = "#9a4b00"; ctx.lineWidth = 2;
    ctx.fillRect(356, 128, 248, 34); ctx.strokeRect(356, 128, 248, 34);
    ctx.fillStyle = "#9a4b00"; ctx.font = "bold 15px system-ui"; ctx.textAlign = "center";
    ctx.fillText("INSPECTION — CLOSED", 480, 150);
  }

  // Queued vehicles on the left bank (two rows, then a count)
  const shown = state.queue.slice(0, 14);
  shown.forEach((v, i) => {
    const row = Math.floor(i / 4), col = i % 4;
    vehicle(122 - col * 36, DECK_Y - row * 34, v, 0);
  });
  if (state.queue.length > shown.length) {
    ctx.fillStyle = "#17242e"; ctx.font = "bold 12px system-ui"; ctx.textAlign = "left";
    ctx.fillText("+" + (state.queue.length - shown.length) + " more queued", 10, 130);
  }
  // Crossing vehicles ride the oscillating deck
  for (const v of state.crossing) {
    const p = Math.min(1, (state.tick - v.admitTick + frac) / v.crossTicks);
    vehicle(DECK_X0 + 20 + p * (DECK_X1 - DECK_X0 - 40),
      DECK_Y - (v.id % 2) * 4, v, deckOff);
  }
  for (const v of state.exiting) {
    const p = (state.tick - v.exitTick + frac) / 10;
    vehicle(DECK_X1 + 24 + p * 110, DECK_Y, v, 0);
  }
  // Amplitude readout on canvas too (words, not colour alone)
  ctx.fillStyle = "rgba(23,36,46,.88)";
  ctx.beginPath(); ctx.roundRect(14, 14, 300, 52, 8); ctx.fill();
  ctx.fillStyle = "#fff"; ctx.font = "bold 13px system-ui"; ctx.textAlign = "left";
  ctx.fillText("Load " + load() + " / limit " + LIMIT +
    (load() > LIMIT ? " — OVERLOAD" : " — SAFE"), 26, 36);
  ctx.fillText("Resonance amplitude " + state.amplitude.toFixed(2) +
    (state.amplitude > 1 ? " — DANGER" : ""), 26, 56);
}

/* ---------- Controls ---------- */
function wireGroup(attr, key, notes, noteId) {
  document.querySelectorAll("[data-" + attr + "]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state[key] = btn.dataset[attr];
      document.querySelectorAll("[data-" + attr + "]").forEach((b) =>
        b.setAttribute("aria-pressed", String(b === btn)));
      $(noteId).textContent = notes[state[key]];
      reset();
    });
  });
  $(noteId).textContent = notes[state[key]];
}
wireGroup("policy", "policy", POLICY_NOTES, "policyNote");
wireGroup("scenario", "scenario", SCENARIO_NOTES, "scenarioNote");

$("pauseBtn").addEventListener("click", () => {
  state.paused = !state.paused;
  $("pauseBtn").textContent = state.paused ? "Resume" : "Pause";
  $("pauseBtn").setAttribute("aria-pressed", String(state.paused));
});
$("stepBtn").addEventListener("click", () => { step(); draw(performance.now(), 0); });
$("restartBtn").addEventListener("click", reset);
const motionToggle = $("motionToggle");
motionToggle.checked = state.reducedMotion;
motionToggle.addEventListener("change", () => { state.reducedMotion = motionToggle.checked; });

/* ---------- Main loop ---------- */
reset();
let lastTickAt = performance.now();
let firstFrame = true;
function frame(now) {
  const interval = state.reducedMotion ? 420 : TICK_MS;
  let frac = 0;
  if (!state.paused) {
    frac = Math.min(1, (now - lastTickAt) / interval);
    if (now - lastTickAt >= interval) { step(); lastTickAt = now; frac = 0; }
  }
  draw(now, state.paused || state.reducedMotion ? 0 : frac);
  if (firstFrame) { firstFrame = false; $("loading").hidden = true; }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

/* Exposed for headless verification. */
window.__bridgeDemo = {
  state,
  step,
  reset,
  snapshot: () => ({
    policy: state.policy, scenario: state.scenario, tick: state.tick,
    spawned: state.spawned, completed: state.completed,
    abandoned: state.abandoned, queue: state.queue.length,
    crossing: state.crossing.length, load: load(), limit: LIMIT,
    toll: state.toll, amplitude: state.amplitude, closure: state.closure,
    overloadTicks: state.overloadTicks, dangerTicks: state.dangerTicks,
    meanDelay: state.completed ? state.totalDelay / state.completed : 0,
    status: $("status").textContent,
    loadingHidden: $("loading").hidden,
  }),
};
