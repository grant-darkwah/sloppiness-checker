"use strict";

const $ = (id) => document.getElementById(id);
const RISKS = ["critical", "high", "medium", "low"];
const SURE = { certain: "", likely: "Likely.", possible: "This may be a false alarm, so check it first." };
let current = null; // the finished check being shown
let watching = ""; // the id of the check being followed
let risk = "all";

// Text from a project is only ever added as text, never as HTML.
function make(tag, options = {}, ...children) {
  const { className, text, ...rest } = options;
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  for (const [name, value] of Object.entries(rest)) element.setAttribute(name, value);
  element.append(...children.filter(Boolean));
  return element;
}

// Rules mark commands with backticks. Show those parts as code.
function prose(text) {
  return make("p", {}, ...text.split("`").map((part, index) => (index % 2 ? make("code", { text: part }) : part)));
}

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function show(id) {
  for (const main of document.querySelectorAll("main")) main.hidden = main.id !== id;
  $("again").hidden = id === "start";
}

async function ask(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("The checker isn't running. Start it again, then reload this page.");
  }
  const content = await response.json();
  if (!response.ok) throw Object.assign(new Error(content.error), { status: response.status });
  return content;
}

const send = (path, content = {}) =>
  ask(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Hygiene": "1" }, body: JSON.stringify(content) });

/* The form */

async function listChecks() {
  for (const { key, name, rules } of await ask("/api/checks")) {
    const box = make("input", { type: "checkbox", id: `check-${key}`, value: key, checked: "" });
    const list = make("ul", { id: `rules-${key}` }, ...rules.map((rule) =>
      make("li", { text: rule.tool ? `${rule.title} (${rule.tool} only)` : rule.title })));
    list.hidden = true;
    const more = make("button", { type: "button", className: "quiet", text: plural(rules.length, "check"),
      "aria-expanded": "false", "aria-controls": list.id, "aria-label": `Show the ${rules.length} checks in ${name}` });
    more.addEventListener("click", () => {
      list.hidden = !list.hidden;
      more.setAttribute("aria-expanded", String(!list.hidden));
    });
    $("checks").append(make("div", { className: "check" }, box, make("label", { for: box.id, text: name }), more, list));
  }
  $("checks").addEventListener("change", nameToggle);
}

const boxes = () => [...$("checks").querySelectorAll("input")];

function nameToggle() {
  $("toggle").textContent = boxes().every((box) => box.checked) ? "Clear all" : "Choose all";
}

$("toggle").addEventListener("click", () => {
  const all = boxes().every((box) => box.checked);
  for (const box of boxes()) box.checked = !all;
  nameToggle();
});

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("form-error").textContent = "";
  $("go").disabled = true;
  try {
    const { id } = await send("/api/jobs", {
      link: $("link").value,
      categories: boxes().filter((box) => box.checked).map((box) => box.value),
      supplied: $("supplied").value.split("\n"),
      lab_marks: $("lab-marks").checked,
    });
    location.hash = id;
  } catch (error) {
    $("form-error").textContent = error.message;
  }
  $("go").disabled = false;
});

/* Following a check */

function showProgress(job) {
  const steps = {
    waiting: "Waiting for another check to finish.",
    downloading: job.megabytes ? `Downloading a copy from GitHub: ${job.megabytes} MB so far.` : "Downloading a copy from GitHub.",
    checking: job.total ? `Running checks: ${job.done} of ${job.total} done.` : "Reading the files.",
  };
  $("working-name").textContent = job.name;
  if ($("working-step").textContent !== steps[job.state]) $("working-step").textContent = steps[job.state];
  if (job.state === "checking" && job.total) {
    $("bar").max = job.total;
    $("bar").value = job.done;
  } else {
    $("bar").removeAttribute("value");
  }
  show("working");
}

function showStopped(title, why) {
  $("stopped-title").textContent = title;
  $("stopped-why").textContent = why;
  show("stopped");
}

