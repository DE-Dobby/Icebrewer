// The film. Nothing here reads a clock: seek(t) draws the picture of second t,
// and render.py takes one after another.
import { CAPTIONS, LENGTH, POSTER, SHOWN, WORDS } from "./words.js";

const lang = new URLSearchParams(location.search).get("lang") ?? "en";
document.documentElement.lang = lang;
const words = WORDS[lang];
const $ = (s, from = document) => from.querySelector(s);
const NEAR = 690, PW = 1800, PH = 844, PX = 60, PY = 44, WIDE = 1440;

/* ---- movement ---- */
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const mix = (a, b, p) => a + (b - a) * p;
/** How far second t is between a and a + d. */
const part = (t, a, d) => clamp((t - a) / d);
const out = (p) => 1 - (1 - p) ** 4;
const into = (p) => p ** 3;
const both = (p) => p * p * p * (p * (p * 6 - 15) + 10);
const cubic = (p) => (p < 0.5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2);
/** Past the mark once and softly back. */
const spring = (p) => (p <= 0 ? 0 : p >= 1 ? 1 : 1 - Math.exp(-6.5 * p) * Math.cos(9.5 * p) * (1 - p));
/** In at a, out at b. */
const during = (t, a, b, d = 0.25) => out(part(t, a, d)) * (1 - both(part(t, b - d, d)));

const make = (tag, className, parent, html = "") => {
  const e = document.createElement(tag);
  e.className = className;
  e.innerHTML = html;
  parent?.append(e);
  return e;
};
const NS = "http://www.w3.org/2000/svg";
const draw = (tag, attributes, parent) => {
  const e = document.createElementNS(NS, tag);
  for (const k in attributes) e.setAttribute(k, attributes[k]);
  parent?.append(e);
  return e;
};

/* ---- the shapes of the program: a bean collects, a dripper transforms, an ice cube loads ---- */
document.body.prepend(make("div", "", null, await (await fetch("/stations.svg")).text()));
const outlines = Object.fromEntries(
  ["co", "tr", "sv"].map((k) => {
    const shape = $("#shape-" + k), length = shape.getTotalLength(), n = 260;
    const turn = k === "sv" ? (8 * Math.PI) / 180 : 0;
    return [k, Array.from({ length: n }, (_, i) => {
      const p = shape.getPointAtLength((length * i) / n), x = p.x - 15, y = p.y - 15 + (k === "tr" ? 1.7 : 0);
      return [x * Math.cos(turn) - y * Math.sin(turn), x * Math.sin(turn) + y * Math.cos(turn)];
    })];
  }),
);
/** The outline of a shape as a clip, `s` times its size. */
const clip = (k, s, x = PW / 2, y = PH / 2) =>
  `polygon(${outlines[k].map(([a, b]) => `${(a * s + x).toFixed(2)}px ${(b * s + y).toFixed(2)}px`).join(",")})`;
const COVER = 112;
const sign = (band, kind, fill, line, ink) =>
  `<svg viewBox="-7 -7 30 30"><use href="#shape-${band}" x="-7" y="${band === "tr" ? -5.3 : -7}" fill="${fill}" stroke="${line}" stroke-width="1.3"/><use href="#kind-${kind}" width="16" height="16" color="${ink}"/></svg>`;

/* ---- a screen of the program ---- */
const HEAD = `
  /* Every frame is drawn alike, whatever was drawn before it. */
  * { content-visibility: visible !important; }
  /* The small map comes and goes by itself after a move of the canvas. */
  #minimap { display: none !important; }*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}
[data-focus]{outline:2.5px solid var(--o)!important;outline-offset:1px}`;

class World {
  constructor(tall, states, near = [], wide = WIDE) {
    this.tall = tall;
    this.wide = wide;
    this.box = make("div", "world", $("#worlds"));
    this.cam = make("div", "cam", this.box);
    this.frames = {};
    this.over = draw("svg", { width: wide, height: tall }, this.cam);
    this.over.style.zIndex = 5;
    // The settings of a step, brought near: the same column, seen larger.
    this.near = near.length ? { box: make("div", "near", this.box), frames: {}, rolls: [{ t: 0, d: 0, y: 56 }], times: [] } : null;
    if (this.near) {
      this.near.cam = make("div", "cam", this.near.box);
      this.near.over = draw("svg", { width: wide, height: tall }, this.near.cam);
      this.near.over.style.zIndex = 5;
    }
    this.ready = Promise.all([
      ...states.map((name) => this.load(name, this.cam, this.frames)),
      ...near.map((name) => this.load(name, this.near.cam, this.near.frames)),
    ]).then(() => { if (this.near) this.near.x = this.rect(near[0], ".setPane").x; });
    this.presses = make("div", "press", this.box, "<i></i>");
    this.pointer = make("div", "pointer", this.box, `<svg viewBox="0 0 44 52" width="44" height="52" overflow="visible"><path d="M5 4v34.500l8.300-7.700 5.500 13 6.600-2.800-5.500-12.800H31z" fill="#241c17" stroke="#fff" stroke-width="3" stroke-linejoin="round" style="filter:drop-shadow(0 3px 4px #24140a4d)"/></svg>`);
    this.shots = []; this.views = []; this.moves = []; this.clicks = []; this.acts = []; this.grips = [];
    this.seen = [0, 0];
  }
  async load(name, parent, frames) {
    const f = make("iframe", "", parent);
    f.width = this.wide; f.height = this.tall;
    await new Promise((done) => { f.onload = done; f.src = `/states/${lang}/${name}.html`; });
    const d = f.contentDocument;
    const style = d.createElement("style");
    style.textContent = HEAD;
    d.head.append(style);
    d.querySelectorAll("dialog[data-modal]").forEach((x) => { x.removeAttribute("open"); x.showModal(); });
    d.activeElement?.blur();
    await d.fonts.ready;
    d.querySelectorAll("[data-scroll]").forEach((x) => x.scrollTo(...x.dataset.scroll.split(" ").map(Number)));
    await Promise.all([...d.images].map((i) => i.decode().catch(() => {})));
    frames[name] = f;
  }
  find(state, target) {
    const [css, text] = [target].flat();
    const all = [...this.frames[state].contentDocument.querySelectorAll(css)];
    const found = text === undefined ? all[0] : typeof text === "number" ? all.at(text) : all.find((x) => x.textContent.trim() === text) ?? all.find((x) => x.textContent.includes(text));
    if (!found) throw new Error(`${state} has no ${target}`);
    return found;
  }
  rect(state, target) {
    const r = this.find(state, target).getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  }
  at(state, target, fx = 0.5, fy = 0.5) {
    const r = this.rect(state, target);
    return [r.x + r.w * fx, r.y + r.h * fy];
  }
  /** The view of a part of the page, kept inside the page. */
  view(x, y, z) {
    const w = PW / z / 2, h = PH / z / 2;
    return { x: clamp(x, w, this.wide - w), y: clamp(y, h, this.tall - h), z };
  }
  show(t, name, d = 0.16) { this.shots.push({ t, name, d }); }
  look(t, d, view) { this.views.push({ t, d, view }); }
  /** The pointer goes to a point of the page, or of the column brought near. */
  go(t, d, to, near = false) { this.moves.push({ t, d, to, near }); }
  bring(a, b) { this.near.times.push([a, b]); }
  roll(t, d, y) { this.near.rolls.push({ t, d, y }); }
  press(t) { this.clicks.push(t); }
  grip(a, b) { this.grips.push([a, b]); }
  act(f) { this.acts.push(f); }

