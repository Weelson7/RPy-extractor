// SEARCH > WHO USES IT (doc 6.10): from a search hit to the code that refers to it and the
// constants in the instructions beside that code, each ready for a patch set (doc 18.8). The
// executable is only read; the answer is kept in the workspace's .search/.
import { api } from "../api.js";
import { h, fill, btn, panel, badge, kv, toast, toastErr, prefInput as input, errorBox, busy, table } from "../ui.js";

const hex = (n) => `0x${Number(n).toString(16)}`;
const label = (id, text) => h("label", { class: "lbl", for: id }, text);
const lines = (text) => h("pre", { class: "mono small" }, text);

/** The panel for one hit: `ask` is {target, file, text} (a text hit) or {target, file, at}. */
export function refsPanel(tag, ask) {
  const value = input("rf-value", "the value it has now, e.g. 20", "rfValue");
  const to = input("rf-to", "the value you want, e.g. 128", "rfTo");
  const out = h("div", {});
  const run = async () => {
    try { fill(out, shown(await api.refs({ ...ask, value: value.value.trim(), to: to.value.trim() }))); }
    catch (err) { fill(out, errorBox(err, "WHO USES IT FAILED")); }
  };
  const find = btn("FIND", (e) => busy(e.currentTarget, run), "primary");
  const node = panel(`${tag}.E`, "WHO USES IT", badge("READ ONLY", "ok"),
    h("p", { class: "note" }, "From the words to the instruction: the code that refers to this string (or to these bytes), and the constants in the instructions around it. Give the value the setting has now to keep only the constants that hold it, and the value you want to get the finished patch entry."),
    kv("IN", h("code", { class: "mono path" }, ask.file || ask.target)),
    kv("LOOKING FOR", h("span", { class: "mono" }, ask.text ?? `the bytes at ${hex(ask.at)}`)),
    label("rf-value", "ONLY CONSTANTS EQUAL TO (OPTIONAL)"), h("div", { class: "row" }, value),
    label("rf-to", "CHANGE THEM TO (OPTIONAL)"), h("div", { class: "row" }, to),
    h("div", { class: "row" }, find), out);
  busy(find, run);
  return node;
}

/** A constant as a patch set entry: the AOB form when a unique signature was found. */
async function copyPatch(c) {
  const where = c.signature?.pattern ? { file: c.patch.file, pattern: c.signature.pattern, at: c.signature.at } : { file: c.patch.file, offset: c.patch.offset, original: c.patch.original };
  try {
    await navigator.clipboard.writeText(JSON.stringify({ ...where, patched: c.patch.patched || "" }, null, 1));
    toast(c.patch.patched ? "Patch entry copied: add it to a patch set's patches (PATCHING › PATCHES + MODS)." : "Patch entry copied: fill in \"patched\" and add it to a patch set's patches.", "ok");
  } catch (err) { toastErr(err, "copy failed: "); }
}

function constant(c) {
  const sign = c.distance > 0 ? "+" : "";
  const fits = c.fits === false ? `\n⚠ ${c.why}` : c.patch.patched ? `\n→ ${c.patch.patched}` : "";
  return lines(`${sign}${c.distance}  ${c.instruction}\n= ${c.value} (${c.size} byte(s) @ ${hex(c.offset)}: ${c.patch.original})${fits}`);
}

function shown(res) {
  const rows = [];
  for (const t of res.targets) for (const r of t.references) {
    const via = r.via === undefined ? "" : `\n(through the pointer @ ${hex(r.via)})`;
    const more = r.moreConstants ? `\n… ${r.moreConstants} more constant(s): give the value to pick` : "";
    const base = { string: lines(`${t.label}\n@ ${hex(t.offset)}`), ref: lines(`${r.kind} ${r.section || ""} ${hex(r.va ?? r.offset)}\n${r.instruction || r.unread || "a stored address"}${via}${more}`) };
    if (!(r.constants || []).length) rows.push({ ...base, constant: "—", act: "" });
    for (const c of r.constants || []) rows.push({ ...base, constant: constant(c), act: btn("COPY PATCH", () => copyPatch(c), "sm ghost", { title: c.signature?.pattern ? `signature ${c.signature.pattern}` : "offset form" }) });
  }
  return [h("div", { class: "row" }, badge(res.image, ""), badge(`${res.references} REFERENCE(S)`, res.references ? "ok" : "mute"), badge(`${res.constants} CONSTANT(S)`, res.constants ? "ok" : "mute")),
    ...res.unreferenced.map((u) => h("p", { class: "dim small" }, `${u.label} @ ${hex(u.offset)}: nothing refers to it by address`)),
    ...(res.warnings || []).map((w) => h("p", { class: "warn-text small" }, `⚠ ${w}`)),
    res.saved ? kv("SAVED", h("code", { class: "mono path" }, res.saved)) : null,
    rows.length ? table([{ key: "string", label: "WHAT" }, { key: "ref", label: "REFERRED TO BY" }, { key: "constant", label: "CONSTANT BESIDE IT" }, { key: "act", label: "" }], rows, { caption: "References and the constants beside them" })
      : h("p", { class: "dim" }, "No reference found.")];
}