async function follow(id) {
  watching = id;
  while (watching === id) {
    let job;
    try {
      job = await ask(`/api/jobs/${id}`);
    } catch (error) {
      if (watching === id) showStopped(error.status === 404 ? "This check isn't here any more" : "Connection lost", error.message);
      return;
    }
    if (watching !== id) return;
    if (job.state === "done") return showResults(job);
    if (job.state === "cancelled") return showStopped("Check cancelled", "The downloaded copy has been deleted.");
    if (job.state === "failed") return showStopped(`${job.name} couldn't be checked`, job.error);
    showProgress(job);
    await new Promise((resolve) => setTimeout(resolve, 600));
  }
}

$("cancel").addEventListener("click", () => send(`/api/jobs/${watching}/cancel`).catch(() => {}));
$("retry").addEventListener("click", () => { location.hash = ""; });

/* Results */

function showResults(job) {
  current = job;
  risk = "all";
  const { result } = job;
  const total = RISKS.reduce((sum, name) => sum + result.counts[name], 0);
  $("name").textContent = `${job.name}: ${plural(total, "problem")}`;
  const facts = [`${plural(result.files_read, "file")} read`];
  if (result.commit) facts.push(`version ${result.commit.slice(0, 7)}`);
  if (job.branch) facts.push(`branch ${job.branch}`);
  if (result.tools.length) facts.push(`uses ${result.tools.join(" and ")}`);
  $("about").textContent = facts.join(", ");
  $("download").href = `/api/jobs/${job.id}/report`;
  const categories = [...new Set(result.problems.map((problem) => problem.category))].sort();
  $("category").replaceChildren(make("option", { value: "", text: "All" }), ...categories.map((name) => make("option", { value: name, text: name })));
  $("find").value = "";
  $("limit-list").replaceChildren(...result.limits.map((text) => make("li", { text })));
  for (const [id, lines] of [["not-counted", result.not_counted], ["to-confirm", result.to_confirm], ["dismissed", result.dismissed]]) {
    $(id).hidden = !lines.length;
    $(`${id}-list`).replaceChildren(...lines.map((text) => make("li", { text })));
  }
  $("trial").hidden = !result.trial.length;
  $("trial-means").textContent = result.trial_means;
  $("trial-problems").replaceChildren(...result.trial.map(drawProblem));
  drawMarks(result.marks || []);
  drawRisks(total);
  drawProblems();
  show("results");
  window.scrollTo(0, 0);
}

function drawMarks(marks) {
  const total = marks.reduce((sum, item) => sum + item.points, 0);
  $("marks").hidden = !marks.length;
  $("marks-title").textContent = `Lab marks lost so far (experimental): about ${total.toFixed(2)}`;
  $("marks-rows").replaceChildren(...marks.map((item) => make("tr", {},
    make("th", { scope: "row", text: item.category }),
    make("td", { text: `${item.level ? `${item.level} of 3` : "Nothing found"}${item.to_confirm ? `, but ${item.to_confirm} to confirm` : ""}` }),
    make("td", { text: item.points ? `−${item.points.toFixed(2)}` : "0.00" }),
    make("td", { text: item.not_checked }))));
}

function drawRisks(total) {
  const counts = { all: total, ...current.result.counts };
  $("risks").replaceChildren(...["all", ...RISKS].map((name) => {
    const button = make("button", { type: "button", "aria-pressed": String(risk === name) },
      make("span", { text: name === "all" ? "Everything" : name[0].toUpperCase() + name.slice(1) }), make("b", { text: counts[name] }));
    button.disabled = !counts[name];
    button.addEventListener("click", () => {
      risk = name;
      for (const other of $("risks").children) other.setAttribute("aria-pressed", String(other === button));
      drawProblems();
    });
    return button;
  }));
}