  camera(t) {
    let now = this.views[0].view;
    for (const { t: a, d, view } of this.views.slice(1)) {
      if (t < a) break;
      const p = cubic(part(t, a, d)), z = now.z * (view.z / now.z) ** p;
      // About a fixed point: the way over the screen stays straight.
      const q = Math.abs(view.z / now.z - 1) > 0.01 ? (1 / z - 1 / now.z) / (1 / view.z - 1 / now.z) : p;
      now = { x: mix(now.x, view.x, q), y: mix(now.y, view.y, q), z };
    }
    return now;
  }
  /** How far the column is in, how far down it is and how large. */
  column(t) {
    if (!this.near) return null;
    let y = this.near.rolls[0].y;
    for (const r of this.near.rolls) y = mix(y, r.y, cubic(part(t, r.t, r.d || 0.01)));
    const inside = Math.max(...this.near.times.map(([a, b]) => out(part(t, a, 0.7)) * (1 - cubic(part(t, b, 0.6)))));
    return { y, inside, z: NEAR / (this.wide - this.near.x), left: PW - NEAR * inside };
  }
  /** The pointer on the screen. */
  screen(t) {
    const c = this.camera(t), k = this.column(t);
    const on = ({ to: [x, y], near }) =>
      near ? [(x - this.near.x) * k.z + k.left, (y - k.y) * k.z] : [(x - c.x) * c.z + PW / 2, (y - c.y) * c.z + PH / 2];
    let now = on(this.moves[0] ?? { to: [0, 0] });
    for (const move of this.moves.slice(1)) {
      if (t < move.t) break;
      const p = both(part(t, move.t, move.d)), to = on(move);
      const bend = Math.sin(Math.PI * p) * 0.05, dx = to[0] - now[0], dy = to[1] - now[1];
      now = [now[0] + dx * p + dy * bend, now[1] + dy * p - dx * bend];
    }
    return now;
  }
  place(t) {
    const c = this.camera(t), [x, y] = this.screen(t);
    return [(x - PW / 2) / c.z + c.x, (y - PH / 2) / c.z + c.y];
  }
  draw(t) {
    const visible = this.visible(t);
    this.box.style.visibility = visible ? "visible" : "hidden";
    const sets = [this.frames, ...(this.near ? [this.near.frames] : [])];
    for (const f of sets.flatMap(Object.values)) f.style.visibility = "hidden";
    if (!visible) return;
    for (const frames of sets) {
      const shots = this.shots.filter((x) => frames[x.name]);
      let k = 0;
      while (k + 1 < shots.length && shots[k + 1].t <= t) k++;
      const p = k ? both(part(t, shots[k].t, shots[k].d)) : 1;
      const put = (shot, z, o) => {
        const s = frames[shot.name].style;
        s.visibility = "visible"; s.zIndex = z; s.opacity = o;
      };
      if (p < 1 && shots[k - 1].name !== shots[k].name) put(shots[k - 1], 1, 1);
      put(shots[k], 2, p);
    }
    const k = this.column(t);
    if (k) {
      this.near.box.style.transform = `translateX(${k.left}px)`;
      this.near.box.style.visibility = k.inside > 0.001 ? "visible" : "hidden";
      this.near.box.style.boxShadow = `-24px 0 60px -10px rgb(74 42 20 / ${0.22 * k.inside})`;
      if (k.inside <= 0.001) for (const f of Object.values(this.near.frames)) f.style.visibility = "hidden";
      this.near.cam.style.transform = `translate(${-this.near.x * k.z}px,${-k.y * k.z}px) scale(${k.z})`;
    }
    const c = this.camera(t);
    this.cam.style.transform = `translate(${PW / 2 - c.x * c.z}px,${PH / 2 - c.y * c.z}px) scale(${c.z})`;
    for (const f of this.acts) f(t);
    const [sx, sy] = this.screen(t);
    const held = Math.max(0, ...this.grips.map(([a, b]) => part(t, a - 0.08, 0.1) * (1 - part(t, b, 0.14))),
      ...this.clicks.map((a) => part(t, a - 0.09, 0.09) * (1 - part(t, a, 0.2))));
    this.pointer.style.transform = `translate(${sx - 5}px,${sy - 4}px) scale(${1.15 * (1 - 0.14 * held)})`;
    this.pointer.style.opacity = this.seen.length ? during(t, this.seen[0], this.seen[1]) : 0;
    const hit = this.clicks.findLast((a) => t >= a);
    const q = hit === undefined ? 1 : part(t, hit, 0.5);
    this.presses.style.transform = `translate(${sx}px,${sy}px) scale(${mix(0.25, 1, out(q))})`;
    this.presses.style.opacity = 0.9 * (1 - q);
  }

