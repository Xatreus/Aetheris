"use strict";
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const paths = {
  test: "M7 3h10M9 3v7l-6 9q-1 2 2 2h14q3 0 2-2l-6-9V3M7 14h10",
  folder: "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5m4 0v5l3 2",
  plus: "M12 5v14M5 12h14",
  x: "M6 6l12 12M6 18 18 6",
  bolt: "M13 2 4 14h7l-1 8 10-13h-8Z",
  paste: "M9 6H6q-2 0-2 2v12h16V8q0-2-2-2h-3M9 3h6v5H9zM9 12h6M9 16h4",
  upload: "M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5",
  download: "M12 3v13m-5-5 5 5 5-5M4 15v5h16v-5",
  bookmark: "M6 3h12v18l-6-4-6 4Z",
  reset: "M3 4v6h6M4 9a8.5 8.5 0 1 1 .5 7",
  spark:
    "M10 3C9 10 8 11 2 12c6 1 7 2 8 9 1-7 2-8 8-9-6-1-7-2-8-9ZM19 2v6m-3-3h6M19 16v5m-2.5-2.5h5",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  send: "m3 3 18 9-18 9 3-9-3-9Zm3 9h15",
  settings:
    "M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
  moon: "M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z",
  play: "M6 4v16l13-8Z",
  compare: "M9 4H4v16h5M15 4h5v16h-5M12 4v16",
};
const icon = (name) =>
  `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
for (const i of document.querySelectorAll("[data-icon]"))
  i.innerHTML = icon(i.dataset.icon);
function theme(light) {
  document.documentElement.classList.toggle("light", light);
  $("theme").innerHTML = icon(light ? "moon" : "sun");
  $("theme").title = light ? "Use dark theme" : "Use light theme";
}
theme(localStorage.getItem("aetheris-theme") === "light");
$("theme").onclick = () => {
  const light = !document.documentElement.classList.contains("light");
  theme(light);
  localStorage.setItem("aetheris-theme", light ? "light" : "dark");
};
const names = {
  groq: "Groq",
  gemini: "Gemini",
  zai: "Z.ai",
  nvidia: "NVIDIA",
  cloudflare: "Cloudflare",
};
let config,
  token = "",
  targets = [],
  mode = "live",
  pair = false,
  running = false,
  asking = false;
let test = null,
  turns = [],
  controller,
  toastTimeout,
  changed = false,
  saved = false;
const modal = $("modal");
function toast(message) {
  clearTimeout(toastTimeout);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimeout = setTimeout(() => ($("toast").hidden = true), 4400);
}
function show(title, content) {
  $("modalTitle").textContent = title;
  $("body").innerHTML = content;
  $("feedback").textContent = "";
  $("close").hidden = false;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
$("close").onclick = () => modal.close();
modal.oncancel = (e) => {
  if ($("close").hidden) e.preventDefault();
};
modal.onclose = () => $("body").replaceChildren();
const trail = (attempts) =>
  attempts
    .map((a) => names[a.provider] + " · " + a.status.replaceAll("_", " "))
    .join(" → ");
async function api(path, body, method = body ? "POST" : "GET", signal) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body) headers["Content-Type"] = "application/json";
  let res;
  try {
    res = await fetch("/v2/studio/" + path, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
      signal,
      redirect: "error",
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw Error("Cannot reach Aetheris. Check the local server and try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    const error = Error(
      typeof detail === "string"
        ? detail
        : detail?.attempts
          ? detail.message + " " + trail(detail.attempts)
          : "Request failed (" + res.status + "). Please retry.",
    );
    error.status = res.status;
    throw error;
  }
  return data;
}
async function submit(form, fn) {
  const button = form.querySelector("button[type=submit]");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "Working…";
  $("feedback").textContent = "";
  $("close").hidden = true;
  try {
    await fn();
  } catch (e) {
    $("feedback").textContent = e.message;
  } finally {
    button.disabled = false;
    button.textContent = original;
    if (config) $("close").hidden = false;
  }
}
function login() {
  show(
    "Sign in to Aetheris",
    `<form><p>Enter your workspace access token. It stays in memory until you leave this page.</p><label for="access">Access token</label><input id="access" type="password" autocomplete="off" required minlength="32" maxlength="256"><div class="row"><button class="primary" type="submit">Sign in</button></div></form>`,
  );
  $("close").hidden = true;
  $("access").focus();
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, async () => {
      token = $("access").value.trim();
      $("access").value = "";
      await initialize();
      modal.close();
    });
  };
}
$("signout").onclick = () => location.reload();
async function settings() {
  const selected = $("preferred").value;
  config = await api("settings");
  targets = config.providers.filter((p) => p.connected);
  $("count").textContent = targets.length
    ? targets.length + " provider" + (targets.length === 1 ? "" : "s")
    : "Add API keys";
  $("dot").classList.toggle("on", !!targets.length);
  $("preferred").replaceChildren(
    new Option(targets.length ? "Auto route" : "No provider", ""),
    ...targets.map((p) => new Option(names[p.name], p.name)),
  );
  if (targets.some((p) => p.name === selected)) $("preferred").value = selected;
  $("signout").hidden = !token;
  $("notice").hidden = !!targets.length;
  $("notice").innerHTML = config.can_use_ai
    ? 'Paste answers to check them locally, or <button type="button" class="quiet" id="setup">connect a provider</button> for live models and chat.'
    : "You have read access. Paste answers to test locally. Request agent access to use models and saved tests.";
  if ($("setup")) $("setup").onclick = providers;
  privacy();
  AppView.updateProviders();
}
function providers() {
  if (running || asking)
    return toast(
      "Wait for the current request to finish before changing providers.",
    );
  if (!config) return location.reload();
  show(
    "Providers & API keys",
    `<p>${!config.can_use_ai ? "Ask your administrator for agent access." : !config.storage ? "The administrator must configure workspace encryption to enable personal keys." : "Add your own key or replace a saved one. Personal keys take priority over server keys. Fallback follows the order below."}</p>${config.providers
      .map(
        (p) => `
 <div class="entry row"><div><strong>${names[p.name]}</strong> <small class="${p.connected ? "ok" : ""}">${!p.enabled ? "Disabled" : p.personal ? "Personal key" : p.connected ? "Server key" : "No key"} · ${esc(p.model)}</small></div>
 ${p.personal ? `<button class="danger" data-remove="${p.name}">Remove</button>` : ""}
 ${p.enabled && config.can_use_ai && config.storage ? `<button data-key="${p.name}">${p.personal ? "Replace" : "Add key"}</button>` : ""}</div>`,
      )
      .join("")}
 <small>Keys are encrypted on this server. Removing a personal key restores the server key if one is configured. Never paste keys into chat or test cases.</small>`,
  );
  for (const b of $("body").querySelectorAll("[data-key]"))
    b.onclick = () =>
      keyForm(config.providers.find((p) => p.name === b.dataset.key));
  for (const b of $("body").querySelectorAll("[data-remove]"))
    b.onclick = () =>
      confirmAction(
        "Remove personal key?",
        "Remove your " + names[b.dataset.remove] + " key from this workspace?",
        async () => {
          await api("providers/" + b.dataset.remove, null, "DELETE");
          await refreshProviders();
          providers();
        },
      );
}
$("settings").onclick = providers;
function confirmAction(title, desc, fn) {
  show(
    title,
    `<form><p>${esc(desc)}</p><div class="row"><button id="cancel" type="button">Cancel</button><button type="submit" class="danger">Confirm</button></div></form>`,
  );
  $("cancel").onclick = () => modal.close();
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, fn);
  };
}
function keyForm(p) {
  show(
    names[p.name] + " connection",
    `<form autocomplete="off"><p>A short test request verifies access before saving. It can count against your provider quota.</p>
 <label for="key">API key</label><input type="password" id="key" required minlength="8" maxlength="1024" autocomplete="off">
 ${p.name === "cloudflare" ? '<label for="account">Cloudflare account ID</label><input id="account" type="password" required pattern="[a-fA-F0-9]{32}" maxlength="32" autocomplete="off">' : ""}
 <label for="model">Model ID</label><input id="model" required maxlength="160" value="${esc(p.model)}">
 <div class="row"><button type="button" id="back">Back</button><button class="primary" type="submit">Verify & save</button></div></form>`,
  );
  $("back").onclick = providers;
  $("key").focus();
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, async () => {
      const data = {
        key: $("key").value.trim(),
        account: $("account")?.value.trim() || "",
        model: $("model").value.trim(),
      };
      $("key").value = "";
      if ($("account")) $("account").value = "";
      await api("providers/" + p.name, data, "PUT");
      await refreshProviders();
      providers();
      $("feedback").innerHTML =
        '<span class="ok">Connection verified and saved.</span>';
    });
  };
}
async function refreshProviders() {
  const draft = read();
  await settings();
  render(draft);
}

const checks = {
  review: "Review manually",
  exact: "Exact match",
  contains: "Contains text",
  excludes: "Excludes text",
  json: "Valid JSON",
  json_equal: "Matches JSON",
};
const needsValue = (k) =>
  ["exact", "contains", "excludes", "json_equal"].includes(k);
const emptyAnswer = () => ({
  text: "",
  error: "",
  elapsed: null,
  tokens: null,
  rating: "",
});
const emptyCase = () => ({
  prompt: "",
  check: "review",
  expected: "",
  answers: [emptyAnswer(), emptyAnswer()],
});
const letter = (i) => (i ? "B" : "A");
const tag = (i) => `<span class="letter ${i ? "b" : ""}">${letter(i)}</span>`;
const chosen = (a, b) => (a === b ? " selected" : "");
function read() {
  const variants = Array.from(document.querySelectorAll(".variant"), (el) => {
    const provider = el.querySelector("select")?.value || null;
    return {
      provider,
      model: targets.find((t) => t.name === provider)?.model || "",
      instructions: el.querySelector("textarea")?.value || "",
    };
  });
  if (mode === "paste")
    for (let i = 0; i < (pair ? 2 : 1); i++)
      variants.push({ provider: null, model: "", instructions: "" });
  const cases = Array.from(document.querySelectorAll(".case"), (el) => ({
    prompt: el.querySelector(".prompt").value,
    check: el.querySelector(".check").value,
    expected: el.querySelector(".expected").value,
    answers: variants.map((_, i) => ({
      ...emptyAnswer(),
      text: el.querySelector(".paste" + i)?.value || "",
    })),
  }));
  return { mode, variants, cases };
}
function drawCase(c, index) {
  const id = "c" + index;
  return `<div class="case">
 <div class="row"><label for="${id}">${index || $("cases").children.length > 1 ? "Input " + (index + 1) : "User input"}</label>
 <button type="button" class="quiet remove" aria-label="Remove case ${index + 1}">${icon("x")}</button></div>
 <textarea class="prompt" id="${id}" rows="3" maxlength="8000" required placeholder="What would a user ask your AI?">${esc(c.prompt)}</textarea>
 <div class="checks"><div><label for="${id}check">How to check</label><select class="check" id="${id}check">${Object.entries(
   checks,
 )
   .map(([k, v]) => `<option value="${k}"${chosen(k, c.check)}>${v}</option>`)
   .join("")}</select></div>
 <div class="expect"><label for="${id}value">Expected text</label><textarea rows="1" id="${id}value" class="expected" maxlength="12000">${esc(c.expected)}</textarea></div></div>
 <div class="columns">${mode === "live" ? "" : Array.from({ length: pair ? 2 : 1 }, (_, i) => `<div><label for="${id}text${i}">Answer ${letter(i)}</label><textarea class="paste${i}" rows="3" required maxlength="12000" id="${id}text${i}" placeholder="Paste the actual answer here">${esc(c.answers[i]?.text)}</textarea></div>`).join("")}</div></div>`;
}
function render(data = {}) {
  const cases = data.cases?.length ? data.cases : [emptyCase()];
  $("live").setAttribute("aria-pressed", mode === "live");
  $("paste").setAttribute("aria-pressed", mode === "paste");
  $("compare").innerHTML =
    icon(pair ? "x" : "compare") +
    (pair
      ? "Remove B"
      : mode === "live"
        ? "Compare models"
        : "Compare answers");
  $("variants").innerHTML =
    mode === "live"
      ? Array.from({ length: pair ? 2 : 1 }, (_, i) => {
          const v = data.variants?.[i];
          const selected = v?.provider || targets[i]?.name || targets[0]?.name;
          const missing = selected && !targets.some((p) => p.name === selected);
          return `<div class="variant"><label for="provider${i}">${tag(i)} Model</label><select id="provider${i}" required>
  ${!targets.length || missing ? '<option value="">Choose a connected provider</option>' : ""}
  ${targets.map((p) => `<option value="${p.name}"${chosen(selected, p.name)}>${names[p.name]} · ${esc(p.model)}</option>`).join("")}</select>
  <label for="system${i}">Instructions <small>Optional</small></label>
  <textarea id="system${i}" rows="2" maxlength="12000" placeholder="Describe how the AI should respond…">${esc(v?.instructions)}</textarea></div>`;
        }).join("")
      : "";
  $("amount").textContent = cases.length;
  $("cases").innerHTML = cases.map(drawCase).join("");
  document.querySelectorAll(".case").forEach((el, index) => {
    const check = el.querySelector(".check");
    const exp = el.querySelector(".expected");
    function change() {
      exp.required = needsValue(check.value);
      el.querySelector(".expect").hidden = !exp.required;
      el.querySelector(".expect label").textContent =
        check.value === "excludes"
          ? "Forbidden text"
          : check.value === "json_equal"
            ? "Expected JSON"
            : "Expected text";
      exp.placeholder =
        check.value === "json_equal" ? "JSON value" : "Case sensitive";
    }
    change();
    check.onchange = change;
    const remove = el.querySelector(".remove");
    remove.hidden = cases.length === 1;
    remove.onclick = () => {
      const d = read();
      d.cases.splice(index, 1);
      render(d);
      markChanged();
    };
  });
  $("add").disabled = cases.length >= 50;
  $("run").innerHTML =
    icon("play") +
    (mode === "paste"
      ? "Check answers"
      : targets.length
        ? "Run test"
        : "Add API key");
  $("hint").textContent =
    mode === "paste"
      ? "Checks run in this browser."
      : !targets.length
        ? "Connect a provider for live testing."
        : `${cases.length * (pair ? 2 : 1)} request${cases.length * (pair ? 2 : 1) > 1 ? "s" : ""} to selected models. Leave out sensitive data.`;
  $("run").formNoValidate = mode === "live" && !targets.length;
}
function markChanged() {
  changed = true;
  if (test) $("resultTitle").textContent = "Previous results";
}
$("editor").oninput = markChanged;
$("compare").onclick = () => {
  const data = read();
  pair = !pair;
  render(data);
  markChanged();
};
let variantsDraft = [],
  pasted = [];
function switchMode(next) {
  if (mode === next) return;
  const data = read();
  if (mode === "live") variantsDraft = data.variants;
  else pasted = data.cases;
  mode = next;
  if (mode === "live") data.variants = variantsDraft;
  else
    data.cases.forEach((c, i) => {
      if (pasted[i]?.prompt === c.prompt) c.answers = pasted[i].answers;
    });
  render(data);
  markChanged();
}
$("live").onclick = () => switchMode("live");
$("paste").onclick = () => switchMode("paste");
function addCase(prompt = "") {
  const data = read();
  if (data.cases.length >= 50) return toast("A test can have up to 50 cases.");
  if (prompt && data.cases.length === 1 && !data.cases[0].prompt.trim())
    data.cases[0].prompt = prompt;
  else data.cases.push({ ...emptyCase(), prompt });
  render(data);
  markChanged();
  $("c" + (data.cases.length - 1)).focus();
}
$("add").onclick = () => addCase();
$("import").onclick = () => {
  show(
    "Import test cases",
    `<form><p>Select a JSONL file with one object per line. Each line needs a prompt. Add a check, expected text and optional pasted answers.</p>
 <small>{"prompt":"…","check":"contains","expected":"…","answers":["…"]}</small>
 <p>Checks: ${Object.keys(checks).join(", ")}. Up to 50 cases or 1 MB. This replaces your inputs.</p>
 <input id="file" required type="file" accept=".jsonl,.ndjson,.txt">
 <div class="row"><button type="submit" class="primary">Import</button></div></form>`,
  );
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, async () => {
      const file = $("file").files[0];
      if (file.size > 1000000) throw Error("Choose a file under 1 MB.");
      const lines = (await file.text()).trim().split(/\r?\n/);
      if (lines.length > 50) throw Error("Import up to 50 cases at a time.");
      const cases = lines.map((line, i) => {
        try {
          const {
            prompt,
            check = "review",
            expected = "",
            answers = [],
          } = JSON.parse(line);
          if (
            typeof prompt !== "string" ||
            !prompt.trim() ||
            prompt.length > 8000 ||
            typeof expected !== "string" ||
            expected.length > 12000 ||
            typeof check !== "string" ||
            !Object.hasOwn(checks, check) ||
            !Array.isArray(answers) ||
            answers.length > 2 ||
            !answers.every((t) => typeof t === "string" && t.length <= 12000)
          )
            throw Error();
          return {
            prompt,
            expected,
            check,
            answers: answers.map((text) => ({ ...emptyAnswer(), text })),
          };
        } catch {
          throw Error(
            "Check the format and field lengths on line " + (i + 1) + ".",
          );
        }
      });
      const data = read();
      data.cases = cases;
      if (cases.some((c) => c.answers.length)) {
        mode = "paste";
        pair = cases.some((c) => c.answers.length === 2);
      }
      render(data);
      markChanged();
      modal.close();
    });
  };
};
function canonical(x) {
  if (Array.isArray(x)) return "[" + x.map(canonical).join(",") + "]";
  if (x !== null && typeof x === "object")
    return (
      "{" +
      Object.keys(x)
        .sort()
        .map((k) => JSON.stringify(k) + ":" + canonical(x[k]))
        .join(",") +
      "}"
    );
  return JSON.stringify(x);
}
function grade(c, a) {
  if (a.error) return "error";
  try {
    const pass = {
      exact: () => a.text === c.expected,
      contains: () => a.text.includes(c.expected),
      excludes: () => !a.text.includes(c.expected),
      json: () => {
        JSON.parse(a.text);
        return true;
      },
      json_equal: () =>
        canonical(JSON.parse(a.text)) === canonical(JSON.parse(c.expected)),
    }[c.check];
    return pass ? (pass() ? "pass" : "fail") : a.rating || "review";
  } catch {
    return "fail";
  }
}
function describe(v, i) {
  return v.provider
    ? names[v.provider] + " · " + v.model
    : "Answer " + letter(i);
}
function summarize(t, i) {
  const scores = t.cases.map((c) => grade(c, c.answers[i]));
  return ["pass", "fail", "review", "error"]
    .map((s) => [s, scores.filter((x) => x === s).length])
    .filter(([, n]) => n)
    .map(
      ([s, n]) =>
        n +
        " " +
        {
          pass: "passed",
          fail: "failed",
          review: "to review",
          error: "unavailable",
        }[s],
    )
    .join(" · ");
}
function results() {
  $("results").hidden = false;
  $("resultTitle").textContent = changed ? "Previous results" : "Results";
  $("save").hidden = !config.storage || !config.can_use_ai;
  $("save").disabled = saved;
  $("save").textContent = saved ? "Saved" : "Save test";
  $("report").innerHTML =
    `<div class="summary">${test.variants.map((v, i) => `<div>${tag(i)} <strong>${summarize(test, i)}</strong> <small>${esc(describe(v, i))}</small></div>`).join("")}</div>${test.cases
      .map(
        (c, index) => `<div class="result">
 <h3>${index + 1}. ${esc(c.prompt)}</h3><small>${checks[c.check]} ${needsValue(c.check) ? " · " + esc(c.expected) : ""}</small>
 <div class="columns">${c.answers
   .map((a, i) => {
     const score = grade(c, a);
     return `<div class="answer"><div class="row"><span>${tag(i)} <strong class="${score}">${{ pass: "Passed", fail: "Failed", error: "Unavailable", review: "Needs review" }[score]}</strong></span>
  <small>${a.elapsed === null ? "" : a.elapsed + " ms"} ${a.tokens === null ? "" : " · " + a.tokens + " tokens"}</small></div>
  <div class="output">${esc(a.error || a.text)}</div>
  ${a.review ? `<div class="review-note"><strong>AI review · ${esc(names[a.review.provider])}</strong><small>${esc(a.review.model)}</small><p>${esc(a.review.criteria)}</p><div class="output">${esc(a.review.assessment)}</div></div>` : ""}
  ${!a.error ? `<button data-review="${index},${i}">${icon("spark")} ${a.review ? "Review again" : "Review with AI"}</button>` : ""}
  <div class="row">${!a.error && c.check === "review" ? ["pass", "fail"].map((r) => `<button data-rate="${index},${i},${r}" aria-pressed="${a.rating === r}">${r === "pass" ? "Pass" : "Fail"}</button>`).join("") : ""}
  ${a.error ? `<button data-retry="${index},${i}">Retry</button>` : `<button data-copy="${index},${i}">Copy</button>`}</div></div>`;
   })
   .join("")}</div></div>`,
      )
      .join("")}
 <p class="notice">These checks apply to the cases above. Review correctness before using the answers.</p>
 <button id="discuss">${icon("spark")} Discuss results</button>`;
  for (const b of $("report").querySelectorAll("[data-rate]"))
    b.onclick = () => {
      const [c, i, r] = b.dataset.rate.split(",");
      const a = test.cases[c].answers[i];
      a.rating = a.rating === r ? "" : r;
      saved = false;
      results();
    };
  for (const b of $("report").querySelectorAll("[data-copy]"))
    b.onclick = () => {
      const [c, i] = b.dataset.copy.split(",");
      copy(test.cases[c].answers[i].text);
    };
  for (const b of $("report").querySelectorAll("[data-retry]"))
    b.onclick = () => run(b.dataset.retry.split(",").map(Number));
  for (const button of $("report").querySelectorAll("[data-review]"))
    button.onclick = () =>
      reviewAnswer(...button.dataset.review.split(",").map(Number));
  $("discuss").onclick = () => {
    if (changed)
      return toast("Run your edited test first to discuss the new results.");
    suggest(2);
  };
}
function reviewAnswer(index, i) {
  if (asking) return toast("Wait for the current answer first.");
  if (!targets.length) return providers();
  const c = test.cases[index],
    a = c.answers[i],
    v = test.variants[i];
  const first = targets.find((t) => t.name !== v.provider) || targets[0];
  show(
    "Review answer " + letter(i),
    `<form><p>Use your own criteria to check accuracy, tone or tricky edge cases. The reviewer receives this input, instructions and answer. Verify its advice before rating.</p>
 <label for="judge">Reviewer</label><select id="judge">${targets.map((t) => `<option value="${t.name}"${chosen(t.name, first.name)}>${names[t.name]} · ${esc(t.model)}</option>`).join("")}</select>
 <label for="criteria">What makes a good answer?</label>
 <textarea required maxlength="8000" id="criteria" rows="4" placeholder="Describe your requirements, exceptions and any facts to check…">${esc(a.review?.criteria || "")}</textarea>
 <small>One request to the selected reviewer. This assessment is advisory.</small>
 <div class="row"><button type="submit" class="primary">Review answer</button></div></form>`,
  );
  $("criteria").focus();
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, async () => {
      const target = targets.find((t) => t.name === $("judge").value);
      const criteria = $("criteria").value.trim();
      if (!criteria) throw Error("Enter your criteria first.");
      const res = await api("review", {
        provider: target.name,
        model: target.model,
        criteria,
        prompt: c.prompt,
        instructions: v.instructions,
        answer: a.text,
      });
      a.review = {
        criteria,
        provider: res.provider,
        model: res.model,
        assessment: res.text,
      };
      saved = false;
      modal.close();
      results();
      $("report")
        .querySelector(`[data-review="${index},${i}"]`)
        .scrollIntoView({ block: "center" });
    });
  };
}
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied.");
  } catch {
    toast("Copy unavailable. Select the text to copy it manually.");
  }
}

function busy(value) {
  running = value;
  for (const id of [
    "new",
    "library",
    "live",
    "paste",
    "compare",
    "fields",
    "run",
    "settings",
    "send",
    "question",
  ])
    $(id).disabled = value;
  $("stop").hidden = !value;
  $("run").hidden = value;
}
$("stop").onclick = () => controller?.abort();
$("editor").onsubmit = (e) => {
  e.preventDefault();
  if (mode === "live" && !targets.length) return providers();
  run();
};
async function run(retry) {
  if (running || asking) return;
  const data = retry ? test : read();
  for (const [i, c] of data.cases.entries()) {
    if (!c.prompt.trim()) return $("c" + i).focus();
    if (c.check === "json_equal") {
      try {
        canonical(JSON.parse(c.expected));
      } catch {
        toast("Enter valid expected JSON for case " + (i + 1) + ".");
        return $("c" + i + "value").focus();
      }
    }
    if (!needsValue(c.check)) c.expected = "";
  }
  const work = [];
  if (data.mode === "live") {
    for (const [index, c] of data.cases.entries())
      data.variants.forEach((v, i) => {
        if (!retry || (retry[0] === index && retry[1] === i))
          work.push({ c, v, i });
      });
  }
  if (work.length > 2 && !retry) {
    confirmAction(
      "Run " + work.length + " requests?",
      "Each case will go to the selected models. Provider usage limits and costs may apply.",
      async () => {
        modal.close();
        await execute(data, work, false);
      },
    );
    return;
  }
  await execute(data, work, !!retry);
}
async function execute(data, work, retry) {
  busy(true);
  $("results").hidden = true;
  controller = new AbortController();
  let done = 0;
  const progress = () => {
    $("progress").textContent =
      "Testing " + (done + 1) + " of " + work.length + "…";
  };
  try {
    if (work.length) progress();
    async function single({ c, v, i }) {
      try {
        if (controller.signal.aborted)
          throw new DOMException("Stopped", "AbortError");
        const res = await api(
          "test",
          { ...v, prompt: c.prompt },
          "POST",
          controller.signal,
        );
        const usage = res.attempts.at(-1).usage || {};
        c.answers[i] = {
          ...emptyAnswer(),
          text: res.text,
          elapsed: res.elapsed,
          tokens:
            usage.prompt_tokens != null && usage.completion_tokens != null
              ? usage.prompt_tokens + usage.completion_tokens
              : null,
        };
      } catch (e) {
        c.answers[i] = {
          ...emptyAnswer(),
          error:
            e.name === "AbortError"
              ? "Stopped. An in-flight request may still count toward usage."
              : e.message.slice(0, 300),
        };
      }
      done++;
      if (done < work.length) progress();
    }
    for (let i = 0; i < work.length; i += data.variants.length) {
      await Promise.all(work.slice(i, i + data.variants.length).map(single));
    }
    test = data;
    saved = false;
    if (!retry) changed = false;
    results();
    if (changed) $("resultTitle").textContent = "Previous results";
    $("resultTitle").focus({ preventScroll: true });
    $("results").scrollIntoView({ block: "start" });
  } finally {
    busy(false);
    $("progress").textContent = "";
    controller = null;
  }
}
function download(data) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = "aetheris-test.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function scored(data) {
  return {
    ...data,
    cases: data.cases.map((c) => ({
      ...c,
      answers: c.answers.map((a) => ({ ...a, outcome: grade(c, a) })),
    })),
  };
}
$("export").onclick = () => download(scored(test));
$("save").onclick = () => {
  show(
    "Save test",
    `<form><p>Save the inputs, instructions and results on this server. Chat stays in this tab.</p>
 <label for="title">Test name</label><input id="title" required maxlength="100" value="${esc((test.title || test.cases[0].prompt).slice(0, 80))}">
 <div class="row"><button class="primary" type="submit">Save</button></div></form>`,
  );
  $("title").select();
  $("body").querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    submit(e.currentTarget, async () => {
      const title = $("title").value.trim();
      if (!title) throw Error("Give the test a name.");
      await api("saved", { ...test, title });
      test.title = title;
      saved = true;
      $("save").disabled = true;
      $("save").textContent = "Saved";
      modal.close();
      toast("Saved to your tests.");
    });
  };
};
function reset(data) {
  test = data || null;
  turns = [];
  changed = false;
  saved = !!data;
  variantsDraft = [];
  pasted = [];
  mode = data?.mode || (targets.length ? "live" : "paste");
  pair = data?.variants.length === 2;
  $("results").hidden = true;
  render(data || {});
  clearChat();
  if (test) {
    results();
    if (
      test.variants.some(
        (v) =>
          v.provider &&
          v.model !== targets.find((t) => t.name === v.provider)?.model,
      )
    )
      toast(
        "Saved results keep their original models. Check the current selection before rerunning.",
      );
  }
}
function replaceTest(fn) {
  if (
    (test && !saved) ||
    changed ||
    turns.length ||
    $("question").value.trim()
  ) {
    confirmAction(
      "Replace current test?",
      "Unsaved edits, results and this chat will be cleared.",
      async () => {
        await fn();
      },
    );
  } else return fn();
}
$("new").onclick = () =>
  replaceTest(() => {
    reset();
    modal.close();
    $("c0").focus();
  });
async function library() {
  show("Saved tests", "<p>Loading…</p>");
  if (!config?.can_use_ai || !config.storage) {
    $("body").innerHTML =
      "<p>Saving requires agent access and workspace encryption. You can still export your results.</p>";
    return;
  }
  try {
    const rows = await api("saved");
    if (!modal.open) return;
    $("body").innerHTML = rows.length
      ? `<p>Your last 50 saved tests. Opening a test makes an editable copy.</p>` +
        rows
          .map(
            (r) =>
              `<div class="entry row"><div><strong>${esc(r.title)}</strong><small>${r.count} case${r.count === 1 ? "" : "s"} · ${new Date(r.created * 1000).toLocaleString()}</small></div><button data-open="${r.id}">Open</button><button class="danger" data-delete="${r.id}">Delete</button></div>`,
          )
          .join("")
      : "<p>Run a test and choose Save test to keep a copy here.</p>";
    for (const b of $("body").querySelectorAll("[data-open]"))
      b.onclick = () =>
        replaceTest(async () => {
          try {
            const data = await api("saved/" + b.dataset.open);
            location.hash = "tester";
            reset(data);
            modal.close();
            $("results").scrollIntoView();
          } catch (e) {
            $("feedback").textContent = e.message;
          }
        });
    for (const b of $("body").querySelectorAll("[data-delete]"))
      b.onclick = () =>
        confirmAction(
          "Delete saved test?",
          "This removes the saved copy permanently.",
          async () => {
            await api("saved/" + b.dataset.delete, null, "DELETE");
            await library();
          },
        );
  } catch (e) {
    $("feedback").textContent = e.message;
  }
}
$("library").onclick = library;
function privacy() {
  const first = $("preferred").value;
  const list = targets
    .slice()
    .sort((a, b) => Number(b.name === first) - Number(a.name === first));
  const active = $("fallback").checked ? list : list.slice(0, 1);
  $("privacy").textContent = active.length
    ? "Up to 6 recent exchanges and any attached test may go to " +
      active.map((p) => names[p.name]).join(", ") +
      ". Omit sensitive data."
    : "Add a key to use chat. Your test stays in the browser until you share or save it.";
}
$("preferred").onchange = $("fallback").onchange = privacy;
function clearChat() {
  turns = [];
  $("intro").hidden = false;
  $("thread").replaceChildren();
  $("memory").textContent = "";
  $("question").value = "";
  $("attach").checked = false;
}
$("clear").onclick = clearChat;
function suggest(index) {
  const data = read();
  const ready =
    data.cases.some((c) => c.prompt.trim()) ||
    data.variants.some((v) => v.instructions.trim());
  $("attach").checked = index === 2 ? !!test : ready;
  $("question").value = [
    ready
      ? "Write improved system instructions for this task. Return only the instructions."
      : "Help me write system instructions for an AI that ",
    ready
      ? "Write one realistic edge case for my task. Return only the user input."
      : "Suggest one difficult user input for an AI that ",
    test && !changed
      ? "Explain the results, point out any mistakes and suggest one concrete fix."
      : "How do I choose the right check for my test?",
  ][index];
  $("question").focus();
}
Array.from($("suggestions").children).forEach(
  (b, i) => (b.onclick = () => suggest(i)),
);
function message(text, mine = false) {
  const div = document.createElement("div");
  div.className = "message" + (mine ? " mine" : "");
  div.innerHTML = `${mine ? "" : "<strong>Aetheris</strong>"}<div class="bubble">${esc(text)}</div>`;
  $("thread").append(div);
  bottom();
  return div;
}
function bottom() {
  $("feed").scrollTop = $("feed").scrollHeight;
}
function action(parent, label, fn) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.onclick = () => {
    if (!running) fn();
  };
  parent.append(b);
}
function offer(div, res) {
  const row = document.createElement("div");
  row.className = "row";
  div.append(row);
  action(row, "Copy", () => copy(res.text));
  action(row, "Add as case", () => {
    if (res.text.length > 8000)
      return toast("Shorten this answer to 8,000 characters first.");
    addCase(res.text);
  });
  if (targets.length)
    action(row, "Use as instructions", () => {
      if (mode === "paste") switchMode("live");
      if ($("system0").value && !pair) $("compare").click();
      const field = $(pair ? "system1" : "system0");
      const apply = () => {
        field.value = res.text;
        markChanged();
        modal.close();
        field.focus();
      };
      if (field.value)
        confirmAction(
          "Replace instructions?",
          "Replace the instructions for " +
            (pair ? "B" : "A") +
            " with this answer?",
          apply,
        );
      else apply();
    });
}
$("question").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("chat").requestSubmit();
  }
};
$("chat").onsubmit = async (e) => {
  e.preventDefault();
  if (asking || running) return;
  const question = $("question").value.trim();
  if (!question) return $("question").focus();
  if (!targets.length) return providers();
  let context = "";
  if ($("attach").checked) {
    context = JSON.stringify(test && !changed ? scored(test) : read());
    if (context.length > 24000)
      return toast(
        "The attachment is too large. Use fewer cases or uncheck Include current test.",
      );
  }
  asking = true;
  const locked = [
    "send",
    "question",
    "preferred",
    "fallback",
    "clear",
    "new",
    "library",
    "run",
    "settings",
    "attach",
  ];
  locked.forEach((id) => ($(id).disabled = true));
  $("intro").hidden = true;
  $("question").value = "";
  const mine = message(question, true);
  if (context)
    mine.insertAdjacentHTML(
      "beforeend",
      `<small>Included ${test && !changed ? "test and results" : "current inputs"}</small>`,
    );
  const waiting = message("Thinking…");
  $("send").textContent = "Sending…";
  try {
    const res = await api("ask", {
      question,
      preferred: $("preferred").value || null,
      fallback: $("fallback").checked,
      history: turns,
      context,
    });
    turns = [...turns, { question, answer: res.text }].slice(-6);
    $("memory").textContent = turns.length + " / 6 remembered";
    waiting.remove();
    const reply = message(res.text);
    reply.insertAdjacentHTML(
      "beforeend",
      `<small>${esc(trail(res.attempts))} · ${esc(res.model)}</small>`,
    );
    offer(reply, res);
  } catch (err) {
    waiting.remove();
    const failed = message(err.message);
    failed.classList.add("error");
    $("question").value = question;
  } finally {
    asking = false;
    locked.forEach((id) => ($(id).disabled = false));
    $("send").innerHTML = "Send " + icon("send");
    $("question").focus({ preventScroll: true });
    bottom();
  }
};
async function initialize() {
  await settings();
  reset();
  AppView.start();
}
initialize().catch((e) => {
  if (e.status === 401) return login();
  $("notice").hidden = false;
  $("notice").textContent = e.message + " Reload to retry.";
  $("appStatus").textContent = $("notice").textContent;
});
