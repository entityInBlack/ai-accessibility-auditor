// The "All AI model performance" page. Compiled to app/static/models.js:
//   npx -p typescript tsc -p ui
// The compiled file is committed, so the server and Docker need no Node.

(function (): void {
  type Level = "simple" | "medium" | "complex";

  interface Used {
    provider: string;
    model: string;
    configured: boolean;
    resting_seconds: number;
    calls_all: number;
    ok_all: number;
    failures: Record<string, number>;
    average_seconds: number | null;
    fastest_seconds: number | null;
    slowest_seconds: number | null;
    remaining: number | null;
    fixes: number;
    verified: number;
    recent: { at: number; ok: number; failed: number }[];
    limit_note: string;
    limit_basis: string;
    limit_estimate: string | null;
    seen_day: number;
  }

  interface Tested {
    provider: string;
    model: string;
    simple: number | null;
    medium: number | null;
    complex: number | null;
    seconds: number | null;
    recheck?: Level;
    note?: string;
    limit?: string;
  }

  interface Tests {
    updated: string;
    tasks_per_level: number;
    pass_marks: Record<Level, number>;
    models: Tested[];
  }

  interface Model {
    id: string;
    provider: string;
    model: string;
    used?: Used;
    test?: Tested;
  }

  type Kind = "ok" | "bad" | "warn";

  const LEVELS: Level[] = ["simple", "medium", "complex"];
  const BASIS: Record<string, string> = {
    reported: "Reported by the service",
    documented: "Documented by the service",
    estimated: "Estimated from tests",
    unverified: "Not verified yet",
  };
  const SVG = "http://www.w3.org/2000/svg";

  const byId = (id: string): HTMLElement => document.getElementById(id) as HTMLElement;
  const deck = byId("deck");
  const jump = byId("jump") as HTMLSelectElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");

  let tests: Tests | null = null;
  let filter = "all";
  const models: Model[] = []; // in the order of the slides; new ones join at the end
  const slides = new Map<string, HTMLElement>();
  const drawn = new Map<string, string>(); // what each slide shows now

  function el(tag: string, cls = "", text = ""): HTMLElement {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function add<T extends Node>(parent: T, ...children: (Node | null)[]): T {
    for (const child of children) if (child) parent.appendChild(child);
    return parent;
  }

  const plural = (n: number, word: string): string => n + " " + word + (n === 1 ? "" : "s");

  function levelsPassed(test?: Tested): number {
    if (!test || !tests) return 0;
    const marks = tests.pass_marks;
    return LEVELS.filter((l) => (test[l] ?? -1) >= marks[l] && test.recheck !== l).length;
  }

  // what the fixed test tasks have settled about a model
  function verdict(test?: Tested): { text: string; kind: Kind } {
    const open = { text: "Still need to be verified", kind: "warn" as Kind };
    if (!test || !tests) return open;
    for (const level of LEVELS) {
      const score = test[level];
      if (score === null || test.recheck === level) return open;
      if (score < tests.pass_marks[level]) return { text: "Failed the " + level + " level", kind: "bad" };
    }
    return { text: "Passed all 3 levels", kind: "ok" };
  }

  const toVerify = (m: Model): boolean =>
    verdict(m.test).kind === "warn" || !m.used || !m.used.calls_all || m.used.limit_basis === "unverified";

  const inApp = (m: Model): boolean => !!m.used && m.used.configured;

  function ring(label: string, share: number | null, middle: string, under: string, colour: string): HTMLElement {
    const figure = el("figure", "ring" + (share === null ? " none" : ""));
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 120 120");
    svg.setAttribute("aria-hidden", "true");
    for (const part of ["track", "value"]) {
      const circle = document.createElementNS(SVG, "circle");
      circle.setAttribute("cx", "60");
      circle.setAttribute("cy", "60");
      circle.setAttribute("r", "52");
      circle.setAttribute("class", part);
      if (part === "value") {
        circle.setAttribute("pathLength", "100");
        circle.style.strokeDasharray = 100 * (share || 0) + " 100";
        circle.style.stroke = colour;
        if (!share) circle.style.display = "none";
      }
      svg.appendChild(circle);
    }
    const dial = add(el("div", "dial"), svg, el("strong", "", middle));
    return add(figure, dial, add(el("figcaption"), el("b", "", label), el("span", "", under)));
  }

  function rings(m: Model): HTMLElement {
    const used = m.used;
    const calls = used ? used.calls_all : 0;
    const fixes = used ? used.fixes : 0;
    const passed = levelsPassed(m.test);
    const percent = (a: number, b: number): string => Math.round((100 * a) / b) + "%";
    return add(
      el("div", "rings"),
      ring("Calls answered", calls ? used!.ok_all / calls : null,
        calls ? percent(used!.ok_all, calls) : "–",
        calls ? used!.ok_all + " of " + plural(calls, "call") : "Still unverified", "var(--brand)"),
      ring("Fixes verified", fixes ? used!.verified / fixes : null,
        fixes ? percent(used!.verified, fixes) : "–",
        fixes ? used!.verified + " of " + plural(fixes, "fix").replace("fixs", "fixes") : "Still unverified",
        "var(--seg-ok)"),
      ring("Test levels passed", m.test ? passed / 3 : null, m.test ? passed + "/3" : "–",
        m.test ? verdict(m.test).text : "Still unverified", "var(--brand3)")
    );
  }

  function section(title: string, ...children: (Node | null)[]): HTMLElement {
    return add(el("section", "part"), el("h3", "", title), ...children);
  }

  function levels(m: Model): HTMLElement {
    const list = el("ul", "levels");
    const of = tests ? tests.tasks_per_level : 5;
    for (const level of LEVELS) {
      const score = m.test ? m.test[level] : null;
      const mark = tests ? tests.pass_marks[level] : 0;
      const boxes = el("span", "boxes");
      boxes.setAttribute("aria-hidden", "true");
      for (let i = 0; i < of; i++) {
        boxes.appendChild(el("i", score !== null && i < score ? (score < mark ? "low" : "on") : ""));
      }
      const text = score === null
        ? "Not tested"
        : score + " of " + of + (m.test!.recheck === level ? " (re-run needed)" : "");
      add(list, add(el("li"), el("b", "", level[0].toUpperCase() + level.slice(1)), boxes, el("span", "", text)));
    }
    const marks = tests
      ? "To pass: " + LEVELS.map((l) => l + " " + tests!.pass_marks[l]).join(", ") + " of " + of + "."
      : "";
    const speed = m.test && m.test.seconds !== null ? " Typical answer in the test: " + m.test.seconds + " s." : "";
    return section("Test tasks", list, el("p", "small", marks + speed));
  }

  function facts(pairs: [string, string][]): HTMLElement {
    const list = el("dl", "facts");
    for (const [name, value] of pairs) add(list, add(el("div"), el("dt", "", name), el("dd", "", value)));
    return list;
  }

  function appUse(m: Model): HTMLElement {
    const used = m.used;
    if (!used || !used.calls_all) {
      return section("In this app", el("p", "small", "No call from this app yet. Still unverified."));
    }
    const seconds = (value: number | null): string => (value === null ? "–" : value + " s");
    const failed = used.calls_all - used.ok_all;
    const why = el("ul", "why");
    for (const [reason, count] of Object.entries(used.failures).sort((a, b) => b[1] - a[1])) {
      const bar = el("span", "meter");
      bar.setAttribute("aria-hidden", "true");
      const fill = el("span");
      fill.style.width = (100 * count) / used.calls_all + "%";
      bar.appendChild(fill);
      add(why, add(el("li"), el("span", "", reason[0].toUpperCase() + reason.slice(1)), bar, el("b", "", String(count))));
    }
    return section(
      "In this app, last 30 days",
      facts([
        ["Average", seconds(used.average_seconds)],
        ["Fastest", seconds(used.fastest_seconds)],
        ["Slowest", seconds(used.slowest_seconds)],
      ]),
      failed ? el("p", "small", plural(failed, "call") + " got no answer:") : null,
      failed ? why : null
    );
  }

  function limit(m: Model): HTMLElement {
    const used = m.used;
    const written = m.test && m.test.limit;
    const known = used && used.limit_basis !== "unverified";
    const basis = known ? used!.limit_basis : written ? "documented" : "unverified";
    const note = known ? used!.limit_note : written || "Still unverified";
    const extra: string[] = [];
    if (used && used.limit_estimate) extra.push("Seen in tests: " + used.limit_estimate + ".");
    if (used && used.remaining !== null) extra.push(used.remaining + " left today.");
    if (used && used.resting_seconds) extra.push("Resting after a refusal for " + used.resting_seconds + " s.");
    return section(
      "Limit",
      add(el("p", "limit"), el("strong", "", note), el("span", "tag " + (basis === "unverified" ? "warn" : ""), BASIS[basis])),
      extra.length ? el("p", "small", extra.join(" ")) : null
    );
  }

  function recent(m: Model): HTMLElement | null {
    const runs = m.used ? m.used.recent : [];
    if (!runs.length) return null;
    const most = Math.max(...runs.map((r) => r.ok + r.failed));
    const chart = el("ol", "runs");
    for (const run of runs) {
      const bar = el("span", "col");
      bar.setAttribute("aria-hidden", "true");
      for (const [cls, n] of [["no", run.failed], ["yes", run.ok]] as [string, number][]) {
        const part = el("i", cls);
        part.style.height = (100 * n) / most + "%";
        bar.appendChild(part);
      }
      const when = new Date(run.at * 1000).toLocaleString();
      const item = add(el("li"), bar, el("span", "n", String(run.ok)), el("span", "sr", when + ": " + run.ok + " answered, " + run.failed + " failed"));
      item.title = when + ": " + run.ok + " answered, " + run.failed + " failed";
      chart.appendChild(item);
    }
    const key = add(el("p", "key"), el("span", "yes", "Answered"), el("span", "no", "Failed"), el("span", "", "Oldest to newest"));
    return section("Last " + plural(runs.length, "audit") + " that asked it", chart, key);
  }

  function draw(m: Model): void {
    const signature = JSON.stringify([m.used, m.test, tests && tests.updated]);
    if (drawn.get(m.id) === signature) return;
    drawn.set(m.id, signature);

    let slide = slides.get(m.id);
    if (!slide) {
      slide = el("article", "slide");
      slide.setAttribute("aria-label", m.provider + " " + m.model);
      slides.set(m.id, slide);
      deck.appendChild(slide);
    }
    const result = verdict(m.test);
    const head = add(
      el("div", "s-head"),
      el("p", "prov", m.provider),
      el("h2", "", m.model),
      add(
        el("p", "tags"),
        el("span", "tag " + (inApp(m) ? "brand" : ""), inApp(m) ? "Used by this app" : m.used ? "Not in use now" : "Tested only"),
        el("span", "tag " + result.kind, result.text)
      )
    );
    const note = m.test && m.test.note ? el("p", "small", m.test.note) : null;
    const card = add(
      el("div", "card"),
      head,
      note,
      rings(m),
      add(el("div", "parts"), levels(m), appUse(m), limit(m), recent(m))
    );
    slide.replaceChildren(card);
  }

  const visible = (): Model[] =>
    models.filter((m) => (filter === "app" ? inApp(m) : filter === "verify" ? toVerify(m) : true));

  // the slide nearest the left edge of the deck
  function position(): number {
    const list = visible();
    let best = 0;
    let gap = Infinity;
    list.forEach((m, i) => {
      const away = Math.abs(slides.get(m.id)!.offsetLeft - deck.scrollLeft);
      if (away < gap) {
        gap = away;
        best = i;
      }
    });
    return best;
  }

  function mark(index: number): void {
    const list = visible();
    byId("pos").textContent = list.length ? index + 1 + " of " + list.length : "0 of 0";
    (byId("prev") as HTMLButtonElement).disabled = index <= 0;
    (byId("next") as HTMLButtonElement).disabled = index >= list.length - 1;
    if (list[index]) jump.value = list[index].id;
  }

  let target: number | null = null; // the slide a button is moving to

  function go(index: number, smooth = true): void {
    const list = visible();
    const i = Math.max(0, Math.min(list.length - 1, index));
    if (!list[i]) return mark(0);
    target = smooth ? i : null;
    deck.scrollTo({ left: slides.get(list[i].id)!.offsetLeft, behavior: smooth && !calm.matches ? "smooth" : "auto" });
    mark(i);
  }

  const step = (by: number): void => go((target === null ? position() : target) + by);

  function showList(keep?: string): void {
    const list = visible();
    for (const m of models) slides.get(m.id)!.hidden = !list.includes(m);
    jump.replaceChildren(...list.map((m) => new Option(m.provider + " · " + m.model, m.id)));
    byId("empty").hidden = !!list.length;
    go(Math.max(0, list.findIndex((m) => m.id === keep)), false);
  }

  function totals(used: Used[]): void {
    const sum = (pick: (u: Used) => number): number => used.reduce((n, u) => n + pick(u), 0);
    const calls = sum((u) => u.calls_all);
    const fixes = sum((u) => u.fixes);
    byId("tModels").textContent = String(models.length);
    byId("tPassed").textContent = String(models.filter((m) => verdict(m.test).kind === "ok").length);
    byId("tCalls").textContent = calls ? sum((u) => u.ok_all) + " of " + calls : "None yet";
    byId("tFixes").textContent = fixes ? sum((u) => u.verified) + " of " + fixes : "None yet";
  }

  function update(used: Used[]): void {
    const current = visible()[position()];
    const before = models.length;
    const all = new Map<string, Model>();
    const entry = (provider: string, model: string): Model => {
      const id = provider + " · " + model;
      let m = all.get(id);
      if (!m) all.set(id, (m = { id, provider, model }));
      return m;
    };
    for (const u of used) entry(u.provider, u.model).used = u;
    for (const t of tests ? tests.models : []) entry(t.provider, t.model).test = t;

    // first time: the app's own models, busiest first, then the rest by test result
    const rank = (m: Model): number =>
      (inApp(m) ? 1e9 : 0) + (m.used ? m.used.calls_all * 100 : 0) + levelsPassed(m.test) * 10;
    for (const m of [...all.values()].sort((a, b) => rank(b) - rank(a))) {
      const known = models.find((k) => k.id === m.id);
      if (known) Object.assign(known, { used: m.used, test: m.test });
      else models.push(m);
    }
    models.forEach(draw);
    totals(used);
    if (models.length !== before) showList(current && current.id);
    else mark(position());
  }

  let loading = false;

  async function load(): Promise<void> {
    if (loading) return;
    loading = true;
    try {
      if (!tests) {
        const res = await fetch("/model_tests.json");
        if (!res.ok) throw new Error(String(res.status));
        tests = (await res.json()) as Tests;
        byId("tested").textContent = "Test tasks last run " + tests.updated + ".";
      }
      const res = await fetch("/usage", { cache: "no-store" });
      if (!res.ok) throw new Error(String(res.status));
      update(((await res.json()) as { models: Used[] }).models);
      byId("status").textContent = "";
    } catch {
      byId("status").textContent = "Could not load the model numbers. Trying again.";
    } finally {
      loading = false;
    }
  }

  byId("prev").addEventListener("click", () => step(-1));
  byId("next").addEventListener("click", () => step(1));
  jump.addEventListener("change", () => go(visible().findIndex((m) => m.id === jump.value), false));

  deck.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    step(e.key === "ArrowRight" ? 1 : -1);
  });

  let settle: number | undefined;
  deck.addEventListener("scroll", () => {
    window.clearTimeout(settle);
    settle = window.setTimeout(() => {
      target = null;
      mark(position());
    }, 120);
  });

  // a mouse can swipe too; touch screens scroll the deck by themselves
  let pressed: number | null = null;
  deck.addEventListener("pointerdown", (e) => {
    pressed = e.pointerType === "mouse" && e.button === 0 ? e.clientX : null;
  });
  window.addEventListener("pointerup", (e) => {
    if (pressed === null) return;
    const moved = e.clientX - pressed;
    pressed = null;
    if (Math.abs(moved) < 60) return;
    window.getSelection()?.removeAllRanges();
    step(moved < 0 ? 1 : -1);
  });

  byId("filters").addEventListener("click", (e) => {
    const button = (e.target as HTMLElement).closest("button");
    if (!button) return;
    const current = visible()[position()];
    filter = String(button.dataset.filter);
    for (const b of byId("filters").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === button));
    }
    showList(current && current.id);
  });

  window.addEventListener("resize", () => go(position(), false));

  const root = document.documentElement;
  byId("themeBtn").addEventListener("click", () => {
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try {
      localStorage.setItem("ap-theme", root.dataset.theme);
    } catch {
      // the choice is then kept for this visit only
    }
  });

  void load();
  window.setInterval(() => void load(), 5000);
})();