  /** A mark drawn around a part of the page. */
  ring(a, b, state, target, pad = 6, round = 12, near = false, up = 0) {
    const r = this.rect(state, target);
    r.y -= up;
    if (!near) {
      // The mark stays inside the screen where the row is wider than it.
      const c = this.camera(a + 0.6), half = PW / c.z / 2 - pad - 9 / c.z * 2;
      const right = Math.min(r.x + r.w, c.x + half);
      r.x = Math.max(r.x, c.x - half);
      r.w = right - r.x;
    }
    const e = draw("rect", { class: "ring", x: r.x - pad, y: r.y - pad, width: r.w + 2 * pad, height: r.h + 2 * pad, rx: round, pathLength: 1, "stroke-width": near ? 2.2 : 2.6 }, near ? this.near.over : this.over);
    this.act((t) => {
      const p = both(part(t, a, 0.55));
      e.style.strokeDasharray = `${p} 2`;
      e.style.opacity = p ? 1 - both(part(t, b - 0.25, 0.25)) : 0;
    });
  }
  /** A step which has just been put down. */
  pop(state, key, t0) {
    const shape = this.find(state, `.n[data-k="${key}"] .station`);
    this.act((t) => { shape.style.scale = mix(0.6, 1, spring(part(t, t0, 0.7))); });
  }
  /** A kind of step from the bar, held by the pointer from a to b. */
  carry(state, a, b, from, to) {
    const e = this.find(state, ".dragged");
    this.go(a, b - a, to);
    this.grip(a - 0.1, b);
    this.show(a, state, 0.08);
    this.act((t) => {
      const [x, y] = this.place(clamp(t, a, b));
      e.style.left = x + "px"; e.style.top = y + "px";
    });
  }
  /** A line pulled from the step `key` to the pointer. */
  pull(state, a, b, key, to) {
    const e = this.find(state, "#sv > path.e.on"), node = this.find(state, `.n[data-k="${to}"]`);
    const [, x, y] = e.getAttribute("d").match(/^M([\d.-]+)[ ,]([\d.-]+)/).map(Number);
    const m = e.getScreenCTM().inverse();
    this.go(a, b - a, this.at(state, `.n[data-k="${to}"] .station`));
    this.grip(a - 0.1, b);
    this.show(a, state, 0.08);
    this.act((t) => {
      const [px, py] = this.place(clamp(t, a, b)), X = px * m.a + m.e, Y = py * m.d + m.f;
      const w = Math.max(24, Math.abs(X - x) / 2);
      e.setAttribute("d", `M${x} ${y}C${x + w} ${y} ${X - w} ${Y} ${X} ${Y}`);
      node.classList.toggle("aim", part(t, a, b - a) > 0.72);
    });
  }
  /** The lines of a flow by the steps they join, as paths of this page. */
  lines(state) {
    const doc = this.frames[state].contentDocument;
    const steps = [...doc.querySelectorAll(".n")].map((n) => [n.dataset.k, this.at(state, `.n[data-k="${n.dataset.k}"] .station`)]);
    const near = (p) => steps.toSorted((a, b) => Math.hypot(a[1][0] - p.x, a[1][1] - p.y) - Math.hypot(b[1][0] - p.x, b[1][1] - p.y))[0][0];
    const found = {};
    for (const e of doc.querySelectorAll("#sv .eg > path.e")) {
      const m = e.getScreenCTM(), end = e.getTotalLength();
      const name = near(e.getPointAtLength(0).matrixTransform(m)) + ">" + near(e.getPointAtLength(end).matrixTransform(m));
      found[name] = { d: e.getAttribute("d"), m: `matrix(${m.a} ${m.b} ${m.c} ${m.d} ${m.e} ${m.f})` };
    }
    return found;
  }
  /** The way of the rows: a line which stays. */
  trail(line, a, d) {
    const e = draw("path", { class: "trail", d: line.d, transform: line.m, pathLength: 1, "stroke-width": 4.5 }, this.over);
    this.act((t) => {
      const p = cubic(part(t, a, d));
      e.style.opacity = p > 0 ? 1 : 0;
      e.style.strokeDasharray = `${p} 2`;
    });
  }
}

/* ---- the screens ---- */
const A = new World(675, ["files", "files-1", "files-2", "two", "filter-drag", "filter-new", "filter-wire", "filter-on", "filter-columns", "filter-0", "filter-1", "filter-2", "filter-3", "filter-4", "filter-count", "filter-done", "join-drag", "join-new", "join-wire-1", "join-one", "join-wire-2", "join-on", "join-left"], ["filter-on", "filter-columns", "filter-0", "filter-1", "filter-2", "filter-3", "filter-4", "filter-count", "join-on", "join-left"]);
const B = new World(675, ["check-on", "check-rule", "check-done", "table-drag", "table-new", "table-wire", "table-done", "saved"], ["check-on", "check-rule"]);
const P = new World(516, ["preview"], [], 1100);
const C = new World(675, ["saved-small", "live-orders", "live-filtered", "live-joined", "live-verify", "live-publish", "live-done"]);
const D = new World(980, ["snapshots", "snapshots-chosen", "snapshots-back"], [], 1100);
const E = new World(675, ["python", "python-result"]);
const F = new World(760, ["changes"], [], 1180);
const G = new World(554, ["runs"], [], 1180);
const worlds = [A, B, C, P, D, E, F, G];
await Promise.all([document.fonts.load("700 20px Pretendard", "a가"), document.fonts.load("600 20px Pretendard", "a가"), document.fonts.load('500 20px "IBM Plex Mono"'), ...worlds.map((w) => w.ready)]);

