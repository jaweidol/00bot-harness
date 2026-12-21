// Measure JavaScript and TypeScript functions and risky patterns without
// running project code. Input: JSON array of [suffix, source]. Output: JSON
// array of {functions, patterns}, or null for a file that does not parse.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { parse } from "@babel/parser";

const FUNCTIONS = new Set([
  "FunctionDeclaration",
  "FunctionExpression",
  "ArrowFunctionExpression",
  "ClassMethod",
  "ClassPrivateMethod",
  "ObjectMethod",
]);
const BRANCHES = new Set([
  "IfStatement",
  "ConditionalExpression",
  "ForStatement",
  "ForInStatement",
  "ForOfStatement",
  "WhileStatement",
  "DoWhileStatement",
  "CatchClause",
  "LogicalExpression",
]);
const BLOCKS = new Set([
  "IfStatement",
  "ForStatement",
  "ForInStatement",
  "ForOfStatement",
  "WhileStatement",
  "DoWhileStatement",
  "SwitchStatement",
  "TryStatement",
]);
const CLASSES = new Set(["ClassDeclaration", "ClassExpression"]);
const PROPERTY_TYPES = new Set(["ObjectProperty", "ClassProperty"]);
const SKIPPED_KEYS = new Set([
  "loc",
  "leadingComments",
  "trailingComments",
  "innerComments",
]);
const TS_SUFFIXES = new Set([".ts", ".tsx", ".mts", ".cts"]);
const JSX_SUFFIXES = new Set([".jsx", ".js", ".tsx"]);

function children(node) {
  const out = [];
  for (const [key, value] of Object.entries(node)) {
    if (SKIPPED_KEYS.has(key)) continue;
    const items = Array.isArray(value) ? value : [value];
    out.push(...items.filter((item) => item?.type));
  }
  return out;
}

// The same body whatever its indentation and line breaks, so a moved or
// renamed function is recognised.
function bodyDigest(text) {
  const words = text.split(/\s+/).filter(Boolean).join(" ");
  return createHash("sha256").update(words).digest("hex").slice(0, 16);
}

function keyName(key) {
  if (key?.type === "Identifier") return key.name;
  if (key?.type === "PrivateName") return key.id?.name ?? null;
  const literal = ["StringLiteral", "NumericLiteral"].includes(key?.type);
  return literal ? String(key.value) : null;
}

function branchWeight(node) {
  if (BRANCHES.has(node.type)) return 1;
  return node.type === "SwitchCase" && node.test ? 1 : 0;
}

// Returns cyclomatic complexity and the deepest block nesting of a function.
// An `else if` continues the level of its `if` instead of nesting deeper.
function measure(fn) {
  let complexity = 1;
  let nesting = 0;
  const elseIfs = new Set();
  const pending = [[fn.body, 0]];
  while (pending.length) {
    const [node, depth] = pending.pop();
    if (FUNCTIONS.has(node.type)) continue;
    complexity += branchWeight(node);
    const opens = BLOCKS.has(node.type) && !elseIfs.has(node);
    const next = opens ? depth + 1 : depth;
    nesting = Math.max(nesting, next);
    if (node.type === "IfStatement" && node.alternate?.type === "IfStatement") {
      elseIfs.add(node.alternate);
    }
    for (const child of children(node)) pending.push([child, next]);
  }
  return { complexity, nesting };
}

function parseSource(suffix, source) {
  const plugins = [];
  if (TS_SUFFIXES.has(suffix)) plugins.push("typescript");
  if (JSX_SUFFIXES.has(suffix)) plugins.push("jsx");
  return parse(source, {
    plugins,
    sourceType: "unambiguous",
    attachComment: false,
    errorRecovery: false,
  });
}

// An empty catch with an explanatory comment is a documented, deliberate
// ignore, as ESLint no-empty allows.
function isSwallowed(node, comments) {
  if (node.type !== "CatchClause" || node.body.body.length > 0) return false;
  const { start, end } = node.body;
  return !comments.some((c) => c.start >= start && c.end <= end);
}

function patternOf(node, comments) {
  if (isSwallowed(node, comments)) return "swallowed-exception";
  if (node.type === "DebuggerStatement") return "debugger";
  if (node.type === "TSAnyKeyword") return "ts.any";
  const isVar = node.type === "VariableDeclaration" && node.kind === "var";
  return isVar ? "js.var" : null;
}

class Inspector {
  constructor(source, comments) {
    this.source = source;
    this.comments = comments;
    this.functions = [];
    this.patterns = [];
    this.seen = new Map();
    this.names = new Map();
  }

  ownName(node) {
    const own = node.id?.name ?? keyName(node.key) ?? this.names.get(node);
    return own ?? "<anonymous>";
  }

  // Qualified by class or outer function; repeats get #2, #3 in source order.
  qualifiedName(path) {
    const name = path.join(".");
    const count = (this.seen.get(name) ?? 0) + 1;
    this.seen.set(name, count);
    return count > 1 ? `${name}#${count}` : name;
  }

  addFunction(node, scope) {
    const path = [...scope, this.ownName(node)];
    const { start, end } = node.loc;
    const body = this.source.slice(node.body.start, node.body.end);
    this.functions.push({
      name: this.qualifiedName(path),
      line: start.line,
      endLine: end.line,
      length: end.line - start.line + 1,
      params: node.params.length,
      ...measure(node),
      digest: bodyDigest(body),
    });
    return path;
  }

  innerScope(node, scope) {
    if (CLASSES.has(node.type)) return [...scope, node.id?.name ?? "<class>"];
    if (FUNCTIONS.has(node.type)) return this.addFunction(node, scope);
    return scope;
  }

  // A function without its own name takes the variable's or property's name.
  rememberName(node) {
    let value = null;
    let key = null;
    if (node.type === "VariableDeclarator") {
      value = node.init;
      key = node.id;
    } else if (PROPERTY_TYPES.has(node.type)) {
      value = node.value;
      key = node.key;
    }
    if (value && FUNCTIONS.has(value.type)) {
      this.names.set(value, keyName(key));
    }
  }

  visit(program) {
    const pending = [[program, []]];
    while (pending.length) {
      const [node, scope] = pending.pop();
      const inner = this.innerScope(node, scope);
      this.rememberName(node);
      const rule = patternOf(node, this.comments);
      if (rule) this.patterns.push([rule, node.loc.start.line]);
      // Reversed so the stack pops children in source order.
      for (const child of children(node).reverse()) {
        pending.push([child, inner]);
      }
    }
  }
}

function inspect([suffix, source]) {
  const file = parseSource(suffix, source);
  const comments = file.comments ?? [];
  const inspector = new Inspector(source, comments);
  inspector.visit(file.program);
  for (const comment of comments) {
    if (/@ts-ignore\b/.test(comment.value)) {
      inspector.patterns.push(["ts.ignore", comment.loc.start.line]);
    }
  }
  return { functions: inspector.functions, patterns: inspector.patterns };
}

function inspectOrNull(source) {
  try {
    return inspect(source);
  } catch {
    return null; // Unparsable: the caller records the file as a coverage gap.
  }
}

const sources = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(sources.map(inspectOrNull)));
