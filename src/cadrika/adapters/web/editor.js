// The page shows and asks. How a short is drawn is known to the engine alone, so what is seen
// on a pause is a frame made by the same program as the film.

const $ = (id) => document.getElementById(id);
const film = $("film"), picture = $("frame"), time = $("time"), told = $("told");
const COLORS = {
  color: [
    "#ffffff", "#f3ead8", "#ffe9a8", "#ffd9cc", "#ffd3e6", "#e2d6ff",
    "#cfe6ff", "#c9f5ee", "#d5f5cf", "#c9ced3", "#5b6168", "#101214",
  ],
  accent: [
    "#ffd21f", "#d6b06a", "#ff9d2e", "#ff8f7a", "#ff4d4d", "#ff5fa8",
    "#b58cff", "#5aa9ff", "#3fe0d0", "#4fd97b", "#c8f03c", "#ffffff",
  ],
};
const PLAY = '<svg viewBox="0 0 14 14"><path d="M2 1l11 6-11 6z"/></svg>';
const PAUSE = '<svg viewBox="0 0 14 14"><path d="M2 1h4v12H2zM8 1h4v12H8z"/></svg>';

let label = {}, shorts = [], revision = null, now = null, at = 0, held = false, shown = null;
const first = new Map(); // each short as it was when the window was opened
let saving = 0;

const say = (text, ...parts) => parts.reduce((all, part) => all.replace("{}", part), text);

