// The "AI models" part of the page. Compiled to app/static/usage.js:
//   npx -p typescript tsc -p ui
// The compiled file is committed, so the server and Docker need no Node.

interface ModelRow {
  provider: string;
  model: string;
  configured: boolean;
  resting_seconds: number;
  calls_day: number;
  calls_week: number;
  ok_day: number;
  failed_day: number;
  average_seconds: number | null;
  limit: number | null;
  remaining: number | null;
  limit_source: string | null;
  last_answered_by: string | null;
}

interface Switch {
  at: number;
  from: string;
  to: string;
  reason: string;
}

interface Call {
  at: number;
  provider: string;
  model: string;
  outcome: string;
  status: number;
  seconds: number;
  answered_by: string | null;
}

interface Usage {
  storage: string;
  current: { at: number; provider: string; model: string; answered_by: string | null } | null;
  models: ModelRow[];
  switches: Switch[];
  log: Call[];
}

(function (): void {
  const byId = (id: string): HTMLElement => document.getElementById(id) as HTMLElement;

  const clock = (at: number): string => new Date(at * 1000).toLocaleString();

  function cell(row: HTMLTableRowElement, text: string, header = false): HTMLTableCellElement {
    const c = document.createElement(header ? "th" : "td");
    c.textContent = text;
    if (header) c.scope = "row";
    row.append(c);
    return c;
  }

  // the name a router such as kilo-auto really used, when it says
  const realName = (model: string, answeredBy: string | null): string =>
    answeredBy && answeredBy !== model ? " (answered by " + answeredBy + ")" : "";

  function limitText(m: ModelRow): string {
    if (m.remaining === null) {
      if (m.limit === null) return "unknown";
      return "unknown: the last call hit a limit (" + m.limit + " a day, " + m.limit_source + ")";
    }
    const all = m.limit === null ? "?" : String(m.limit);
    return m.remaining + " of " + all + " left (" + m.limit_source + ")";
  }

  function stateText(m: ModelRow): string {
    if (!m.configured) return "not configured now";
    return m.resting_seconds > 0 ? "resting " + m.resting_seconds + " s" : "ready";
  }

  function fill(id: string, rows: HTMLElement[], empty: string, columns = 0): void {
    const box = byId(id);
    box.textContent = "";
    if (!rows.length) {
      const none = document.createElement(columns ? "tr" : "li");
      if (columns) {
        const c = document.createElement("td");
        c.colSpan = columns;
        c.textContent = empty;
        none.append(c);
      } else {
        none.textContent = empty;
      }
      box.append(none);
      return;
    }
    box.append(...rows);
  }

  function show(u: Usage): void {
    byId("usageNote").textContent =
      "Counts calls made by this app only. History: " +
      (u.storage === "database" ? "saved in a database." : u.storage + ", lost on restart.");
    byId("usageNow").textContent = u.current
      ? "Last answer from: " + u.current.provider + " · " + u.current.model +
        realName(u.current.model, u.current.answered_by) + " at " + clock(u.current.at)
      : "No model has answered yet.";

    fill("usageRows", u.models.map((m) => {
      const row = document.createElement("tr");
      cell(row, m.provider + " · " + m.model + realName(m.model, m.last_answered_by), true);
      cell(row, m.calls_day + " (" + m.ok_day + " ok, " + m.failed_day + " failed)");
      cell(row, String(m.calls_week));
      cell(row, m.average_seconds === null ? "–" : m.average_seconds + " s");
      cell(row, limitText(m));
      cell(row, stateText(m));
      return row;
    }), "No models are configured.", 6);

    fill("usageSwitches", u.switches.map((s) => {
      const item = document.createElement("li");
      item.textContent = clock(s.at) + ": " + s.from + " → " + s.to + " (" + s.reason + ")";
      return item;
    }), "No switch so far.");

    fill("usageLog", u.log.map((c) => {
      const row = document.createElement("tr");
      cell(row, clock(c.at), true);
      cell(row, c.provider + " · " + c.model + realName(c.model, c.answered_by));
      cell(row, c.seconds + " s");
      cell(row, c.outcome + (c.status ? " (" + c.status + ")" : ""));
      return row;
    }), "No calls yet.", 4);
  }

  async function load(): Promise<void> {
    try {
      const res = await fetch("/usage", { cache: "no-store" });
      if (!res.ok) throw new Error(String(res.status));
      show((await res.json()) as Usage);
    } catch {
      byId("usageNote").textContent = "Could not load the model usage.";
    }
  }

  // refresh every few seconds while a scan runs (the scan button is disabled then)
  const scanButton = byId("scanBtn") as HTMLButtonElement;
  let timer: number | undefined;
  new MutationObserver(() => {
    window.clearInterval(timer);
    if (scanButton.disabled) timer = window.setInterval(() => void load(), 3000);
    else void load();
  }).observe(scanButton, { attributes: true, attributeFilter: ["disabled"] });

  byId("usageRefresh").addEventListener("click", () => void load());
  void load();
})();