function wanted(problem) {
  const words = $("find").value.trim().toLowerCase();
  if (risk !== "all" && problem.risk !== risk) return null;
  if ($("category").value && problem.category !== $("category").value) return null;
  if (!words || `${problem.rule} ${problem.title}`.toLowerCase().includes(words)) return problem;
  const places = problem.places.filter((place) => `${place.path} ${place.message}`.toLowerCase().includes(words));
  return places.length ? { ...problem, places, count: places.length } : null;
}

function drawProblems() {
  const problems = current.result.problems.map(wanted).filter(Boolean);
  const places = problems.reduce((sum, problem) => sum + problem.count, 0);
  const none = current.result.problems.length ? "Nothing matches these filters." : "The checks you chose found no problems.";
  $("shown").textContent = problems.length ? `${plural(places, "problem")} of ${plural(problems.length, "kind")}` : none;
  const drawn = [];
  for (const name of RISKS) {
    const group = problems.filter((problem) => problem.risk === name);
    if (group.length) drawn.push(make("h2", { className: `group-title ${name}`, text: current.result.headings[name] }));
    drawn.push(...group.map((problem) => drawProblem(problem)));
  }
  $("problems").replaceChildren(...drawn);
  const first = $("problems").querySelector("details");
  if (first) first.open = true;
}

function drawProblem(problem) {
  const summary = make("summary", {}, make("span", { className: "title", text: problem.places[0].message }), make("span", { className: "sign" }),
    make("span", { className: "meta", text: `${problem.count > 1 ? `${plural(problem.count - 1, "more place")} like this. ` : ""}${problem.category}. ${problem.rule}` }));
  const left = problem.count - problem.places.length;
  const body = make("div", { className: "body" },
    make("div", { className: "fix" }, make("h3", { text: "Suggested fix" }), prose(problem.fix),
      make("h3", { text: "Why it matters" }), prose(problem.why),
      make("h3", { text: "What good looks like" }), prose(`${problem.title}.`)),
    ...problem.places.map(drawPlace),
    left > 0 && make("p", { className: "place", text: `And ${plural(left, "more place")}. The downloaded report lists them all.` }));
  return make("details", { className: "problem" }, summary, body);
}

function drawPlace(place) {
  const label = place.line ? `${place.path}:${place.line}` : place.path;
  const real = place.file && place.file !== "." && !place.file.startsWith("(");
  const where = real && current.result.commit ? make("a", { href: linkTo(place), target: "_blank", rel: "noopener noreferrer", text: label })
    : make("span", { text: real ? label : "Whole project" });
  const what = make("p", { className: "what", text: `${place.message}. ` },
    SURE[place.confidence] && make("span", { className: "sure", text: SURE[place.confidence] }));
  const also = place.also.length ? make("p", { className: "sure", text: `Also in ${place.also.join(", ")}` }) : null;
  const code = place.code.length ? make("pre", { className: "code", tabindex: "0", "aria-label": `Code at ${label}` }, ...place.code.map((line) =>
    make("span", { className: line.flagged ? "flagged" : "" }, make("i", { text: line.number }), line.text || " "))) : null;
  return make("div", { className: "place" }, make("p", { className: "where" }, where), what, also, code);
}

function linkTo(place) {
  const path = place.file.split("/").map(encodeURIComponent).join("/");
  const line = place.line && place.path === place.file ? `?plain=1#L${place.line}` : "";
  return `${current.url}/blob/${current.result.commit}/${path}${line}`;
}

$("category").addEventListener("change", drawProblems);
$("find").addEventListener("input", drawProblems);

/* Moving between pages: the address ends in the id of the check being shown */

function route() {
  const id = location.hash.slice(1);
  watching = "";
  if (/^[0-9a-f]{32}$/.test(id)) follow(id);
  else show("start");
}

window.addEventListener("hashchange", route);
listChecks().then(route).catch((error) => showStopped("The page couldn't load", error.message));
