// Plugin options as form fields, one fieldset per plugin (EXTRACT, PATCHED COPY, ASSETS). A secret
// option is a password field whose value stays in the page only: never stored, never sent twice.
import { h, fill, badge } from "../ui.js";

/** One option's field; `store` holds the values (key -> value), `prefix` keeps ids unique per view. */
export function optionField(store, pid, opt, prefix = "opt") {
  const cur = store[opt.key] ?? opt.default ?? "";
  const id = `${prefix}-${pid}-${opt.key}`;
  const set = (v) => { store[opt.key] = v; };
  let input;
  if (opt.kind === "bool") input = h("input", { type: "checkbox", id, checked: Boolean(cur), onchange: (e) => set(e.target.checked) });
  else if (opt.kind === "choice") input = h("select", { class: "input", id, onchange: (e) => set(e.target.value) },
    (opt.choices || []).map((c) => h("option", { value: c, selected: c === cur }, c)));
  else input = h("input", { class: "input mono", id, value: String(cur), spellcheck: "false",
    type: opt.kind === "secret" ? "password" : opt.kind === "int" ? "number" : "text", autocomplete: opt.kind === "secret" ? "off" : null,
    oninput: (e) => set(opt.kind === "int" ? Number(e.target.value) : e.target.value) });
  return h("div", { class: `field ${opt.kind === "bool" ? "inline" : ""}` },
    h("label", { class: "lbl", for: id }, opt.label, opt.kind === "secret" ? badge("SECRET · NEVER STORED", "warn") : null), input);
}

/** The fieldsets of the plugins that have options; `values` plugin id -> {key: value}. */
export function optionSets(plugins, values, prefix = "opt") {
  return plugins.filter((p) => p.options?.length).map((p) => h("fieldset", { class: "optset" },
    h("legend", {}, `${p.name} OPTIONS`, p.tosSensitive ? badge("TOS-SENSITIVE", "warn") : null),
    p.options.map((o) => optionField((values[p.id] ||= {}), p.id, o, prefix))));
}

/** What a request carries (`pluginOptions`): each plugin's values that are set. */
export function chosen(plugins, values) {
  const out = {};
  for (const p of plugins) {
    const vals = Object.entries(values[p.id] || {}).filter(([, v]) => v !== "" && v != null);
    if (vals.length) out[p.id] = Object.fromEntries(vals);
  }
  return out;
}

/** The plugins whose pack or decode slots a repack plan uses (their options apply to the build). */
export function planPlugins(plugins, plan) {
  const slots = new Set((plan?.plan || []).flatMap((i) => [i.slot, ...(i.ways || []).map((w) => w.encoder)]));
  return plugins.filter((p) => (p.slots || []).some((s) => slots.has(s)));
}

/** `box` (a details element) holds the option fields of the plugins this plan packs or encodes with. */
export function planOptions(box, plugins, plan, values, prefix) {
  const list = planPlugins(plugins, plan).filter((p) => p.options?.length);
  box.hidden = !list.length;
  fill(box, h("summary", {}, `ENGINE OPTIONS · ${list.map((p) => p.name).join(", ")}`), optionSets(list, values, prefix));
}
