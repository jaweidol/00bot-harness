import { readFileSync } from "node:fs";
import { parse } from "@babel/parser";

function commanderChecks(program, report) {
  const constructors = new Set();
  const commands = new Map();
  const declarations = [];
  const create = (parent = null) => ({ parent, options: new Map(), positional: false });
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.source.value !== "commander") continue;
    for (const { imported, local } of statement.specifiers) {
      if (imported?.name === "Command") constructors.add(local.name);
      if (imported?.name === "program") commands.set(local.name, create());
    }
  }
  if (!constructors.size && !commands.size) return;

  function chain(node) {
    if (node?.type === "Identifier") return commands.get(node.name);
    if (node?.type === "NewExpression" && constructors.has(node.callee.name)) return create();
    if (node?.type !== "CallExpression" || node.callee.type !== "MemberExpression") return;
    const command = chain(node.callee.object);
    if (!command) return;
    const method = node.callee.property;
    if (method.name === "command") return create(command);
    if (method.name === "enablePositionalOptions") command.positional = node.arguments[0]?.value !== false;
    const version = method.name === "version" && node.arguments.length;
    if (version || method.name === "option" || method.name === "requiredOption") {
      const flags = version ? (node.arguments[1]?.value ?? "-V, --version") : node.arguments[0]?.value;
      if (typeof flags === "string") {
        for (const flag of flags.split(/[ ,|]+/).filter(part => part.startsWith("-"))) {
          command.options.set(flag, method.loc.start.line);
          declarations.push({ command, flag, line: method.loc.start.line });
        }
      }
    }
    return command;
  }

  for (const statement of program.body) {
    if (statement.type === "ExpressionStatement") chain(statement.expression);
    if (statement.type !== "VariableDeclaration") continue;
    for (const binding of statement.declarations) {
      const command = chain(binding.init);
      if (command && binding.id.type === "Identifier") commands.set(binding.id.name, command);
    }
  }
  for (const { command, flag, line } of declarations) {
    for (let parent = command.parent; parent; parent = parent.parent) {
      if (!parent.positional && parent.options.has(flag)) {
        report("js.commander-option-shadow", line, parent.options.get(flag));
        break;
      }
    }
  }
}

function inspect([suffix, source]) {
  const plugins = [];
  if ([".ts", ".tsx", ".mts", ".cts"].includes(suffix)) plugins.push("typescript");
  if ([".jsx", ".js", ".tsx"].includes(suffix)) plugins.push("jsx");
  const { program } = parse(source, { plugins, sourceType: "unambiguous", attachComment: false });
  const findings = [];
  const report = (rule, line, related = null) => findings.push([rule, line, related]);
  commanderChecks(program, report);
  const pending = [program];
  while (pending.length) {
    const node = pending.pop();
    if (node.type === "BinaryExpression" && ["==", "===", "!=", "!=="].includes(node.operator)) {
      if ([node.left, node.right].some(side => side.type === "Identifier" && side.name === "NaN")) {
        report("js.nan-comparison", node.loc.start.line);
      }
    }
    if (node.type === "ObjectExpression") {
      const seen = new Map();
      for (const property of node.properties) {
        if (property.type !== "ObjectProperty" || property.computed) continue;
        const key = property.key.name ?? String(property.key.value);
        const line = property.key.loc.start.line;
        if (seen.has(key)) report("duplicate-key", line, seen.get(key));
        seen.set(key, line);
      }
    }
    if (node.type === "CallExpression" && node.callee.type === "MemberExpression" && !node.callee.computed && node.arguments[0]?.async) {
      if (["filter", "find", "findIndex", "some", "every", "findLast", "findLastIndex"].includes(node.callee.property.name)) {
        report("js.async-predicate", node.loc.start.line);
      }
    }
    if (node.type === "AwaitExpression" && node.argument.type === "CallExpression" &&
        !node.argument.callee.computed && node.argument.callee.property?.name === "forEach" && node.argument.arguments[0]?.async) {
      report("js.await-foreach", node.loc.start.line);
    }
    for (const child of Object.values(node)) {
      if (Array.isArray(child)) {
        for (const item of child) if (item?.type) pending.push(item);
      } else if (child?.type) pending.push(child);
    }
  }
  return findings;
}

const sources = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(sources.map(source => {
  try { return inspect(source); }
  catch { return null; }
})));
