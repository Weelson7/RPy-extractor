// JOBS: job registry with state badges, detail, live event stream and cancel.
import { api } from "../api.js";
import { h, fill, btn, panel, badge, listItem, viewHead, empty, errorBox, toast, toastErr, logLine, fmtNum, emit, goBtn } from "../ui.js";

const STATE_KIND = { running: "live", queued: "warn", succeeded: "ok", failed: "err", cancelled: "mute" };
/** Job kind -> [name shown to people, view that runs it]; its tab code comes from the registry. */
export const KIND = { extract: ["EXTRACTION", "#extract"], survey: ["SURVEY", "#survey"], merge: ["MERGER BUILD", "#merger"],
  repack: ["PATCHED COPY", "#repack"], preflight: ["STARTUP CHECK", "#system"], install: ["TOOL INSTALL", "#system"],
  capture: ["CAPTURE", "#capture"], indexes: ["INDEXES UPDATE", "#system"], cleanup: ["CLEANUP", "#cleanup"],
  analyze: ["ANALYSIS", "#analysis"], search: ["SEARCH", "#search"], patch: ["PATCH SET", "#patches"], mod: ["MOD PACKAGE", "#patches"], dump: ["MEMORY DUMP", "#runtime"], trace: ["API TRACE", "#runtime"], hook: ["HOOK SCRIPT", "#runtime"], agent: ["RUNTIME AGENT", "#runtime"], record: ["AUDIO RECORDING", "#runtime"], profile: ["CPU PROFILE", "#runtime"] };
const kindName = (k) => KIND[k]?.[0] || String(k).toUpperCase();
const when = (j) => `${new Date(j.started * 1000).toLocaleTimeString()} · ${span(Number(j.elapsed || 0))}`;
/** 8.2 s, 3 min 20 s, 3 h 28 min: a duration as a person says it. */
const span = (s) => (s < 60 ? `${s.toFixed(1)} s` : s < 3600 ? `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s` : `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min`);
const human = (k) => k.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase();
const S = { list: [], sel: null, from: 0, timer: 0, busy: false };
const el = {};

export const stateBadge = (state) => badge(String(state).toUpperCase(), STATE_KIND[state] || "");

function mount(root) {
  el.list = h("div", { class: "joblist", role: "list" });
  el.head = h("div", {});
  el.events = h("pre", { class: "log events" });
  el.cancel = btn("CANCEL JOB", cancel, "danger", { hidden: true });
  el.count = h("span", { class: "mono dim" });
  root.append(
    viewHead(code("jobs"), "JOBS", "Every extraction, survey, merger build, patched copy and tool install runs as a job. Pick one to read its log and result.",
      btn("REFRESH", () => refresh(), "ghost")),
    h("div", { class: "jobs-grid" },
      panel(`${code("jobs")}.A`, "JOB REGISTRY", el.count, el.list),
      panel(`${code("jobs")}.B`, "JOB DETAIL", el.cancel, el.head, h("h4", { class: "sub-h" }, "// LOG"), el.events)));
  renderDetailEmpty();
}

function renderDetailEmpty() {
  el.head.replaceChildren(empty("NO JOB SELECTED", "Pick a job on the left to read its log and result."));
  el.events.replaceChildren();
  el.cancel.hidden = true;
}

/** `entering`: the view was just opened (the job chip leads here), so a running job is the one
 * shown, whatever was selected before; a refresh while the view stays open keeps the selection. */
async function refresh(entering = false) {
  if (S.busy) return;
  S.busy = true;
  try {
    S.list = (await api.jobs()).slice().reverse();
    const live = entering && S.list.find((j) => j.state === "running" || j.state === "queued");
    if (live && live.id !== S.sel) return pick(live.id);
    if (!S.sel && S.list.length) return pick(S.list[0].id); // the latest job opens by itself
    renderList();
    if (S.sel) await refreshDetail();
  } catch (err) {
    el.list.replaceChildren(errorBox(err, "JOBS UNAVAILABLE"));
  } finally {
    S.busy = false;
  }
}

function renderList() {
  el.count.textContent = `${S.list.length} TOTAL`;
  if (!S.list.length) {
    el.list.replaceChildren(empty("NO JOBS YET", "Jobs appear here when you extract, survey, build a merger video or a patched copy.",
      goBtn("#extract", "GO TO EXTRACT")));
    return;
  }
  el.list.replaceChildren(...S.list.map((j) => listItem(j.id === S.sel, () => pick(j.id), { title: `job ${j.id}` },
    h("span", { class: "kind" }, kindName(j.kind)), stateBadge(j.state),
    h("span", { class: "mono dim small" }, when(j)), h("span", { class: "mono dim ev" }, `${fmtNum(j.events)} events`))));
}

function pick(id) {
  S.sel = id;
  S.from = 0;
  el.events.replaceChildren();
  renderList();
  refreshDetail();
}

function facts(result) {
  if (!result || typeof result !== "object") return null;
  const rows = Object.entries(result).filter(([k, v]) => k !== "success" && (v === null || typeof v !== "object")).slice(0, 12);
  if (!rows.length) return null;
  return h("dl", { class: "facts" }, rows.map(([k, v]) => [h("dt", {}, human(k)), h("dd", { class: "mono" }, String(v))]));
}

async function refreshDetail() {
  const id = S.sel;
  try {
    const job = await api.job(id);
    const page = await api.events(id, S.from);
    if (id !== S.sel) return;
    const live = job.state === "running" || job.state === "queued";
    el.cancel.hidden = !live;
    fill(el.head,
      h("div", { class: "job-h" }, h("b", {}, kindName(job.kind)), stateBadge(job.state), h("span", { class: "mono dim small" }, when(job)),
        goBtn(KIND[job.kind]?.[1] || `#${job.kind}`, `OPEN ${KIND[job.kind] ? tab(KIND[job.kind][1].slice(1)) : kindName(job.kind)} →`, "sm ghost")),
      h("p", { class: "mono dim small" }, `job id ${job.id}`),
      job.error ? errorBox(job.error, `${kindName(job.kind)} ${String(job.state).toUpperCase()}`) : null,
      facts(job.result));
    const stick = el.events.scrollHeight - el.events.scrollTop - el.events.clientHeight < 40;
    S.from = page.next;
    page.events.forEach((e) => el.events.append(logLine(e.line, e.level)));
    if (!el.events.childNodes.length && !live) el.events.append(h("span", { class: "ln dim" }, "// this job wrote no log lines\n"));
    if (stick) el.events.scrollTop = el.events.scrollHeight;
  } catch (err) {
    el.head.replaceChildren(errorBox(err, "JOB UNAVAILABLE"));
  }
}

async function cancel() {
  if (!S.sel) return;
  try {
    await api.cancel(S.sel);
    toast("Cancellation requested — the job stops at its next checkpoint.", "warn");
    emit("jobs");
    refresh();
  } catch (err) { toastErr(err); }
}

function show() {
  refresh(true);
  clearInterval(S.timer);
  S.timer = setInterval(() => { if (!document.hidden) refresh(); }, 2000);
}

function hide() {
  clearInterval(S.timer);
}

import { registerView, code, tab } from "../registry.js";

registerView({ id: "jobs", arm: "global", order: 20, title: "JOBS", subtitle: "runs and their logs", strip: false, tag: "JOB", mount, show, hide });
