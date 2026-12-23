function releaseTheme(light) {
  document.documentElement.classList.toggle("dark", !light);
  document.getElementById("theme").textContent = light ? "Dark mode" : "Light mode";
}
releaseTheme(localStorage.getItem("aetheris-theme") === "light");
document.getElementById("theme").onclick = () => {
  const light = document.documentElement.classList.contains("dark");
  releaseTheme(light);
  localStorage.setItem("aetheris-theme",light ? "light" : "dark");
};
const $ = (id) => document.getElementById(id);
const view = $("view");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const pct = (n) => (n == null ? "—" : (n * 100).toFixed(2) + "%");
const ms = (n) => (n == null ? "—" : n.toFixed(n < 10 ? 3 : 1) + " ms");
const change = (n) => (n > 0 ? "+" : "") + (100 * n).toFixed(2) + " pp";
const stamp = (n) =>
  new Date(n * 1000).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
const words = (s) => String(s).replaceAll("_", " ");
const badge = (s) =>
  `<span class="badge ${esc(s)}">${esc(words(s).replace(/^./, (c) => c.toUpperCase()))}</span>`;
const metric = (label, value, note, kind = "") =>
  `<div class="card metric"><span>${label}</span><div class="big">${value}</div><small class="${kind}">${note}</small></div>`;
const row = (a, b) =>
  `<div class="row"><span>${a}</span><span>${b}</span></div>`;
const table = (headers, rows) =>
  `<div class="scroll"><table><thead><tr>${headers.map((x) => "<th>" + x + "</th>").join("")}</tr></thead><tbody>${rows.map((r) => "<tr>" + r.map((c) => "<td>" + c + "</td>").join("") + "</tr>").join("")}</tbody></table></div>`;
const card = (title, body) =>
  `<div class="card"><h2>${title}</h2>${body}</div>`;
const labels = {
  p95_absolute: "Latency ceiling",
  p95_regression: "Latency increase",
  error_rate: "Error rate",
  quality: "Quality floor",
  quality_drop: "Quality drop",
  relative_quality: "Relative quality loss",
  cohort_quality: "Cohort quality",
};
const tabs = {
  review: [
    "Release review",
    "M3 3h7v8H3z M14 3h7v4h-7z M3 15h7v6H3z M14 11h7v10h-7z",
  ],
  models: [
    "Model history",
    "M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5",
  ],
  drift: ["Drift monitor", "M2 12h5l3-8 4 16 3-8h5"],
  incident: [
    "Investigation",
    "M18 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0 M16 16l6 6",
  ],
  predict: ["Try models", "M4 20l4-1L21 6l-3-3L5 16z M14 7l3 3 M3 22h18"],
};
let workspace,
  record,
  report,
  conversation,
  preferred = "",
  exchanges = [],
  token = "",
  page = "review",
  revision = 0;
