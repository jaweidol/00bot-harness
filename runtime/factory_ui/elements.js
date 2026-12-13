// Journal text and task names are data, including strings that look like markup.
export function el(tag, className = "", ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  for (const child of children) {
    if (child != null) node.append(child);
  }
  return node;
}

export function badge(text, tone = "neutral") {
  return el("span", `badge ${tone}`, text);
}

export function fmt(value) {
  return Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";
}

export function money(value) {
  if (!Number.isFinite(value)) return "—";
  if (value > 0 && value < 0.0001) return "< $0.0001";
  return "$" + value.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 4});
}

export function shortHash(hash) {
  return hash ? hash.slice(0, 8) : "—";
}