const TASTE = 30.2, POUR = 47.7, BREW = 5.1, BACK = 55.7, LOOKS = [61.8, 65.3, 68.6], END = 71.9;
const OPENS = 1.3;
const station = (k) => `.n[data-k="${k}"] .station`, port = (k) => `.n[data-k="${k}"] .pt.out`;
const bar = (kind) => {
  const button = (w, s) => [...w.frames[s].contentDocument.querySelectorAll("#lbs .dk")].findIndex((b) => b.innerHTML.includes(`#kind-${kind}"`));
  return (w, s) => w.at(s, ["#lbs .dk", button(w, s)], 0.5, 0.36);
};

/* Brew: two files, a filter and a join. */
{
  const w = A, canvas = w.view(560, 380, 1.72);
  w.visible = (t) => t >= BREW + OPENS && t < TASTE + 0.6;
  w.seen = [7.0, TASTE - 0.1];
  w.show(0, "files");
  w.look(0, 0, w.view(500, 326, 1.6));
  w.go(0, 0, [760, 420]);
  const spot = [[620, 235], [620, 325]];
  ["orders", "customers"].forEach((name, i) => {
    const state = ["files", "files-1"][i], [a, b, c, d] = [[7.2, 0.7, 8.0, 8.8], [9.05, 0.6, 9.75, 10.45]][i];
    const item = w.find(state, `.drItem[data-value="${name}.csv"]`), r = w.rect(state, `.drItem[data-value="${name}.csv"]`);
    const grip = [r.x + 70, r.y + r.h / 2];
    w.go(a, b, grip);
    w.go(c, d - c, spot[i]);
    w.grip(c - 0.1, d);
    const next = ["files-1", "files-2"][i], home = w.at(next, station(name));
    // After the drop the file goes to its step, which lies under the list of files.
    [state, next].forEach((page, after) => {
    const ghost = item.cloneNode(true), drawer = w.find(page, "#filesDrawer");
    drawer.parentElement.append(ghost);
    if (after) drawer.style.zIndex = 70;
    ghost.style.cssText = `position:fixed;z-index:60;margin:0;width:${r.w}px;height:${r.h}px;background:#fff;border:1.5px solid var(--o);border-radius:10px;box-shadow:0 10px 24px #4a2a1430`;
    w.act((t) => {
      const [px, py] = w.place(Math.min(t, d)), gone = cubic(part(t, d + 0.05, 0.5));
      const x = mix(px, home[0] + 40, gone), y = mix(py, home[1], gone);
      const lift = out(part(t, c, 0.2)), size = mix(1, 0.62, both(part(t, c, 0.5)));
      ghost.style.left = x - 70 + "px"; ghost.style.top = y - r.h / 2 + "px";
      ghost.style.transformOrigin = `70px ${r.h / 2}px`;
      ghost.style.width = r.w * size + "px";
      ghost.style.opacity = t < c || gone === 1 ? 0 : 0.96 * lift;
    });
    });
    w.show(d + 0.02, next, 0.2);
  });
  w.go(10.7, 0.6, w.at("files-2", "#filesClose"));
  w.press(11.35);
  w.show(11.4, "two", 0.3);
  w.pop("two", "orders", 11.45); w.pop("two", "customers", 11.55);
  w.look(11.7, 0.95, canvas);

  const lay = (kind, state, a, b, to, key) => {
    w.go(a - 0.75, 0.65, bar(kind)(w, "two"));
    w.carry(state + "-drag", a, b, null, to);
    w.show(b + 0.02, state + "-new", 0.1);
    w.pop(state + "-new", key, b);
  };
  const pull = (state, a, b, from, to, next) => {
    w.go(a - 0.7, 0.6, w.at(state, port(from)));
    w.pull(state, a, b, from, to);
    w.show(b + 0.03, next, 0.12);
  };
  lay("filt", "filter", 13.45, 14.3, w.at("filter-new", station("filtered")), "filtered");
  pull("filter-wire", 15.35, 16.3, "orders", "filtered", "filter-on");
  w.bring(16.75, 22.3);
  w.go(17.1, 0.8, w.at("filter-on", '[data-f="0:col"]', 0.6), true);
  w.press(18.0);
  w.show(18.03, "filter-columns", 0.14);
  w.roll(18.05, 0.6, 104);
  w.go(18.3, 0.55, w.at("filter-columns", ["[role=option]", 4], 0.45), true);
  w.press(18.95);
  w.show(18.98, "filter-0", 0.14);
  w.go(19.15, 0.6, [1330, 405], true);
  [19.35, 19.48, 19.62, 19.75].forEach((t, i) => w.show(t, `filter-${i + 1}`, 0.02));
  w.show(20.15, "filter-count", 0.25);
  w.ring(20.55, 22.4, "filter-count", "#condCount", 5, 14, true);

  w.show(22.45, "filter-done", 0.25);
  w.roll(23.2, 0.1, 56);
  lay("join", "join", 23.8, 24.55, w.at("join-new", station("joined")), "joined");
  pull("join-wire-1", 25.4, 26.0, "filtered", "joined", "join-one");
  pull("join-wire-2", 26.85, 27.55, "customers", "joined", "join-on");
  w.bring(27.6, TASTE + 2);
  const all = [".setPane button", lang === "en" ? "All of Paid orders" : "결제 주문"];
  w.go(27.9, 0.75, w.at("join-on", all, 0.62, 0.72), true);
  w.press(28.8);
  w.show(28.83, "join-left", 0.16);
}

