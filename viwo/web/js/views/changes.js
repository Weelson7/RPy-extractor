// RUNTIME > WHAT CHANGED (doc 6.9): snapshot the folders and registry keys an app keeps its
// settings in, change one setting in the running app, then see which file, which lines or bytes
// and which registry value are different. Only those places are read; the snapshot lives in the
// workspace (.changes/).
import { api } from "../api.js";
import { h, fill, btn, panel, badge, kv, toast, prefInput as input, errorBox, busy, table, openBtn } from "../ui.js";

const el = {};
const label = (id, text) => h("label", { class: "lbl", for: id }, text);

export function changesPanel(tag) {
  el.name = input("chg-name", "a name for this snapshot, e.g. before-limit", "chgName");
  el.folders = input("chg-folders", "folders, comma-separated: the app's own, its AppData one", "chgFolders");
  el.keys = input("chg-keys", "registry keys, comma-separated: HKCU\\Software\\Vendor\\App", "chgKeys");
  el.out = h("div", {});
  return panel(`${tag}.G`, "WHAT CHANGED", badge("READ ONLY", "ok"),
    h("p", { class: "note" }, "Find where an app keeps a setting: SNAPSHOT the places it may write to, change that one setting in the running app, then SHOW CHANGES. Each changed file is listed with its changed lines (a text file) or byte ranges (ready for a patch set), each registry value with its old and new data. Memory is not looked at: that is Cheat Engine's work above."),
    label("chg-name", "SNAPSHOT NAME"), h("div", { class: "row" }, el.name),
    label("chg-folders", "FOLDERS"), h("div", { class: "row" }, el.folders),
    label("chg-keys", "REGISTRY KEYS (WINDOWS)"), h("div", { class: "row" }, el.keys),
    h("div", { class: "row" }, btn("SNAPSHOT", (e) => busy(e.currentTarget, () => run("snap")), "primary"),
      btn("SHOW CHANGES", (e) => busy(e.currentTarget, () => run("diff")), ""), btn("LIST", (e) => busy(e.currentTarget, () => run("list")), "ghost")),
    el.out);
}

const said = (res) => (res.warnings || []).map((w) => h("p", { class: "warn-text small" }, `⚠ ${w}`));

function shown(action, res) {
  if (action === "list") {
    return res.snapshots.length ? table([{ key: "name", label: "NAME" }, { key: "taken", label: "TAKEN" }, { key: "where", label: "WHERE" }],
      res.snapshots.map((s) => ({ ...s, where: s.where.join(", ") })), { caption: "Snapshots" }) : h("p", { class: "dim" }, "No snapshot in this workspace yet.");
  }
  if (action === "snap") return [kv("FILES", String(res.files)), kv("REGISTRY VALUES", String(res.values)), kv("TAKEN", res.taken), said(res)];
  const files = res.files.map((f) => ({ what: f.what.toUpperCase(), file: `${f.folder}\\${f.file}`,
    detail: (f.lines?.length ? f.lines : (f.ranges || []).map((r) => `@0x${r.offset.toString(16)}: ${r.original} -> ${r.patched}`)).join("\n") || f.why || "" }));
  const values = res.values.map((v) => ({ what: v.what.toUpperCase(), file: `${v.key}\\${v.value}`, detail: `${v.old} -> ${v.new}` }));
  const rows = [...files, ...values];
  return [h("div", { class: "row" }, badge(`${res.files.length} FILE(S)`, res.files.length ? "warn" : "mute"), badge(`${res.values.length} VALUE(S)`, res.values.length ? "warn" : "mute"), openBtn(res.saved)),
    rows.length ? table([{ key: "what", label: "WHAT" }, { key: "file", label: "WHERE" }, { key: "detail", label: "CHANGE" }],
      rows.map((r) => ({ ...r, detail: h("pre", { class: "mono small" }, r.detail) })), { caption: `Changes since ${res.taken}` })
      : h("p", { class: "dim" }, `Nothing differs since ${res.taken}.`), said(res)];
}

async function run(action) {
  const name = el.name.value.trim();
  if (action !== "list" && !name) return toast("Name the snapshot first.", "warn");
  try {
    const res = await api.changes({ action, name, folders: el.folders.value, registry: el.keys.value });
    fill(el.out, shown(action, res));
  } catch (err) { fill(el.out, errorBox(err, `${action === "snap" ? "SNAPSHOT" : action === "diff" ? "SHOW CHANGES" : "LIST"} FAILED`)); }
}
