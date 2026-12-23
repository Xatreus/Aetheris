"use strict";
const AppView = (() => {
  let timer,
    generation = 0,
    current = null,
    filter = "all",
    busyAction = false;
  const labels = {
    planning: "Understanding your app",
    generating: "Writing test cases",
    testing: "Calling your app",
    grading: "Checking answers",
    summarizing: "Writing the report",
    failed: "Run interrupted",
    completed: "Evaluation complete",
    stopped: "Stopped",
  };
  const active = (r) =>
    ["planning", "generating", "testing", "grading", "summarizing"].includes(
      r.phase,
    );
  const date = (t) => (t ? new Date(t * 1000).toLocaleString() : "");
  const frequency = (n) =>
    ({ 0: "Once", 1: "Hourly", 24: "Daily", 168: "Weekly" })[n];
  const scheduleOptions = (n) =>
    [0, 1, 24, 168]
      .map(
        (t) =>
          `<option value="${t}" ${t === n ? "selected" : ""}>${frequency(t)}</option>`,
      )
      .join("");
  function budget(n) {
    return n + Math.ceil(n / 10);
  }
  function status(r) {
    const s = r.stats;
    if (r.phase !== "completed") return labels[r.phase];
    if (s.regressions.length)
      return (
        s.regressions.length +
        " regression" +
        (s.regressions.length === 1 ? "" : "s")
      );
    if (s.fail + s.error + s.uncertain) return "Needs attention";
    return "All cases passed";
  }
  function tone(r) {
    return active(r)
      ? "working"
      : r.phase === "stopped"
        ? ""
        : status(r) === "All cases passed"
          ? "ok"
          : "error";
  }
  const back = `<a class="backlink" href="#apps">← All apps</a>`;
  function updateProviders() {
    if (!$("appProviders")) return;
    const usable = !!targets.length && config.storage && config.can_use_ai;
    $("appProviders").textContent = !config.can_use_ai
      ? "An identity with agent access is required."
      : !config.storage
        ? "Ask your administrator to configure the workspace vault."
        : targets.length
          ? "The description, synthetic cases and app replies may go to " +
            targets.map((p) => names[p.name]).join(", ") +
            " for analysis. Keep sensitive data out."
          : "Connect a provider for planning and review.";
    $("connectProviders").hidden = !!targets.length || !config.can_use_ai;
    $("startEvaluation").disabled = !usable;
  }
  function setup(showBack) {
    $("appView").innerHTML = `${showBack ? back : ""}
    <div class="heading"><h1>Test your AI app</h1><p>Describe what should happen. Aetheris will try real requests, flag mistakes and tell you what to fix.</p></div>
    <div class="setupgrid">
     <form class="panel pad" id="appForm" autocomplete="off">
      <h2>Connect your app</h2>
      <label for="endpoint">Test API endpoint</label>
      <input type="url" required id="endpoint" maxlength="500" placeholder="https://staging.example.com/chat">
      <small>Use a test endpoint that accepts JSON. A website address alone won't work.</small>
      <details id="mapping"><summary>Authentication & request format</summary>
       <div class="twocol">
        <div><label for="appAuth">Authentication</label><select id="appAuth"><option value="bearer">Bearer token</option><option value="api_key">X-API-Key</option></select></div>
        <div><label for="appKey">App key <small>Optional</small></label><input type="password" id="appKey" autocomplete="off" maxlength="1024" minlength="8" placeholder="For this test endpoint only"></div>
        <div><label for="protocol">Input format</label><select id="protocol"><option value="message">JSON · message</option><option value="prompt">JSON · prompt</option><option value="input">JSON · input</option><option value="messages">OpenAI chat completions</option><option value="custom">Custom JSON field</option></select></div>
        <div><label for="appPath">Answer field</label><input id="appPath" pattern="[a-zA-Z0-9_.\\-]*" maxlength="128" placeholder="Auto-detect or data.answer"></div>
        <div id="customBox" hidden><label for="appField">Input field</label><input id="appField" maxlength="50" pattern="[a-zA-Z][a-zA-Z0-9_]*"></div>
        <div><label for="appModel">Model ID <small>Optional</small></label><input id="appModel" maxlength="160" placeholder="If the API requires a model"></div>
       </div>
       <small>Default request <code>{"message":"…"}</code>. Common reply fields include answer, response, reply, text and OpenAI choices. Streaming is disabled.</small>
      </details>
      <label for="appDescription">What should your app do?</label>
      <textarea id="appDescription" rows="5" required minlength="10" maxlength="4000" placeholder="Describe who uses it, what a good answer looks like, any rules it must follow and how it should handle exceptions."></textarea>
      <label for="testInstructions">Test input instructions (optional)</label>
      <textarea id="testInstructions" rows="2" maxlength="1000" placeholder="For example, write short questions in English. Only the case generator sees these instructions."></textarea>
      <div class="twocol">
       <div><label for="suiteSize">Cases per run</label><select id="suiteSize"><option value="6">6 · Quick check</option><option value="24" selected>24 · Standard</option><option value="60">60 · Extended</option><option value="120">120 · Thorough</option><option value="200">200 · Full suite</option></select></div>
       <div><label for="interval">Repeat automatically</label><select id="interval">${scheduleOptions(24)}</select></div>
      </div>
      <label class="consent"><input type="checkbox" required id="authorized">I can test this endpoint. It uses synthetic data and cannot trigger real actions.</label>
      <p role="alert" id="connectError" class="error"></p>
      <div class="row"><small id="estimate"></small><button type="submit" class="primary" id="startEvaluation">${icon("play")} Start evaluation</button></div>
     </form>
     <div class="panel pad steps">
      <h2>${icon("spark")} How it works</h2>
      <ol>
       <li><strong>Define good answers</strong><p>Aetheris turns your description into requirements and highlights missing details.</p></li>
       <li><strong>Test real behavior</strong><p>It sends everyday requests, boundary cases and ambiguous questions, then repeats a sample to check consistency.</p></li>
       <li><strong>Explain the failures</strong><p>See the input, expected behavior, actual reply and a suggested fix for each issue.</p></li>
       <li><strong>Track changes</strong><p>Scheduled runs reuse the same inputs so you can see what improved or broke. The server keeps working when this tab closes.</p></li>
      </ol>
      <div class="privacy"><small id="appProviders"></small><button id="connectProviders" class="quiet">Add provider key</button></div>
     </div>
    </div>`;
    $("connectProviders").onclick = providers;
    updateProviders();
    function estimate() {
      const n = Number($("suiteSize").value);
      $("estimate").textContent =
        `${frequency(Number($("interval").value))} · up to ${budget(n)} app requests per run, plus AI calls. Usage charges may apply.`;
    }
    $("suiteSize").onchange = $("interval").onchange = estimate;
    estimate();
    const map = () => {
      const custom = $("protocol").value === "custom";
      $("customBox").hidden = !custom;
      $("appField").required = custom;
    };
    $("protocol").onchange = map;
    $("endpoint").oninput = () => {
      if (/\/chat\/completions$/.test($("endpoint").value)) {
        $("protocol").value = "messages";
        $("mapping").open = true;
        map();
      }
    };
    $("appForm").addEventListener(
      "invalid",
      (ev) => {
        if ($("mapping").contains(ev.target)) $("mapping").open = true;
      },
      true,
    );
    $("appForm").onsubmit = async (e) => {
      e.preventDefault();
      if ($("startEvaluation").disabled) return;
      const button = $("startEvaluation");
      button.disabled = true;
      button.textContent = "Connecting…";
      $("connectError").textContent = "";
      const val = (id) => $(id).value.trim();
      const data = {
        url: val("endpoint"),
        description: val("appDescription"),
        test_instructions: val("testInstructions"),
        key: val("appKey"),
        auth: val("appAuth"),
        field: val("protocol") === "custom" ? val("appField") : val("protocol"),
        model: val("appModel"),
        path: val("appPath"),
        size: Number(val("suiteSize")),
        interval: Number(val("interval")),
        authorized: $("authorized").checked,
      };
      $("appKey").value = "";
      try {
        const r = await api("apps", data);
        location.hash = "apps/" + r.id;
      } catch (err) {
        if ($("connectError"))
          $("connectError").textContent =
            err.message +
            (data.key ? " Re-enter the app key before retrying." : "");
      } finally {
        button.disabled = false;
        button.textContent = "Start evaluation";
      }
    };
  }
  function listing(rows) {
    if (!rows.length) return setup(false);
    $("appView").innerHTML =
      `<div class="heading row"><div><h1>Your apps</h1><p>Review recent behavior and keep an eye on regressions.</p></div><a class="launch" href="#apps/new">${icon("plus")} Connect app</a></div>
      <div class="appList">${rows
        .map(
          (r) => `<a href="#apps/${r.id}" class="panel pad appItem">
       <div class="row"><strong class="${tone(r)}">${esc(status(r))}</strong>${icon("arrow")}</div>
       <h2>${esc(r.url)}</h2><p>Run ${r.number} · ${r.stats.assessed} of ${r.size} checked · ${r.stats.fail} failed</p>
       <small>${r.next ? "Next run " + date(r.next) : r.interval ? frequency(r.interval) : "Monitoring off"}</small></a>`,
        )
        .join("")}</div>`;
  }
  function summary(r) {
    const s = r.stats;
    const insight = (label, text) =>
      text && !/^none[.!]?$/i.test(text.trim())
        ? `<h3>${label}</h3><p>${esc(text)}</p>`
        : "";
    const line = (name, value) =>
      `<div><small>${name}</small><strong>${value}</strong></div>`;
    const activeProgress =
      {
        planning: 0,
        generating: s.generated,
        testing: r.size + s.tested,
        grading: 2 * r.size + s.assessed,
        summarizing: 3 * r.size,
      }[r.phase] || 0;
    return `<section class="panel pad appSummary">
      <div class="row"><h2 class="${tone(r)}">${esc(status(r))}</h2><small>Run ${r.number} · ${r.stats.requests} app requests · ${r.stats.p95_ms === null ? "Awaiting timing" : r.stats.p95_ms + " ms p95"}</small></div>
      ${active(r) ? `<progress value="${activeProgress}" max="${3 * r.size + 1}" aria-label="Evaluation progress"></progress><p>${s.generated}/${r.size} generated · ${s.tested} tested · ${s.assessed} checked. You can close this tab.</p>` : ""}
      ${r.error ? `<p class="error">${esc(r.error)}</p>` : ""}
      <div class="numbers">${line("Passed", s.pass)}${line("Failed", s.fail)}${line("Uncertain", s.uncertain)}${line("Errors", s.error)}${line("Regressions", s.regressions.length)}${line("Resolved", s.resolved.length)}</div>
      ${r.summary ? `<div class="insight">${insight("What happened", r.summary.finding) || insight("What happened", s.pass + " of " + r.size + " cases passed.")}${insight("What to improve", r.summary.recommendation)}${insight("Next test", r.summary.next_test)}</div>` : ""}
      <small>AI assessments depend on your description. Verify the evidence before acting. Regressions compare a previously passing case with a current failure.</small>
    </section>`;
  }

  function evidence(r, selected = filter, prefix = "evidence") {
    const reg = r.stats.regressions;
    const details = (name, val) =>
      val ? `<h3>${name}</h3><p>${esc(val)}</p>` : "";
    const rows = r.cases.map((c, i) => [c, r.results[i] || {}]);
    const priority = ([c, a]) =>
      reg.includes(c.id)
        ? 0
        : { fail: 1, error: 2, uncertain: 3, pass: 5 }[a.status] || 4;
    return (
      rows
        .sort((a, b) => priority(a) - priority(b))
        .filter(
          ([c, a]) =>
            selected === "all" ||
            (selected === "issues" &&
              ["fail", "error", "uncertain"].includes(a.status)) ||
            (selected === "reg" && reg.includes(c.id)),
        )
        .map(
          ([c, a]) => `
     <details class="caseRow" id="${prefix}${c.id}">
      <summary><span class="grade ${a.status === "pass" ? "ok" : ["fail", "error"].includes(a.status) ? "error" : ""}">${reg.includes(c.id) ? "Regression" : esc(a.status || (a.answer ? "Assessing" : "Queued"))}</span>
      <span>#${c.id} · ${esc(c.input)}</span></summary>
      <div class="inset"><small>${esc(c.category)} ${a.ms != null ? " · " + a.ms + " ms" : ""} ${a.reviewer ? " · Reviewed by " + esc(names[a.reviewer]) : ""} ${r.baseline[c.id] ? " · Previous " + esc(r.baseline[c.id]) : ""}</small>
      ${details("AI-generated expectation", c.expected)}${details("App answer", a.answer)}${r.prior_answers[c.id] ? details("Answer in run " + r.prior_answers[c.id].run, r.prior_answers[c.id].text) : ""}${details("Repeated answer", a.repeat?.answer || a.repeat?.error)}
      ${details("Supporting excerpt", a.quote || a.preliminary?.quote)}
      ${a.preliminary && a.status !== "fail" ? details("Initial concern", a.preliminary.why) : ""}
      ${a.verification ? details("Second opinion", (names[a.verification.reviewer] || a.verification.reviewer) + " · " + a.verification.status + " · " + a.verification.why) : ""}
      ${details("Reason", a.why)}${details("Suggested change", a.fix)}</div></details>`,
        )
        .join("") || "<p>No cases to display yet.</p>"
    );
  }
  function report(r) {
    const open = Array.from(
      document.querySelectorAll("#appView details[open]"),
      (el) => el.id,
    );
    $("appView").innerHTML =
      back +
      `<div class="heading row">
     <div><h1>App evaluation</h1><p>${esc(r.url)}</p><small>Started ${date(r.started)}${r.finished ? " · Ended " + date(r.finished) : ""}</small></div>
     <div class="row">
       ${active(r) ? ' <button id="halt" class="danger">Stop & pause</button>' : '<button class="primary" id="again">Run again</button>'}
       <button id="exportApp">${icon("download")} Export</button>
     </div></div>
     <div class="reportGrid"><div>
      ${summary(r)}
      <div class="panel pad evidence"><div class="row"><h2>Test cases</h2><select aria-label="Filter cases" id="caseFilter"><option value="all">All cases</option><option value="issues">Needs attention</option><option value="reg">Regressions</option></select></div>
      <div id="evidence">${evidence(r)}</div></div>
     </div><div class="panel pad management">
      <h2>Monitoring</h2><p>${r.interval ? frequency(r.interval) + " · " + budget(r.size) + " app requests at most per run" : "No scheduled runs"}</p>
      <small>${r.next ? "Next run " + date(r.next) : active(r) ? "The next schedule starts after this run." : "Run the same cases after an update."}</small>
      ${active(r) ? "" : '<button id="schedule">Change schedule</button>'}
      <details id="requirements" open><summary>App requirements</summary>
       <p>${esc(r.description)}</p>
       ${r.test_instructions ? `<h3>Test input instructions</h3><p>${esc(r.test_instructions)}</p>` : ""}
       ${active(r) ? "" : '<button id="editCriteria">Edit requirements and rerun</button>'}
       ${r.plan ? `<h3>App purpose</h3><p>${esc(r.plan.purpose)}</p><h3>Acceptance criteria</h3><p>${esc(r.plan.requirements)}</p><h3>Uncertainties</h3><p>${esc(r.plan.uncertainties)}</p>` : ""}
      </details>
      <details id="trends"><summary>Run history · ${r.history.length}</summary>
      ${r.history.map((h, index) => `<p><strong>Run ${h.run} · ${h.pass} passed · ${h.fail} failed</strong><br>${h.uncertain} uncertain · ${h.error} errors · ${h.regressions.length} regressions<small>${date(h.ended)}</small>${index < 10 ? `<button data-archive="${h.run}">View report</button>` : ""}</p>`).join("") || "<p>Completed runs will appear here.</p>"}</details>
      <details id="activity"><summary>Provider activity</summary>
      ${r.attempts.map((a) => `<small>${esc(a.step)} · ${esc(names[a.provider])} · ${esc(a.status.replaceAll("_", " "))}</small>`).join("") || "<p>Waiting for the planner.</p>"}</details>
      <details id="manage"><summary>Manage connection</summary>
      <small>App ID · ${r.id}</small>
      ${!active(r) ? `<button id="appCredential">${r.has_key ? "Replace" : "Add"} app key</button>` : ""}
      <button id="removeApp" class="danger">Remove app</button></details>
     </div></div>`;
    for (const id of open) if ($(id)) $(id).open = true;
    $("caseFilter").value = filter;
    $("caseFilter").onchange = (e) => {
      filter = e.target.value;
      $("evidence").innerHTML = evidence(r);
    };
    function exportRun(r) {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(
        new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }),
      );
      link.download = `aetheris-${r.id}-run-${r.number}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 2000);
    }
    $("exportApp").onclick = () => exportRun(r);
    for (const b of $("trends").querySelectorAll("[data-archive]"))
      b.onclick = async () => {
        try {
          const snapshot = await api(
            "apps/" + r.id + "/reports/" + b.dataset.archive,
          );
          if (!b.isConnected) return;
          show(
            "Report · Run " + snapshot.number,
            `<div class="archive">${summary(snapshot)}<h3>App requirements</h3><p>${esc(snapshot.description)}</p><button id="exportArchive">Export report</button>${evidence(snapshot, "all", "archived")}</div>`,
          );
          $("exportArchive").onclick = () => exportRun(snapshot);
        } catch (e) {
          toast(e.message);
        }
      };
    const update = async (data) => {
      busyAction = true;
      try {
        await api("apps/" + r.id, data);
        modal.close();
        busyAction = false;
        await route();
      } finally {
        busyAction = false;
      }
    };
    if ($("halt"))
      $("halt").onclick = () =>
        confirmAction(
          "Stop this evaluation?",
          "This also pauses monitoring. An in-flight request may still finish.",
          () => update({ command: "stop" }),
        );
    if ($("again"))
      $("again").onclick = () =>
        confirmAction(
          "Repeat this evaluation?",
          `The run will make up to ${budget(r.size)} app requests plus AI calls. The latest ten completed reports are kept.`,
          () => update({ command: "run" }),
        );
    if ($("editCriteria"))
      $("editCriteria").onclick = () => {
        show(
          "Edit requirements and rerun",
          `<form><p>Use the same test inputs with corrected requirements. Changing them resets regression comparisons and keeps past reports.</p>
          <label for="revisedCriteria">App requirements</label>
          <textarea id="revisedCriteria" rows="8" required minlength="10" maxlength="4000"></textarea>
          <p>Up to ${budget(r.size)} app requests plus AI calls.</p>
          <div class="row"><button type="submit" class="primary">Save and rerun</button></div></form>`,
        );
        $("revisedCriteria").value = r.description;
        $("body").querySelector("form").onsubmit = (e) => {
          e.preventDefault();
          submit(e.currentTarget, () =>
            update({ command: "run", description: $("revisedCriteria").value.trim() }),
          );
        };
      };
    if ($("schedule"))
      $("schedule").onclick = () => {
        show(
          "Automatic monitoring",
          `<form><p>Each run sends up to ${budget(r.size)} requests to your test endpoint plus AI calls. Provider costs may apply.</p>
        <label for="newInterval">Repeat after each run</label><select id="newInterval">${scheduleOptions(r.interval).replace(">Once<", ">Off<")}</select>
        <div class="row"><button type="submit" class="primary">Save schedule</button></div></form>`,
        );
        $("body").querySelector("form").onsubmit = (e) => {
          e.preventDefault();
          submit(e.currentTarget, () =>
            update({
              command: "schedule",
              interval: Number($("newInterval").value),
            }),
          );
        };
      };
    if ($("appCredential"))
      $("appCredential").onclick = () => {
        show(
          "Update app credential",
          `<form><p>The new credential will be used for future requests. Leave it empty to remove authentication.</p><label for="newKey">App key</label><input id="newKey" type="password" minlength="8" maxlength="1024" autocomplete="off">
        <div class="row"><button type="submit" class="primary">Save credential</button></div></form>`,
        );
        $("body").querySelector("form").onsubmit = (e) => {
          e.preventDefault();
          submit(e.currentTarget, () =>
            update({ command: "credential", key: $("newKey").value }),
          );
        };
      };
    $("removeApp").onclick = () =>
      confirmAction(
        "Remove this app?",
        "This stops monitoring and permanently deletes its credential, cases and run history. Any in-flight request may still finish.",
        async () => {
          await api("apps/" + r.id, null, "DELETE");
          modal.close();
          location.hash = "apps";
        },
      );
  }
  async function route() {
    const id = ++generation;
    clearTimeout(timer);
    current = null;
    filter = "all";
    const hash = location.hash.slice(1),
      tester = ["tester", "assistant"].includes(hash);
    $("tester").hidden = !tester;
    $("apps").hidden = tester;
    $("appsNav").classList.toggle("active", !tester);
    $("testerNav").classList.toggle("active", tester);
    document.title = tester
      ? "Aetheris · Prompt tester"
      : "Aetheris · App evaluations";
    $("appView").replaceChildren();
    if (tester) {
      if (hash === "assistant") $("assistant").scrollIntoView();
      return;
    }
    $("appStatus").textContent = "";
    if (hash === "apps/new" || !config.can_use_ai) {
      setup(hash === "apps/new");
      return;
    }
    const uid = hash.match(/^apps\/([a-f0-9]{32})$/)?.[1];
    async function refresh() {
      if (id !== generation) return;
      let delay = 5000;
      try {
        if (!busyAction && !modal.open) {
          const data = await api(
            uid
              ? "apps/" + uid + (current ? "?revision=" + current.revision : "")
              : "apps",
          );
          if (id !== generation) return;
          $("appStatus").textContent = "";
          if (!uid) {
            listing(data);
            if (!data.length) return;
            delay = data.some(active) ? 3500 : 20000;
          } else {
            if (!data.unchanged) {
              current = data;
              report(data);
            }
            delay = active(current) ? 1300 : 20000;
          }
        } else delay = 1200;
      } catch (err) {
        if (id !== generation) return;
        $("appStatus").textContent = err.message;
        if (err.status === 404) {
          $("appView").innerHTML = back;
          return;
        }
      }
      if (id === generation) timer = setTimeout(refresh, delay);
    }
    await refresh();
  }
  function start() {
    window.addEventListener("hashchange", route);
    route();
  }
  return { start, updateProviders };
})();