/* Taste: the check, the table and what a load would change. */
{
  const w = B;
  w.visible = (t) => t >= TASTE + OPENS && t < POUR + 0.6;
  w.seen = [TASTE + 1.6, 41.0];
  w.show(0, "check-on");
  w.bring(0, 35.25);
  w.look(0, 0, w.view(800, 380, 1.72));
  w.go(0, 0, [860, 470]);
  w.go(32.3, 0.75, w.at("check-on", '[data-f="checks:suggest:0"]', 0.55, 0.5), true);
  w.press(33.2);
  w.show(33.23, "check-rule", 0.2);
  w.go(33.55, 0.7, [1300, 420], true);
  w.ring(33.7, 35.3, "check-rule", ".checks [role=list]", 5, 14, true);
  w.show(35.35, "check-done", 0.2);
  w.look(35.2, 0.9, w.view(560, 380, 1.72));
  w.go(35.6, 0.65, bar("load")(w, "check-done"));
  w.carry("table-drag", 36.4, 37.15, null, w.at("table-new", station("publish")));
  w.show(37.17, "table-new", 0.1);
  w.pop("table-new", "publish", 37.15);
  w.go(37.3, 0.5, w.at("table-wire", port("checked")));
  w.pull("table-wire", 37.95, 38.6, "checked", "publish");
  w.show(38.63, "table-done", 0.2);
  // The settings close and the bar of steps moves to the middle.
  w.show(39.0, "saved", 0.2);
  const bars = w.find("saved", "#lbs"), way = w.rect("table-done", "#lbs").x - w.rect("saved", "#lbs").x;
  w.act((t) => { bars.style.translate = `${way * (1 - both(part(t, 39.1, 0.6)))}px`; });
  w.look(39.2, 0.95, w.view(1040, 180, 1.9));
  w.go(39.3, 0.95, w.at("saved", [".top .bt", lang === "en" ? "Preview" : "미리 보기"]));
  w.press(40.5);
}
{
  const w = P, a = 40.55;
  w.visible = (t) => t >= a && t < POUR + 0.6;
  w.show(0, "preview");
  w.look(0, 0, w.view(550, 258, PW / 1100));
  w.look(41.6, 1.2, w.view(666, 212, 2.153));
  w.ring(43.8, 45.6, "preview", "td.changed", 1, 7);
  w.ring(45.5, POUR + 0.6, "preview", "tr[data-mark=added]", 0, 7);
  // Near by, the window fills the screen up to its corners.
  const pane = w.find("preview", "dialog[data-modal]"), corner = parseFloat(getComputedStyle(pane).borderTopLeftRadius);
  w.act((t) => { pane.style.borderRadius = `${corner * (1 - both(part(t, 42.2, 0.5)))}px`; });
  // The window opens over the page.
  w.act((t) => {
    const p = out(part(t, a, 0.45));
    w.box.style.opacity = Math.min(1, p * 1.5);
    w.box.style.scale = mix(0.94, 1, p);
  });
}

/* Pour: the run, along the lines to the table. */
{
  const w = C, names = ["orders", "filtered", "joined", "verify", "publish", "done"].map((n) => "live-" + n);
  const whole = w.at("live-done", station("joined"));
  w.visible = (t) => t >= POUR + OPENS && t < BACK + 0.8;
  w.seen = [POUR + 1.5, 51.4];
  w.show(0, "saved-small");
  w.look(0, 0, w.view(720, 337, 1.25));
  w.go(0, 0, [900, 470]);
  w.go(49.35, 0.85, w.at("saved-small", [".top .bt", lang === "en" ? "Run" : "실행"]));
  w.press(50.35);
  const steps = [50.45, 51.55, 52.5, 53.35, 54.15, 54.85];
  steps.forEach((t, i) => w.show(t, names[i], i ? 0.18 : 0.3));
  w.look(50.4, 1.0, w.view(520, whole[1] - 10, 1.85));
  const lines = w.lines("live-done");
  w.trail(lines["orders>filtered"], 51.1, 0.55);
  w.trail(lines["customers>joined"], 51.55, 0.95);
  w.trail(lines["filtered>joined"], 52.0, 0.5);
  w.trail(lines["joined>verify"], 52.95, 0.4);
  w.trail(lines["verify>publish"], 53.75, 0.4);
  const [x, y] = w.at("live-done", station("publish"));
  for (const late of [0, 0.22]) {
    const ripple = draw("circle", { class: "ripple", cx: x, cy: y, fill: "none", stroke: "#1d5a76", "stroke-width": 2.5 }, w.over);
    w.act((t) => {
      const p = part(t, 54.9 + late, 0.9);
      ripple.setAttribute("r", mix(20, 58, out(p)));
      ripple.style.opacity = p > 0 ? 0.75 * (1 - p) : 0;
    });
  }
  w.pop("live-done", "publish", 54.85);
  // The one who works, and the wheel of the bar, move as in the program.
  for (const n of names) {
    const d = w.frames[n].contentDocument;
    const busy = d.querySelector(".n.running .station"), wheel = d.querySelector("#line .mark");
    w.act((t) => {
      if (busy) busy.style.translate = `0 ${-2.2 * Math.sin((t * 2 * Math.PI) / 0.9) ** 2}px`;
      if (wheel) wheel.style.rotate = `${(t * 400) % 360}deg`;
    });
  }
}

/* Back to an earlier snapshot. */
{
  const w = D, second = "#2 ·";
  w.visible = (t) => t >= BACK && t < LOOKS[0] + 0.8;
  w.seen = [BACK + 0.8, 61.2];
  w.show(0, "snapshots");
  const list = w.rect("snapshots", ".resBody");
  w.look(0, 0, w.view(list.x + list.w / 2, list.y + 122, 2.55));
  w.go(0, 0, [620, list.y + 240]);
  const row = [".resBody button", second];
  w.go(57.0, 0.75, w.at("snapshots", row, 0.55, 0.4));
  w.press(57.9);
  w.show(57.93, "snapshots-chosen", 0.05);
  w.go(58.5, 0.75, w.at("snapshots-chosen", "#rb"));
  w.press(59.4);
  w.show(59.45, "snapshots-back", 0.3);
  w.go(59.8, 0.7, [640, list.y + 250]);
  w.ring(59.9, LOOKS[0] + 0.8, "snapshots-back", row, 0, 10, false, 6);
}