async function ask(path, body) {
  const answer = await fetch(path, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (answer.ok) return answer;
  const error = await answer.json();
  throw Object.assign(new Error(error.message), error);
}

let kept = 0; // A refusal stays long enough to be read.

function tell(text, wrong = false) {
  if (!wrong && performance.now() < kept) return;
  kept = wrong ? performance.now() + 5000 : 0;
  told.textContent = text;
  told.classList.toggle("wrong", wrong);
}

// --- two frames on the way at most, and always the last one that was asked for -----------------

let drawing = 0, wanted = null, count = 0, drawn = 0;

function draw(moving = false) {
  if (!now || !film.paused) return;
  const look = held ? first.get(now.sheet) : now;
  const retouch = look.windows.map((one) => one.retouch);
  wanted = { sheet: now.sheet, at, ...look.look, retouch, small: moving };
  if (drawing < 2) next();
}

async function next() {
  drawing += 1;
  while (wanted) {
    const asked = wanted, number = ++count;
    wanted = null;
    // Another short, another place, a film that plays or a later frame: this one is late.
    const late = () => now?.sheet !== asked.sheet || at !== asked.at || !film.paused || number < drawn;
    try {
      const url = URL.createObjectURL(await (await ask("/frame", asked)).blob());
      const made = new Image();
      made.src = url;
      await made.decode();
      if (late()) {
        URL.revokeObjectURL(url);
        continue;
      }
      drawn = number;
      picture.src = url;
      picture.hidden = false;
      if (shown) URL.revokeObjectURL(shown);
      shown = url;
      faces(made);
      news();
    } catch (error) {
      if (!wanted && !late()) tell(wrong(error), true);
    }
  }
  drawing -= 1;
}

function wrong(error) {
  if (error.code === "does_not_fit") {
    const item = error.details[0] ?? {};
    return say(label.does_not_fit, item.hook ?? item.screen ?? error.message);
  }
  return error instanceof TypeError ? label.lost : error.message;
}

function faces(made) {
  now.windows.forEach(({ place }, number) => {
    const canvas = document.querySelectorAll("#people canvas")[number];
    if (!canvas) return;
    const scale = made.naturalWidth / now.canvas.width;
    canvas.width = 208;
    canvas.height = Math.round((208 * place.height) / place.width);
    canvas.getContext("2d").drawImage(
      made, place.x * scale, place.y * scale, place.width * scale, place.height * scale,
      0, 0, canvas.width, canvas.height,
    );
  });
}

// --- changes: one when a hand lets go, and not one for every step ------------------------------

async function save(tool, args, undo) {
  saving += 1;
  try {
    const answer = await (await ask("/edit", { tool, sheet: now.sheet, arguments: args })).json();
    revision = answer.revision ?? revision;
  } catch (error) {
    undo();
    tell(wrong(error), true);
    draw();
  } finally {
    saving -= 1;
    if (!saving) refresh();
  }
}

function slider(input, get, set, tool, args) {
  let before = null;
  input.addEventListener("input", () => {
    before ??= get();
    if (!film.paused) film.pause();
    set(Number(input.value));
    input.nextElementSibling.value = input.value;
    draw(true);
  });
  input.addEventListener("change", () => {
    const old = before, value = get();
    before = null;
    draw();
    if (old === null || old === value) return;
    const sheet = now;
    save(tool, args(value), () => {
      if (now === sheet) { set(old); show(); }
    });
  });
}

document.querySelectorAll(".looks input[name]").forEach((input) => {
  const name = input.name;
  slider(input, () => now.look[name], (value) => { now.look[name] = value; },
    "shorts.style", (value) => ({ [name]: value }));
});

document.querySelectorAll(".colors").forEach((row) => {
  const name = row.dataset.color, place = document.createElement("div");
  const pick = (value) => {
    const old = now.look[name], sheet = now;
    if (old === value) return;
    now.look[name] = value;
    show();
    draw();
    save("shorts.style", { [name]: value }, () => {
      if (now === sheet) { now.look[name] = old; show(); }
    });
  };
  for (const color of COLORS[name]) {
    const dot = document.createElement("button");
    dot.style.setProperty("--dot", color);
    dot.dataset.value = color;
    dot.ariaLabel = color;
    dot.onclick = () => pick(color);
    place.append(dot);
  }
  const other = document.createElement("input");
  other.type = "color";
  other.oninput = () => {
    const saved = now.look[name];
    now.look[name] = other.value;
    draw(true);
    now.look[name] = saved;
  };
  other.onchange = () => pick(other.value);
  const own = document.createElement("label"), name_ = document.createElement("span");
  name_.dataset.label = "other_color";
  own.className = "own";
  own.append(other, name_);
  row.append(place, own);
});

// --- what is on the page ------------------------------------------------------------------------

function written(text) {
  const made = document.createDocumentFragment();
  text.split(/\*([^*]+)\*/).forEach((part, number) => {
    if (number % 2) {
      const em = document.createElement("em");
      em.textContent = part;
      made.append(em);
    } else made.append(part);
  });
  return made;
}

const clock = (frame) => {
  const seconds = Math.floor((frame * now.rate[1]) / now.rate[0]);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
};

function titled(button, short) {
  const cover = document.createElement("img"), told_ = document.createElement("span");
  const name = document.createElement("b"), small = document.createElement("small");
  cover.alt = "";
  cover.className = "cover";
  told_.className = "name";
  if (covers.has(short.sheet)) cover.src = covers.get(short.sheet);
  name.textContent = short.hook.join(" ").replaceAll("*", "");
  small.textContent = `${Math.round(short.seconds)} ${label.seconds}`;
  if (short.approved) {
    const yes = document.createElement("i");
    yes.textContent = label.approved;
    small.append(yes);
  }
  told_.append(name, small);
  button.replaceChildren(cover, told_);
  return button;
}

function list() {
  const place = shorts.findIndex((short) => short.sheet === now?.sheet);
  $("previous").disabled = place < 1;
  $("following").disabled = place < 0 || place === shorts.length - 1;
  if (now) titled($("which"), now);
  else $("which").textContent = label.empty;
  // A list that is open is left alone: a button must not go away under a hand.
  if ($("shorts").matches(":popover-open")) return;
  $("shorts").replaceChildren(...shorts.map((short) => {
    const button = titled(document.createElement("button"), short);
    button.classList.toggle("on", short === now);
    button.ariaCurrent = short === now;
    button.onclick = () => { $("shorts").hidePopover(); open(short.sheet); };
    return button;
  }));
}

const beside = (step) => () => {
  const other = shorts[shorts.findIndex((short) => short.sheet === now?.sheet) + step];
  if (other) open(other.sheet);
};
$("previous").onclick = beside(-1);
$("following").onclick = beside(1);

// A small frame of each short, one after another: the first look at a place takes a while.
const covers = new Map();
async function cover() {
  for (const { sheet, screens } of [...shorts]) {
    const start = screens.find((screen) => screen.from !== null);
    const at_ = start ? Math.floor((start.from + start.to) / 2) : 0;
    try {
      const made = await ask("/frame", { sheet, at: at_, small: true });
      covers.set(sheet, URL.createObjectURL(await made.blob()));
      list();
    } catch { /* The name of the short is enough. */ }
  }
}

function people() {
  const rows = now.windows.map((one, number) => {
    const row = document.createElement("label"), canvas = document.createElement("canvas");
    const input = document.createElement("input"), number_ = document.createElement("output");
    Object.assign(input, { type: "range", min: 0, max: 100, value: one.retouch });
    input.ariaLabel = say(label.window, number + 1);
    number_.value = one.retouch;
    row.append(canvas, input, number_);
    const window_ = () => now.windows[number];
    slider(input, () => window_().retouch, (value) => { window_().retouch = value; },
      "scene.retouch", (value) => ({ window: number + 1, strength: value }));
    return row;
  });
  $("people").replaceChildren($("people").firstElementChild, ...rows);
  $("people").hidden = !rows.length;
}

function show() {
  document.documentElement.style.setProperty("--film-accent", now.look.accent);
  document.querySelectorAll(".looks input[name]").forEach((input) => {
    input.value = now.look[input.name];
    input.nextElementSibling.value = now.look[input.name];
  });
  document.querySelectorAll("#people input").forEach((input, number) => {
    input.value = now.windows[number].retouch;
    input.nextElementSibling.value = input.value;
  });
  document.querySelectorAll(".colors").forEach((row) => {
    const value = now.look[row.dataset.color];
    row.querySelectorAll("button").forEach((dot) => dot.classList.toggle("on", dot.dataset.value === value));
    row.querySelector("input").value = value;
  });
}

function text() {
  $("hook").replaceChildren(written(now.hook.join("\n")));
  $("screens").replaceChildren(...now.screens.filter((screen) => screen.from !== null).map((screen) => {
    const row = document.createElement("li"), button = document.createElement("button");
    const when = document.createElement("time"), words = document.createElement("span");
    when.textContent = clock(screen.from);
    words.append(written(screen.text));
    button.append(when, words);
    button.dataset.from = screen.from;
    button.dataset.to = screen.to;
    // Into the middle, where nothing is about to change.
    button.onclick = () => go(Math.floor((screen.from + screen.to) / 2));
    row.append(button);
    return row;
  }));
}

function mark() {
  time.value = at;
  $("clock").value = `${clock(at)} / ${clock(now.frames)}`;
  for (const button of document.querySelectorAll("#screens button")) {
    const here = button.dataset.from <= at && at < button.dataset.to;
    if (here && !button.classList.contains("on")) button.scrollIntoView({ block: "nearest" });
    button.classList.toggle("on", here);
  }
}

function news() {
  const { building, waiting, failed } = now.draft;
  if (failed) tell(say(label.failed, failed), true);
  else if (building !== undefined) tell(say(label.building, building));
  else if (waiting) tell(label.waiting);
  else if (!now.film) tell(label.no_film);
  else tell(now.draft_is_now ? "" : label.old_film);
}

// --- where it is, and playing -------------------------------------------------------------------

const rate = () => now.rate[0] / now.rate[1];

function go(frame) {
  film.pause();
  at = Math.max(0, Math.min(now.frames - 1, frame));
  // The film is there at once, the exact frame a moment later.
  picture.hidden = now.film !== null;
  film.currentTime = (at + 0.5) / rate();
  mark();
  draw();
}

time.addEventListener("input", () => go(Number(time.value)));
$("play").onclick = () => (film.paused ? film.play() : film.pause());
film.onplay = () => { picture.hidden = true; $("play").innerHTML = PAUSE; $("play").ariaLabel = label.pause; follow(); };
film.onpause = () => { $("play").innerHTML = PLAY; $("play").ariaLabel = label.play; if (now) draw(); };
function follow() {
  if (film.paused || !now) return;
  at = Math.min(now.frames - 1, Math.floor(film.currentTime * rate()));
  mark();
  requestAnimationFrame(follow);
}

const hold = (on) => { if (held !== on) { held = on; film.pause(); draw(); } };
$("before").addEventListener("pointerdown", (event) => { event.target.setPointerCapture(event.pointerId); hold(true); });
for (const end of ["pointerup", "pointercancel", "blur"]) $("before").addEventListener(end, () => hold(false));
$("before").addEventListener("keydown", (event) => { if (event.key === " " || event.key === "Enter") hold(true); });
$("before").addEventListener("keyup", () => hold(false));

addEventListener("keydown", (event) => {
  if (!now || event.target.closest("input, button, [contenteditable]")) return;
  const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  if (event.key === " ") $("play").click();
  else if (step) go(at + step * (event.shiftKey ? Math.round(rate()) : 1));
  else return;
  event.preventDefault();
});

// --- opening and keeping up ---------------------------------------------------------------------

function put(source) {
  if (film.dataset.name === source) return;
  const playing = !film.paused;
  film.dataset.name = source;
  film.src = `/film/${now.sheet}?${encodeURIComponent(source)}`;
  film.currentTime = (at + 0.5) / rate();
  if (playing) film.play();
}

function open(sheet) {
  film.pause();
  now = shorts.find((short) => short.sheet === sheet);
  at = 0;
  time.max = now.frames - 1;
  if (now.film) put(now.film);
  else { film.removeAttribute("src"); film.dataset.name = ""; }
  people();
  show();
  text();
  list();
  news();
  build();
  const start = now.screens.find((screen) => screen.from !== null);
  go(start ? Math.floor((start.from + start.to) / 2) : 0);
}

// Changed by somebody else, or never built: a change of ours asks for its film itself.
function build() {
  if (!now.draft_is_now && !Object.keys(now.draft).length) ask("/build", { sheet: now.sheet }).catch(() => {});
}

let asking = false;
async function refresh() {
  if (asking || saving || document.querySelector("input:active")) return;
  asking = true;
  try {
    const state = await (await ask("/state")).json();
    if (saving || document.querySelector("input:active")) return;
    const other = state.revision !== revision;
    revision = state.revision;
    shorts = state.shorts;
    document.title = `${state.project} · ${label.title}`;
    for (const short of shorts) if (!first.has(short.sheet)) first.set(short.sheet, structuredClone(short));
    const same = shorts.find((short) => short.sheet === now?.sheet);
    if (!same) {
      now = null;
      if (shorts.length) open(shorts[0].sheet);
      else list();
      return;
    }
    now = same;
    if (now.film) put(now.film);
    if (other) { show(); text(); mark(); draw(); }
    list();
    news();
    build();
  } catch (error) {
    tell(wrong(error), true);
  } finally {
    asking = false;
  }
}

label = await (await ask("/labels")).json();
document.documentElement.lang = label.language ?? "en";
for (const place of document.querySelectorAll("[data-label]")) place.textContent = label[place.dataset.label];
for (const place of document.querySelectorAll("[data-hint]")) place.title = label[place.dataset.hint];
$("shorts").ariaLabel = label.title;
$("play").innerHTML = PLAY;
$("play").ariaLabel = label.play;
time.ariaLabel = label.title;
await refresh();
cover();
setInterval(refresh, 1500);
