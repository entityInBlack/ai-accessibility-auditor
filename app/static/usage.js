"use strict";
// The live "AI model" box on the page. Compiled to app/static/usage.js:
//   npx -p typescript tsc -p ui
// The compiled file is committed, so the server and Docker need no Node.
(function () {
    const byId = (id) => document.getElementById(id);
    let scanning = false;
    let startedAt = null; // server clock, when this task began
    let before = null; // calls per model at that moment
    let loading = false;
    let runs = [];
    let last = 1; // tests shown in the history; 0 means all
    let drawn = ""; // what the history shows, so polling does not redraw it
    let clickedAt = 0; // this browser's clock, when this task began
    let took = 0; // how long the finished task ran, in ms
    let named = false; // this task's first model has been shown
    let pausedAt = 0; // this browser's clock, while the task is paused
    const key = (m) => m.provider + " · " + m.model;
    // with the name a router such as kilo-auto really used, when it says
    const fullName = (m) => key(m) + (m.answered_by && m.answered_by !== m.model ? " (answered by " + m.answered_by + ")" : "");
    // announced by screen readers, so only write it when it changes
    function say(id, text) {
        const node = byId(id);
        if (node.textContent !== text)
            node.textContent = text;
    }
    // calls this model got since the task began
    const made = (m) => Math.max(0, m.calls_week - ((before && before.get(key(m))) || 0));
    // the task's own clock: it runs while the scan does, then stays
    function showTime() {
        const s = Math.floor((scanning ? (pausedAt || Date.now()) - clickedAt : took) / 1000);
        say("mTime", Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") +
            (!scanning ? " in total" : pausedAt ? " · paused" : " so far"));
    }
    // the task's calls and time, with the limit and speed of the model shown
    function showStats(u, model) {
        byId("modelStats").hidden = !scanning && startedAt === null;
        if (byId("modelStats").hidden)
            return;
        showTime();
        const total = u ? u.models.reduce((n, m) => n + made(m), 0) : 0;
        say("mCalls", total + " in this task");
        const row = u && model ? u.models.find((m) => key(m) === key(model)) : undefined;
        say("mCallsNote", row ? made(row) + " by this model · " + row.calls_day + " in the last 24 h" : "");
        const meter = byId("mMeter");
        meter.hidden = !row || row.remaining === null || !row.limit;
        if (!row) {
            say("mLimit", "–");
            say("mLimitNote", "");
            say("mTimeNote", "");
            return;
        }
        if (row.remaining !== null) {
            say("mLimit", row.remaining + (row.limit === null ? "" : " of " + row.limit) + " left");
            say("mLimitNote", String(row.limit_source));
            if (row.limit) {
                meter.firstElementChild.style.width =
                    Math.min(100, (100 * row.remaining) / row.limit) + "%";
            }
        }
        else if (row.limit !== null) {
            say("mLimit", row.limit + " a day");
            say("mLimitNote", "last call hit a limit; " + row.limit_source);
        }
        else {
            say("mLimit", row.limit_note);
            say("mLimitNote", row.limit_basis === "estimated"
                ? "estimated from tests"
                : row.limit_basis === "documented" ? "documented by the service" : "not verified yet");
        }
        const average = row.average_seconds === null
            ? "no answer from this model yet"
            : row.average_seconds + " s a call on average";
        const waiting = u && u.running.find((r) => key(r) === key(row));
        say("mTimeNote", waiting
            ? average + " · this call: " + Math.max(0, Math.round(u.now - waiting.since)) + " s"
            : average);
    }
    const clock = (at) => {
        const when = new Date(at * 1000);
        return when.toDateString() === new Date().toDateString()
            ? when.toLocaleTimeString()
            : when.toLocaleString();
    };
    const perCall = (m) => m.ok ? Math.round((100 * m.ok_seconds) / m.ok) / 100 + " s" : "–";
    const result = (r) => r.outcome === "done" ? r.verified + " of " + r.processed + " fixes verified" : "scan failed";
    const describe = (r) => clock(r.at) + " · " + r.site + " · " + Math.round(r.seconds) + " s · " + result(r);
    // the chosen tests added up, one row per model
    function totals(chosen) {
        const all = new Map();
        for (const run of chosen) {
            for (const m of run.models) {
                const sum = all.get(key(m));
                if (sum) {
                    sum.ok += m.ok;
                    sum.failed += m.failed;
                    sum.ok_seconds += m.ok_seconds;
                }
                else {
                    all.set(key(m), { ...m });
                }
            }
        }
        return [...all.values()].sort((a, b) => b.ok - a.ok || b.failed - a.failed);
    }
    const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");
    function tableRow(m) {
        const row = document.createElement("tr");
        const calls = m.ok + m.failed;
        const meter = document.createElement("span");
        meter.className = "meter";
        meter.setAttribute("aria-hidden", "true");
        const bar = document.createElement("span");
        bar.style.width = Math.round((100 * m.ok) / calls) + "%";
        meter.append(bar);
        for (const value of [key(m), m.ok + " of " + calls, perCall(m)]) {
            const cell = document.createElement("td");
            cell.textContent = value;
            row.append(cell);
        }
        row.children[1].append(meter);
        return row;
    }
    function runItem(run) {
        const item = document.createElement("li");
        const box = document.createElement("details");
        const title = document.createElement("summary");
        title.textContent = describe(run);
        const list = document.createElement("ul");
        for (const m of totals([run])) {
            const line = document.createElement("li");
            line.textContent = key(m) + ": " + m.ok + " of " + count(m.ok + m.failed, "call") + " answered" +
                (m.ok ? ", " + perCall(m) + " on average" : "");
            list.append(line);
        }
        box.append(title, list);
        item.append(box);
        return item;
    }
    function showHistory() {
        byId("history").hidden = !runs.length;
        const chosen = last ? runs.slice(0, last) : runs;
        const now = JSON.stringify([last, chosen]);
        if (now === drawn)
            return;
        drawn = now;
        const done = chosen.filter((r) => r.outcome === "done");
        const sum = (pick) => done.reduce((n, r) => n + (pick(r) || 0), 0);
        say("runSummary", !chosen.length
            ? ""
            : chosen.length === 1
                ? describe(chosen[0])
                : chosen.length + " tests · " + sum((r) => r.verified) + " of " + sum((r) => r.processed) + " fixes verified");
        const all = totals(chosen);
        const silent = all.filter((m) => !m.ok);
        const rows = all.filter((m) => m.ok).map(tableRow);
        byId("runOthers").hidden = !silent.length;
        say("runOthersTitle", count(silent.length, rows.length ? "other model" : "model") + " asked, no answer");
        byId("runOthersList").replaceChildren(...silent.map((m) => {
            const line = document.createElement("li");
            line.textContent = key(m) + " (" + count(m.failed, "call") + ")";
            return line;
        }));
        const body = byId("runModels");
        body.replaceChildren(...rows);
        if (!rows.length) {
            const row = document.createElement("tr");
            const cell = document.createElement("td");
            cell.colSpan = 3;
            cell.textContent = silent.length ? "No model answered." : "No model was needed.";
            row.append(cell);
            body.append(row);
        }
        const list = byId("runList");
        list.hidden = chosen.length < 2;
        list.replaceChildren(...(chosen.length < 2 ? [] : chosen.map(runItem)));
    }
    // keep the live box on screen, on a phone too
    const reveal = () => byId("usage").scrollIntoView({ block: "nearest" });
    function setMode(mode) {
        // leaving the page would stop a scan or drop its results: open beside it then
        const link = byId("allModels");
        link.target = mode === "idle" ? "" : "_blank";
        byId("usage").className = "card model-now " + mode;
        say("modelState", mode === "working" ? "Working" : mode === "done" ? "Finished" : "Idle");
    }
    function show(u) {
        runs = u.runs;
        showHistory();
        if (scanning && !before) {
            startedAt = u.now;
            before = new Map(u.models.map((m) => [key(m), m.calls_week]));
        }
        // the model that answered during this task, if any did
        const answered = u.current && startedAt !== null && u.current.at >= startedAt ? u.current : null;
        if (scanning) {
            setMode("working");
            const model = u.running[0] || answered;
            say("usageNow", model ? "Current model: " + fullName(model) : "Waiting for a model…");
            showStats(u, model);
            // the box grows when the first model's numbers arrive: show all of it
            if (model && !named) {
                named = true;
                reveal();
            }
        }
        else if (startedAt !== null) {
            setMode("done");
            // a test that ended after this task began and asked no model at all
            const run = u.runs[0];
            const unused = !!run && run.at + run.seconds >= startedAt && !run.models.length;
            say("usageNow", answered
                ? "Last model used: " + fullName(answered)
                : unused
                    ? "No model was needed for this task."
                    : "No model answered during this task.");
            showStats(u, answered);
        }
        else {
            setMode("idle");
            showStats(u, null);
            say("usageNow", scanButton.hasAttribute("data-queued")
                ? "Your scan starts after the one now running."
                : u.current
                    ? "Last used: " + fullName(u.current)
                    : "Run an audit to see which model is working.");
        }
    }
    async function load() {
        if (loading)
            return;
        loading = true;
        try {
            const res = await fetch("/usage", { cache: "no-store" });
            if (!res.ok)
                throw new Error(String(res.status));
            show((await res.json()));
        }
        catch {
            say("usageNow", "Could not load the model status.");
        }
        finally {
            loading = false;
        }
    }
    // a task runs while the scan button is disabled: follow it closely
    const scanButton = byId("scanBtn");
    let timer;
    let tick;
    new MutationObserver(() => {
        // while paused the clock stands still; the paused time is not counted
        const paused = scanButton.hasAttribute("data-paused");
        if (paused !== !!pausedAt) {
            if (paused)
                pausedAt = Date.now();
            else {
                clickedAt += Date.now() - pausedAt;
                pausedAt = 0;
            }
            if (scanButton.disabled)
                showTime();
        }
        // a scan still waiting for its turn is not being worked on
        const queued = scanButton.hasAttribute("data-queued");
        const busy = scanButton.disabled && !queued;
        if (busy === scanning)
            return;
        scanning = busy;
        window.clearInterval(timer);
        window.clearInterval(tick);
        if (!scanning)
            took = Date.now() - clickedAt;
        if (queued) {
            startedAt = null;
            before = null;
        }
        if (scanning) {
            clickedAt = Date.now();
            named = false;
            startedAt = null;
            before = null;
            setMode("working");
            say("usageNow", "Waiting for a model…");
            showStats(null, null);
            reveal();
            tick = window.setInterval(showTime, 500);
            timer = window.setInterval(() => void load(), 1500);
        }
        void load();
    }).observe(scanButton, { attributes: true, attributeFilter: ["disabled", "data-paused", "data-queued"] });
    byId("runFilters").addEventListener("click", (e) => {
        const button = e.target.closest("button");
        if (!button)
            return;
        last = Number(button.dataset.last);
        for (const b of byId("runFilters").querySelectorAll("button")) {
            b.setAttribute("aria-pressed", String(b === button));
        }
        showHistory();
    });
    void load();
})();