/* Python beside its result, a change before and after, the runs day by day. */
{
  let w = E;
  w.visible = (t) => t >= LOOKS[0] && t < LOOKS[1] + 0.8;
  w.seen = [LOOKS[0] + 0.5, LOOKS[1]];
  w.show(0, "python");
  w.look(0, 0, w.view(900, 330, 1.62));
  const run = w.at("python", '[data-f="pyStep:run"]', 0.4);
  w.go(0, 0, [820, 420]);
  w.go(62.3, 0.6, run);
  w.press(63.05);
  w.show(63.15, "python-result", 0.25);
  w.go(63.4, 0.6, [880, 470]);

  w = F;
  w.visible = (t) => t >= LOOKS[1] && t < LOOKS[2] + 0.8;
  w.seen = [0, 0];
  w.show(0, "changes");
  w.look(0, 0, w.view(590, 280, PW / 1180));
  // Down to both flows, with the list of versions beside them.
  w.look(66.0, 1.2, w.view(590, (lang === "en" ? 151 : 104) + PH * 590 / PW, PW / 1180));

  w = G;
  w.visible = (t) => t >= LOOKS[2] && t < END + 0.9;
  w.seen = [0, 0];
  w.show(0, "runs");
  w.look(0, 0, w.view(590, 277, PW / 1180));
  [...w.find("runs", ".days").children].forEach((day, i) => w.act((t) => {
    const p = part(t, LOOKS[2] + 0.5 + i * 0.1, 0.6);
    day.style.opacity = out(p);
    day.style.translate = `0 ${mix(26, 0, out(p))}px`;
  }));
}

/* ---- from chapter to chapter ---- */
const fields = [
  [BREW, "co", "file", "#f1e8e2", "#6e4430", "#fff", "#d8c5b9", "#6e4430"],
  [TASTE, "tr", "chk", "#d9480f", "#fff", "#fff", "#fff", "#d9480f"],
  [POUR, "sv", "load", "#e4f1f7", "#1d5a76", "#fff", "#bbd9e5", "#1d5a76"],
].map(([t0, band, kind, ground, ink, fill, line, glyph], i) => {
  const e = make("div", "field", null, `<div>${sign(band, kind, fill, line, glyph)}<span>${words.stops[i]}</span></div>`);
  worlds[i].box.before(e);
  e.style.background = ground;
  e.style.color = ink;
  return { t0, band, e, icon: $("svg", e), word: $("span", e) };
});
function chapters(t) {
  fields.forEach(({ t0, band, e, icon, word }, i) => {
    const on = t >= t0 && t < t0 + OPENS + 0.7;
    e.style.visibility = on ? "visible" : "hidden";
    if (on) {
      e.style.clipPath = clip(band, mix(0, COVER, into(part(t, t0, 0.6))));
      icon.style.scale = spring(part(t, t0 + 0.32, 0.75));
      icon.style.rotate = mix(-30, 0, out(part(t, t0 + 0.32, 0.7))) + "deg";
      const p = out(part(t, t0 + 0.42, 0.55));
      word.style.clipPath = `inset(-20% ${100 - 104 * p}% -20% -5%)`;
      word.style.translate = `${mix(-46, 0, p)}px 0`;
    }
    const w = worlds[i], p = part(t, t0 + OPENS, 0.62);
    w.box.style.clipPath = p < 1 ? clip(band, mix(0, COVER, into(p))) : "none";
  });
  // The screens which follow push the one before away.
  const push = (w, a, d, side) => {
    const p = cubic(part(t, a, d));
    const [x, y] = side === "x" ? [1, 0] : [0, 1];
    return [w, (1 - p) * x * (PW + 40), (1 - p) * y * (PH + 40), -p * x * (PW + 40), -p * y * (PH + 40)];
  };
  const at = new Map(worlds.map((w) => [w, [0, 0]]));
  [[C, D, BACK, "y"], [D, E, LOOKS[0], "x"], [E, F, LOOKS[1], "x"], [F, G, LOOKS[2], "x"]].forEach(([from, to, a, side]) => {
    const [, x, y, ox, oy] = push(to, a, 0.75, side);
    at.set(to, [x, y]);
    if (t >= a) at.set(from, [ox, oy]);
  });
  for (const [w, [x, y]] of at) w.box.style.translate = `${x}px ${y}px`;
}