async function api(path, body) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  const options = { headers };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
    options.method = "POST";
  }
  const response = await fetch("/v2/" + path, options);
  if (!response.ok) {
    const error = new Error(
      (await response.json().catch(() => ({}))).detail ||
        "Could not retrieve evidence.",
    );
    error.status = response.status;
    throw error;
  }
  return response.json();
}
function chart(groups, description, a = "Baseline", b = "Candidate") {
  if (!groups.length) return "<p>No grouped observations.</p>";
  const width = Math.max(490, groups.length * 47 + 40),
    slot = (width - 48) / groups.length,
    bar = Math.min(17, slot * 0.38);
  const ticks = [0, 0.25, 0.5, 0.75, 1]
    .map(
      (p) =>
        `<text x="0" y="${180 - p * 160 + 4}">${p * 100}%</text><path stroke="#e7eaf4" d="M42 ${180 - p * 160}H${width}"/>`,
    )
    .join("");
  const bars = groups
    .map(([name, x, y], i) => {
      const mid = 44 + slot * (i + 0.5);
      return `<g><title>${esc(name)} · ${a} ${pct(x)} · ${b} ${pct(y)}</title><rect rx="3" x="${mid - bar - 1}" y="${180 - 160 * x}" width="${bar}" height="${160 * x}" fill="#b9bde1"/><rect rx="3" x="${mid + 1}" y="${180 - 160 * y}" width="${bar}" height="${160 * y}" fill="#6c52e5"/><text x="${mid}" y="201" text-anchor="middle">${esc(String(name).slice(0, 6))}</text></g>`;
    })
    .join("");
  return `<div class="legend"><span><b></b>${a}</span><span><b class="violet"></b>${b}</span></div><div class="scroll"><svg class="chart" viewBox="0 0 ${width} 214" role="img" aria-label="${esc(description)}">${ticks}${bars}</svg></div>`;
}
function review() {
  const r = record,
    old = r.baseline,
    next = r.candidate,
    stats = r.quality_analysis?.overall;
  const groups = r.quality_analysis?.cohorts || [];
  const failed = r.reasons.map((s) => labels[s] || words(s));
  const hero = `<div class="hero"><div><div class="tags"><h2>${esc(next?.version || "Unresolved comparison")}</h2>${badge(r.decision)}</div><p>${failed.length ? esc(failed.join(" · ")) : "All configured release checks passed."} · ${stamp(r.created)}</p></div><a class="primary" href="#incident">Investigate release <span>↗</span></a></div>`;
  if (!next || !old)
    return (
      hero +
      card(
        "Evidence unavailable",
        "<p>Submit comparable, complete sealed runs. Promotion is on hold.</p>",
      )
    );
  const binary = !!stats?.candidate_ci95;
  const metrics = `<div class="grid">
  ${metric(binary ? "Accuracy" : "Mean quality", pct(next.quality), change(next.quality - old.quality) + " vs baseline", next.quality < old.quality ? "bad" : "good")}
  ${metric("P95 latency", ms(next.p95_ms), "Baseline " + ms(old.p95_ms))}
  ${metric("Error rate", pct(next.error_rate), next.failures + " failed requests")}
  ${metric("Matched cases", next.samples.toLocaleString(), groups.length ? groups.length + " cohorts" : "Overall only")}</div>`;
  const checks = Object.entries(r.checks || {})
    .sort((a, b) => Number(a[1]) - Number(b[1]))
    .map(([k, v]) =>
      row(labels[k] || esc(words(k)), badge(v ? "pass" : "block")),
    )
    .join("");
  const worst = [...groups].sort((a, b) => a.delta - b.delta)[0];
  const graph = groups.length
    ? chart(
        groups.map((g) => [
          g.cohort.replace("digit-", ""),
          g.baseline,
          g.candidate,
        ]),
        "Baseline and candidate quality by cohort",
      ) +
      `<div class="note">${worst.delta < 0 ? "Largest drop" : "Smallest change"} · <strong>${esc(worst.cohort)}</strong> moved from ${pct(worst.baseline)} to ${pct(worst.candidate)} (${change(worst.delta)}).</div>`
    : row("Baseline quality", pct(old.quality)) +
      row("Candidate quality", pct(next.quality));
  const detail = stats
    ? `<p>${binary ? "95% Wilson interval " + stats.candidate_ci95.map(pct).join(" – ") + " · " + stats.lost + " lost, " + stats.gained + " recovered · McNemar p = " + stats.mcnemar_p.toPrecision(3) : "Continuous scores use effect-size limits."}</p>`
    : "";
  const groupTable = groups.length
    ? table(
        ["Cohort", "Cases", "Baseline", "Candidate", "Change", "Adjusted p"],
        groups.map((g) => [
          esc(g.cohort),
          g.n,
          pct(g.baseline),
          pct(g.candidate),
          change(g.delta),
          g.adjusted_p?.toPrecision(3) ?? "—",
        ]),
      )
    : "";
  const edge = r.edge_cases;
  const cases = edge ? card("Case diagnostics",
      row("Critical failures", edge.failed + " / " + edge.critical) +
      row("Regressions", edge.regressions) +
      row("P99 / slowest", ms(next.p99_ms) + " / " + ms(next.max_ms)) +
      row("Timeouts", next.timeouts) +
      (next.total_tokens != null ? row("Candidate tokens", next.total_tokens.toLocaleString()) : "") +
      (next.cost_usd != null ? row("Candidate cost (USD)", esc(next.cost_usd)) : "") +
      (edge.examples.length ? "<details><summary>Inspect failures (up to 20)</summary>" +
        table(["Case", "Critical", "Reason", "Baseline", "Candidate"],
          edge.examples.map(e => [esc(e.case_id), e.critical ? "Yes" : "No", esc(e.category), pct(e.baseline), pct(e.candidate)])) + "</details>" : "")) : "";
  const tail = card(
    "Paired evidence",
    detail +
      groupTable +
      `<details><summary>Decision and policy</summary><pre>${esc(JSON.stringify({ id: r.id, sha256: r.sha256, policy: r.policy }, null, 2))}</pre></details>`,
  );
  return (
    hero +
    metrics +
    `<div class="split">${card(binary ? "Accuracy by cohort" : "Quality comparison", `<p>${esc(old.version)} compared with ${esc(next.version)}</p>` + graph)}${card("Release checks", checks || "<p>Insufficient evidence</p>")}</div>` +
    cases + tail
  );
}
function models() {
  const models = new Map();
  for (const r of workspace.decisions)
    for (const m of [r.candidate, r.baseline]) if (m) models.set(m.run_id, m);
  return (
    card(
      "Model versions",
      table(
        ["Release", "Estimator", "Registry", "Quality", "P95", "MLflow run"],
        [...models.values()].map((m) => [
          esc(m.version),
          esc(m.model?.algorithm || "—"),
          m.model ? esc(m.model.registry) + " / " + m.model.version : "—",
          pct(m.quality),
          ms(m.p95_ms),
          `<code>${esc(m.model?.run_id || "—")}</code>`,
        ]),
      ),
    ) +
    card(
      "Release timeline",
      table(
        ["Evaluated", "Candidate", "Baseline", "Decision", ""],
        workspace.decisions.map((r) => [
          stamp(r.created),
          esc(r.candidate?.version || "Unknown"),
          esc(r.baseline?.version || "Unknown"),
          badge(r.decision),
          `<button class="textButton" data-id="${esc(r.id)}">Review →</button>`,
        ]),
      ),
    )
  );
}
function distribution(d, key, title) {
  const p = d.reference[key],
    q = d.current[key],
    sum = (obj) => Object.values(obj).reduce((a, b) => a + b, 0);
  const data = Object.keys(p)
    .sort()
    .map((k) => [k.replace("bin-", ""), p[k] / sum(p), q[k] / sum(q)]);
  return card(
    title,
    chart(data, title, "Reference", "Current") +
      `<details><summary>Distribution values</summary>${table(
        ["Bin", "Reference", "Current"],
        data.map(([k, x, y]) => [esc(k), pct(x), pct(y)]),
      )}</details>`,
  );
}
function drift() {
  const d = record.drift[0],
    l = record.windows[0];
  const live = card(
    "Canary health",
    `<div class="line"><p>${l ? "Last captured " + stamp(l.end) + " · " + esc(words(l.status)) : "No request window captured."}</p>${workspace.can_sample ? '<button id="capture">Capture window</button>' : ""}</div>` +
      (l
        ? row("P95 latency", ms(l.p95_ms)) +
          row("Request errors", pct(l.error_rate)) +
          row("5 min burn", l.burn_5m?.toFixed(2) ?? "—")
        : ""),
  );
  if (!d)
    return (
      live +
      card(
        "No drift profile",
        "<p>Submit a matching feature and prediction profile to review drift.</p>",
      )
    );
  return `<div class="hero"><div><h2>${d.origin === "controlled_shift" ? "Controlled shift experiment" : "Observed batch"}</h2><p>${esc(d.release)} · ${d.samples} cases · Jensen–Shannon divergence in bits · review above ${record.policy.max_drift_js}</p></div>${badge(d.status)}</div>
  <div class="grid">${metric("Input drift", d.input_js.toFixed(3), "Feature distribution")}${metric("Prediction drift", d.prediction_js.toFixed(3), "Output distribution")}${metric("Batch accuracy", pct(d.quality), "With supplied labels")}${metric("Replay quality", pct(record.candidate.quality), "Frozen decision")}</div>
  ${live}${distribution(d, "bins", "Feature · " + esc(d.current.feature))}${distribution(d, "predictions", "Predicted class")}${card(
    "Profile history",
    table(
      ["Received", "Source", "Input JS", "Output JS", "Status"],
      record.drift.map((w) => [
        stamp(w.end),
        esc(words(w.origin)),
        w.input_js.toFixed(3),
        w.prediction_js.toFixed(3),
        badge(w.status),
      ]),
    ),
  )}`;
}
function incident() {
  const providers = workspace.providers || [];
  const ask = providers.length ? `<form class="card ask" id="askForm">
    <div class="line"><label for="question">Ask Aetheris about this release</label>
    <select id="preferred" aria-label="Preferred provider"><option value="">Automatic routing</option>
    ${providers.map(name => `<option value="${esc(name)}" ${preferred===name?"selected":""}>${esc(name)} first</option>`).join("")}</select></div>
    <input id="question" type="text" maxlength="500" autocomplete="off" placeholder="Which cases should I retest first?">
    <button id="sendQuestion" type="submit" class="primary">Send question</button>
    <small>Aggregate signals, your question and up to four recent exchanges may go to ${esc(providers.join(", "))}. Leave out personal data and secrets.</small>
  </form>` : "";
  const start = `<div class="hero"><div><h2>Read-only investigation</h2><p>Inspect release evidence, recent decisions, cohort changes and request health.</p>
    <small>Continue to compare fresh signals with the previous run for this decision. Context expires after 30 minutes.</small></div>
    <div class="tags"><button class="primary" id="run">${conversation ? "Continue investigation" : "Run investigation"}</button>
    ${conversation ? '<button id="forget">Clear context</button>' : ""}</div></div>` + ask;
  if (!report)
    return (
      start +
      card(
        "Selected evidence",
        row("Decision", badge(record.decision)) +
          row("Release", esc(record.candidate?.version || "Unknown")) +
          row("Decision ID", `<code>${esc(record.id)}</code>`),
      )
    );
  const note = report.model_note;
  const route = report.attempts?.length ? card("Provider activity",
      row("Final response", esc(report.answer_provider)) +
      table(["Step", "Provider", "Status", "Input / output tokens"],
        report.attempts.map(a => [esc(a.step), esc(a.provider), esc(words(a.status)),
          (a.usage?.prompt_tokens ?? "—") + " / " + (a.usage?.completion_tokens ?? "—")]))) : "";
  const thread = exchanges.length ? card("Recent questions",
    exchanges.map(turn => `<div class="turn"><strong>${esc(turn.question)}</strong>
    <p>${esc(turn.answer || "Only the rule-based findings were available.")}</p>
    <small>${esc(turn.provider)} · unverified</small></div>`).join("")) : "";
  const changes = report.changed_signals;
  const comparison = changes
    ? card(
        "Since the last investigation",
        changes.length
          ? "<p>Changed signals include " + changes.map((name) => esc(words(name))).join(", ") + ".</p>"
          : "<p>No aggregate signals changed.</p>",
      )
    : "";
  const findings = card(
    "Findings",
    `<ul>${report.findings.map((t) => "<li>" + esc(t) + "</li>").join("")}</ul>`,
  );
  const interpretation = note
    ? card(
        "Unverified model hypothesis",
        `<p>${esc(note.hypothesis)}</p><p>Evidence from ${esc(note.evidence.join(", "))}</p>`,
      )
    : "";
  return (
    start +
    thread + comparison +
    findings +
    interpretation + route +
    card(
      "Recommended checks",
      `<p>${report.planner === "rules" ? "Rule-based planner" : esc(report.planner) + " planner"}${report.fallback ? " · some model output was unavailable" : ""} · human review required</p><ol>${report.recommendations.map((t) => "<li>" + esc(t) + "</li>").join("")}</ol><button id="download">Download report</button>`,
    ) +
    card(
      "Investigation trail",
      report.observations
        .map(
          (o, i) =>
            `<details><summary>${i + 1}. ${esc(words(o.tool))}</summary><pre>${esc(JSON.stringify(o.data, null, 2))}</pre></details>`,
        )
        .join(""),
    )
  );
}
function predict() {
  return `<div class="split halves">${card("Draw a digit", '<p>Draw one number from 0 to 9. Fill most of the square.</p><canvas id="pad" width="256" height="256" aria-label="Digit drawing area"></canvas><div class="tags"><button id="clear">Clear</button><button id="sample">Try a sample</button><button class="primary" id="infer">Predict</button></div>')}${card("Local predictions", '<p>Compare three saved classifiers on the same 8 × 8 input.</p><div id="answers"></div>')}</div>`;
}
function drawing() {
  const pad = $("pad"),
    ctx = pad.getContext("2d");
  let down = false;
  const clear = () => {
    ctx.clearRect(0, 0, 256, 256);
    $("answers").replaceChildren();
  };
  const point = (e) => {
    const r = pad.getBoundingClientRect();
    return [
      ((e.clientX - r.left) * 256) / r.width,
      ((e.clientY - r.top) * 256) / r.height,
    ];
  };
  ctx.strokeStyle = "white";
  ctx.lineWidth = 27;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  pad.onpointerdown = (e) => {
    pad.setPointerCapture(e.pointerId);
    down = true;
    ctx.beginPath();
    ctx.moveTo(...point(e));
  };
  pad.onpointermove = (e) => {
    if (down) {
      ctx.lineTo(...point(e));
      ctx.stroke();
    }
  };
  pad.onlostpointercapture = () => (down = false);
  $("clear").onclick = clear;
  $("sample").onclick = () => {
    clear();
    ctx.beginPath();
    ctx.ellipse(128, 128, 67, 98, 0, 0, Math.PI * 2);
    ctx.stroke();
  };
  $("infer").onclick = () =>
    action("infer", async () => {
      const bytes = ctx.getImageData(0, 0, 256, 256).data;
      const pixels = Array(64).fill(0);
      for (let i = 0; i < 65536; i++)
        pixels[Math.floor(i / 8192) * 8 + Math.floor((i % 256) / 32)] +=
          bytes[i * 4 + 3];
      const out = await api("lab/predict", {
        pixels: pixels.map((v) => Math.round(v / 16320)),
      });
      if ($("pad") === pad)
        $("answers").innerHTML = out.predictions
          .map((p) =>
            row(esc(p.version), `<span class="prediction">${p.digit}</span>`),
          )
          .join("");
    });
}
function render() {
  if (!record) return;
  page = location.hash.slice(1);
  if (
    !Object.hasOwn(tabs, page) ||
    (page === "predict" && !workspace.can_predict)
  )
    page = "review";
  $("tabs").innerHTML = Object.entries(tabs)
    .filter(([id]) => id !== "predict" || workspace.can_predict)
    .map(
      ([id, [name, path]]) =>
        `<a href="#${id}" ${id === page ? 'aria-current="page"' : ""}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>${name}</a>`,
    )
    .join("");
  $("title").textContent = tabs[page][0];
  $("eyebrow").textContent = record.workload?.environment || "Workspace";
  $("pick").hidden = ["models", "predict"].includes(page);
  $("message").textContent = "";
  view.innerHTML = { review, models, drift, incident, predict }[page]();
  if (page === "predict") drawing();
  for (const b of view.querySelectorAll("[data-id]"))
    b.onclick = () => {
      location.hash = "review";
      load(workspace.service, b.dataset.id);
    };
  if ($("askForm")) $("askForm").onsubmit = (e) => {
    e.preventDefault();
    if (!$("question").value.trim()) return $("question").focus();
    $("run").click();
  };
  if ($("run"))
    $("run").onclick = () =>
      action("run", async () => {
        const current = revision;
        const prior = conversation;
        const question = $("question")?.value.trim() || undefined;
        const selection = $("preferred")?.value || "";
        const { conversation_id, ...r } = await api("decisions/" + record.id + "/investigate", {
          remember: true,
          question, preferred_provider: selection || undefined,
          conversation_id: prior,
        });
        if (current === revision && prior === conversation && r.decision_id === record?.id) {
          conversation = conversation_id;
          preferred = selection;
          if (question) exchanges = [...exchanges, {question, answer: r.model_note?.hypothesis, provider: r.answer_provider}].slice(-4);
          report = r;
          render();
        }
      });
  if ($("forget"))
    $("forget").onclick = () =>
      action("forget", async () => {
        const current = revision;
        await api("decisions/" + record.id + "/investigate/forget", {
          conversation_id: conversation,
        });
        if (current === revision) {
          conversation = report = null;
          exchanges = [];
          preferred = "";
          render();
        }
      });
  if ($("capture"))
    $("capture").onclick = () =>
      action("capture", async () => {
        const key = record.id;
        await api("decisions/" + key + "/canary", {});
        if (record?.id === key) await load(workspace.service, key);
      });
  if ($("download"))
    $("download").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(report, null, 2)], {
          type: "application/json",
        }),
      );
      a.download = "incident-" + record.id + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    };
}
async function action(id, fn) {
  const button = $(id);
  button.disabled = true;
  const send = $("sendQuestion");
  if (send) {send.disabled = true; send.textContent = "Investigating…";}
  $("message").textContent = "Working…";
  try {
    await fn();
    $("message").textContent = "";
  } catch (e) {
    $("message").textContent = e.message;
  } finally {
    button.disabled = false;
    if (send) {send.disabled = false; send.textContent = "Send question";}
  }
}
function options(id, rows, selected) {
  $(id).replaceChildren(
    ...rows.map(
      ([name, key]) => new Option(name, key, false, key === selected),
    ),
  );
}
async function load(service, key) {
  const id = ++revision;
  $("message").textContent = "Loading release evidence…";
  conversation = null;
  exchanges = [];
  preferred = "";
  report = null;
  record = null;
  view.replaceChildren();
  try {
    const w = await api(
      "workspace" + (service ? "?service=" + encodeURIComponent(service) : ""),
    );
    if (id !== revision) return;
    workspace = w;
    options(
      "service",
      w.services.map((s) => [s, s]),
      w.service,
    );
    $("connected").textContent = "API connected";
    $("logout").hidden = !token;
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString();
    if (!w.decisions.length) {
      $("message").textContent = "";
      $("pick").hidden = true;
      view.innerHTML = card(
        "No release decisions yet",
        "<p>Submit a paired release through the API to review its evidence here. To try your own prompts, open the <a href='/dashboard'>prompt tester</a>.</p>",
      );
      return;
    }
    const chosen = w.decisions.find((x) => x.id === key) || w.decisions[0];
    options(
      "pick",
      w.decisions.map((x) => [
        (x.candidate?.version || "Decision") + " · " + x.id.slice(0, 7),
        x.id,
      ]),
      chosen.id,
    );
    const r = await api("decisions/" + chosen.id);
    if (id !== revision) return;
    record = r;
    render();
  } catch (e) {
    if (id !== revision) return;
    $("connected").textContent = "Access unavailable";
    $("message").textContent = e.message;
    if ([401, 403].includes(e.status)) {
      view.innerHTML = card(
        "Read access required",
        '<form id="login"><label>Workload token<br><input id="token" type="password" autocomplete="off" required></label><button>Connect</button></form>',
      );
      $("login").onsubmit = (e) => {
        e.preventDefault();
        token = $("token").value;
        load();
      };
    }
  }
}
$("refresh").onclick = () => load(workspace?.service, record?.id);
$("pick").onchange = () => load(workspace.service, $("pick").value);
$("service").onchange = () => load($("service").value);
$("logout").onclick = () => location.reload();
window.onhashchange = () => {
  render();
  window.scrollTo(0, 0);
};
load();