/* ---- captions and the way through the chapters ---- */
const captions = CAPTIONS.map(([a, b, en, ko]) => ({
  a, b, e: make("div", "caption", $("#captions"), { en, ko }[lang].replace(/\*(.+?)\*/g, "<em>$1</em>")),
}));
const nav = $("#nav");
const marks = [["co", "file", "#f1e8e2", "#d8c5b9", "#6e4430"], ["tr", "chk", "#fbefe7", "#eccbb7", "#b8440f"], ["sv", "load", "#e6f2f7", "#bbd9e5", "#1d5a76"]];
const stops = words.stops.map((word, i) => {
  const way = i ? $("i", make("div", "way", nav, "<i></i>")) : null;
  const e = make("div", "stop", nav, `${sign(...marks[i])}<span>${word}</span>`);
  return { e, way, icon: $("svg", e), word: $("span", e) };
});
const STOPS = [BREW, TASTE, POUR];
function band(t) {
  for (const { a, b, e } of captions) {
    const p = out(part(t, a, 0.5)), q = both(part(t, b - 0.22, 0.22));
    e.style.visibility = p > 0 && q < 1 ? "visible" : "hidden";
    e.style.opacity = Math.min(1, p * 1.4) * (1 - q);
    e.style.transform = `translateY(${mix(22, 0, p) - 10 * q}px)`;
  }
  const gone = both(part(t, END - 0.1, 0.35));
  stops.forEach(({ way, icon, word }, i) => {
    const here = both(part(t, STOPS[i] + 0.1, 0.5)), later = i < 2 ? both(part(t, STOPS[i + 1] + 0.1, 0.5)) : both(part(t, LOOKS[0], 0.5));
    const shown = both(part(t, BREW - 0.35 + 0.08 * i, 0.4));
    icon.style.opacity = shown * mix(0.38, 1, here);
    icon.style.scale = mix(0.6, 1, shown) * (1 + 0.16 * Math.sin(Math.PI * part(t, STOPS[i] + 0.1, 0.6)));
    word.style.opacity = t < BREW + 0.15 ? 0 : 1;
    word.style.color = `color-mix(in srgb, #d9480f ${100 * here * (1 - later)}%, color-mix(in srgb, #241c17 ${100 * here}%, #a89b92))`;
    if (way) {
      way.parentElement.style.opacity = shown;
      const from = STOPS[i - 1] + 0.6;
      way.style.transform = `scaleX(${t < from ? 0 : mix(0, 1, clamp((t - from) / (STOPS[i] + 0.1 - from)))})`;
    }
  });
  $("#band").style.opacity = 1 - gone;
}

/* ---- the opening and the end ---- */
const front = $("#front");
const LOGO = `<path class="peaks" fill="#f5b08a" d="M17 24.500 26 10.500l6 7 7-12 9 19z"/><path class="cone" fill="#d4470c" d="M8 28h48L41 44.500H23z"/><rect class="cube" x="26" y="47.500" width="12" height="12" rx="2.800" fill="#f5b08a"/>`;
const mark = (id) => {
  const e = draw("svg", { class: "mark", viewBox: "0 0 64 64" }, front);
  e.innerHTML = `<clipPath id="${id}"><path d="M-40-60H104V24.500H-40z"/></clipPath><g clip-path="url(#${id})" class="above"></g>${LOGO}`;
  const above = $(".above", e);
  const rows = [[20, "#d8c5b9"], [31, "#f5b08a"], [41, "#bbd9e5"], [26, "#f5b08a"], [36, "#d8c5b9"], [30, "#bbd9e5"]].map(([x, fill]) =>
    draw("rect", { x: x - 3.4, y: 0, width: 6.8, height: 3.2, rx: 1.6, fill }, above));
  above.append($(".peaks", e));
  return { e, rows, peaks: $(".peaks", e), cone: $(".cone", e), cube: $(".cube", e) };
};
const first = mark("above1"), last = mark("above2");
const name = make("div", "name", front, "Icebrewer"), lastName = make("div", "name", front, "Icebrewer");
const said = make("div", "said", front);
const parts = words.tagline.map(([verb, rest]) => ({ verb: verb && make("span", "verb", said, verb), rest: make("span", "", said, rest) }));
const movers = [];
const command = make("div", "command", front, "<b>$ </b>uv tool install icebrewer");
const address = make("div", "address", front, "github.com/DE-Dobby/Icebrewer");
const box = (e) => {
  const r = e.getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height };
};
// Where things stand: the mark and the name side by side, in the middle.
const wName = box(name).w, S = 0.36, wide = 640 * S * 0.86 + 44 + wName, x0 = (1920 - wide) / 2;
const lock = { x: x0 - 640 * S * 0.09, y: 318, s: S };
name.style.left = lastName.style.left = x0 + wide - wName + "px";
name.style.top = "330px";
said.style.left = (1920 - box(said).w) / 2 + "px";
said.style.top = "590px";
{
  // The three verbs of the sentence become the names of the chapters.
  const verbs = parts.filter((p) => p.verb).map((p) => p.verb);
  verbs.forEach((verb, i) => {
    const from = box(verb), to = box(stops[i].word);
    const a = make("div", "said", front, verb.textContent), b = make("div", "said", front, words.stops[i]);
    for (const e of [a, b]) Object.assign(e.style, { left: 0, top: 0, transformOrigin: "0 50%" });
    movers.push({ verb, a, b, from, to: { ...to, s: 28 / 56 } });
  });
}
const END_S = 0.29, endWide = 640 * END_S * 0.86 + 34 + wName * 0.8, ex = (1920 - endWide) / 2;
const endMark = { x: ex - 640 * END_S * 0.09, y: 262, s: END_S };
Object.assign(lastName.style, { left: ex + endWide - wName * 0.8 + "px", top: 254 + "px", fontSize: 168 * 0.8 + "px" });
command.style.left = (1920 - box(command).w) / 2 + "px"; command.style.top = "550px";
address.style.left = (1920 - box(address).w) / 2 + "px"; address.style.top = "748px";

const place = (m, { x, y, s }) => { m.e.style.transform = `translate(${x}px,${y}px) scale(${s})`; };
const turn = (e, dx, dy, r = 0, s = 1, ox = 32, oy = 53.5) =>
  e.setAttribute("transform", `translate(${dx} ${dy}) rotate(${r} ${ox} ${oy}) translate(${ox * (1 - s)} ${oy * (1 - s)}) scale(${s})`);

function opening(t) {
  const on = t < BREW + 0.7;
  for (const e of [first.e, name, said, ...movers.flatMap((m) => [m.a, m.b])]) e.style.visibility = on ? "visible" : "hidden";
  if (!on) return;
  const go = cubic(part(t, 1.6, 0.8)), leave = both(part(t, BREW - 0.45, 0.4));
  const large = { x: 960 - 320 * 0.92, y: 540 - 330 * 0.92, s: 0.92 };
  place(first, { x: mix(large.x, lock.x, go), y: mix(large.y, lock.y, go) - 26 * leave, s: mix(large.s, lock.s, go) });
  first.e.style.opacity = name.style.opacity = 1 - leave;
  name.style.translate = `0 ${-26 * leave}px`;
  // Rows fall in, ice rises over the brim, a cube comes out below.
  const drop = spring(part(t, -0.25, 0.9));
  turn(first.cone, 0, mix(-6, 0, drop), 3.2 * Math.sin(t * 9) * Math.exp(-2.6 * t), 1, 32, 36);
  first.rows.forEach((e, i) => {
    const p = part(t, 0.02 + i * 0.1, 0.55);
    e.setAttribute("y", mix(-24, 27, p * p));
    e.style.opacity = p > 0 && p < 1 ? 1 : 0;
  });
  const up = spring(part(t, 0.98, 0.95));
  turn(first.peaks, 0, mix(21, 0, up));
  const out1 = part(t, 1.2, 0.85), fall = spring(out1);
  first.cube.style.opacity = out1 > 0 ? 1 : 0;
  turn(first.cube, 0, mix(-11, 0, fall), mix(-50, 12, fall), mix(0.35, 1, out(out1)));
  first.e.insertBefore(first.cube, first.cone);
  const p = out(part(t, 2.1, 0.7));
  name.style.clipPath = `inset(-10% ${100 - 103 * p}% -20% -2%)`;
  name.style.transform = `translateX(${mix(-60, 0, p)}px)`;
  let k = 0;
  const begins = lang === "en" ? [2.6, 3.05, 3.45] : [2.6, 2.6, 3.05, 3.45, 3.45];
  parts.forEach(({ verb, rest }, i) => {
    const q = out(part(t, begins[i], 0.6));
    for (const e of [verb, rest]) {
      if (!e) continue;
      e.style.opacity = Math.min(1, q * 1.3) * (e === rest ? 1 - both(part(t, BREW - 0.62, 0.22)) : 1);
      e.style.transform = `translateY(${mix(30, 0, q)}px)`;
      e.style.color = e === verb ? "#d9480f" : "";
    }
  });
  const m0 = BREW - 0.5;
  movers.forEach(({ verb, a, b, from, to }, i) => {
    const moving = t >= m0;
    if (moving) verb.style.opacity = 0;
    const p = cubic(part(t, m0 + i * 0.05, 0.75)), s = mix(1, to.s, p);
    const x = mix(from.x, to.x, p), y = mix(from.y + from.h / 2, to.y + to.h / 2, p) - 36;
    for (const e of [a, b]) e.style.transform = `translate(${x}px,${y}px) scale(${s})`;
    const same = verb.textContent === words.stops[i], q = same ? 1 : both(part(t, m0 + 0.2, 0.3));
    a.style.opacity = moving && !same ? 1 - q : 0;
    b.style.opacity = moving && part(t, BREW + 0.15, 0.01) < 1 ? q : 0;
    a.style.color = b.style.color = `color-mix(in srgb, #d9480f ${100 * (1 - (i ? p : 0))}%, #a89b92)`;
  });
}

const cubeEnd = [endMark.x + 32 * 10 * END_S - PX, endMark.y + 53.5 * 10 * END_S - PY];
const tint = make("div", "field", $("#panel"));
tint.style.background = "#f5b08a";
function closing(t) {
  const panel = $("#panel");
  // The screen itself becomes the cube of the mark.
  const p = part(t, END, 0.75), q = both(p);
  const shade = part(t, BREW + 0.35, 0.4) * (1 - part(t, END, 0.12));
  panel.style.background = t >= BREW + 0.6 && t < END ? "#fff" : "transparent";
  panel.style.boxShadow = `0 0 0 1.5px rgb(230 219 211 / ${shade}), 0 2px 4px rgb(74 42 20 / ${0.05 * shade}), 0 24px 60px -18px rgb(74 42 20 / ${0.2 * shade})`;
  tint.style.visibility = t >= END ? "visible" : "hidden";
  tint.style.opacity = both(part(t, END + 0.12, 0.45));
  // The size falls by the same share in each moment.
  const small = (12 * 10 * END_S) / 23, s = COVER * (small / COVER) ** q;
  const way = q ** 2;
  panel.style.clipPath = t < END ? "none" : clip("sv", s, mix(PW / 2, cubeEnd[0], way), mix(PH / 2, cubeEnd[1], way));
  panel.style.visibility = p < 1 ? "visible" : "hidden";

  const on = t >= END + 0.5;
  for (const e of [last.e, lastName, command, address]) e.style.visibility = on ? "visible" : "hidden";
  if (!on) return;
  place(last, endMark);
  last.rows.forEach((e) => { e.style.opacity = 0; });
  last.cube.style.opacity = p < 1 ? 0 : 1;
  turn(last.cube, 0, 0, mix(8, 12, out(part(t, END + 0.75, 0.3))));
  const c = spring(part(t, END + 0.6, 0.8));
  turn(last.cone, 0, 0, 0, Math.max(0.001, c), 32, 44.5);
  turn(last.peaks, 0, mix(21, 0, spring(part(t, END + 0.8, 0.85))));
  const n = out(part(t, END + 0.85, 0.6));
  lastName.style.clipPath = `inset(-10% ${100 - 103 * n}% -20% -2%)`;
  lastName.style.transform = `translateX(${mix(-50, 0, n)}px)`;
  [[command, 1.1], [address, 1.35]].forEach(([e, late]) => {
    const r = out(part(t, END + late, 0.6));
    e.style.opacity = Math.min(1, r * 1.3);
    e.style.transform = `translateY(${mix(34, 0, r)}px)`;
  });
}

window.seek = (t) => {
  chapters(t);
  for (const w of worlds) w.draw(t);
  band(t);
  opening(t);
  closing(t);
};
window.film = { length: LENGTH, poster: POSTER, cues: [...CAPTIONS, ...SHOWN].sort((a, b) => a[0] - b[0]) };
seek(Number(new URLSearchParams(location.search).get("t") ?? 0));
window.filmReady = true;
