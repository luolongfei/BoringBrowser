// SPDX-License-Identifier: GPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import ts from "typescript";
import { parse } from "vue/compiler-sfc";
import { apiText } from "./src/apiText.ts";
import { appText } from "./src/appText.ts";
import { editorText } from "./src/editorText.ts";
import { viewText } from "./src/viewText.ts";

import { cookieText } from "./src/cookieText.ts";
import { proxyText } from "./src/proxyText.ts";
import { commonText } from "./src/commonText.ts";
import { resourceText } from "./src/resourceText.ts";
import { conflictText } from "./src/conflictText.ts";
import { tagFilterText } from "./src/tagFilterText.ts";
import { tagManagerText } from "./src/tagManagerText.ts";
import { organizeText } from "./src/organizeText.ts";
import { profileText } from "./src/profileText.ts";
const keys = new Map();
const placeholders = (s) => (s.match(/\{\w+\}/g) ?? []).sort();
for (const [name, entries] of Object.entries({
  apiText,
  profileText,
  organizeText,
  tagManagerText,
  tagFilterText,
  conflictText,
  resourceText,
  commonText,
  proxyText,
  cookieText,
  appText,
  editorText,
  viewText,
})) {
  for (const [key, translations] of Object.entries(entries)) {
    assert(!keys.has(key), `${key} appears in ${keys.get(key)} and ${name}`);
    keys.set(key, name);
    assert(Array.isArray(translations) && translations.length === 5, key);
    for (const translation of translations) {
      assert(typeof translation === "string" && translation.trim(), key);
      assert.deepEqual(
        placeholders(translation),
        placeholders(key),
        `${key} → ${translation}`,
      );
    }
  }
}

// These labels reach t() through a variable, a lookup or an activity record.
const labels = {
  "api.ts": ["modes", "policies", "messages"],
  "appearance.ts": ["themeOptions"],
  "Workspace.vue": ["pages"],
  "EnvironmentEditor.vue": ["tabs", "shortTabs", "languages"],
  "EnvironmentList.vue": ["state"],
  "App.vue": ["message"],
};

function expressions(filename, source) {
  if (!filename.endsWith(".vue")) return source;
  const { descriptor, errors } = parse(source, { filename });
  assert.deepEqual(errors, [], filename);
  const parts = [descriptor.script?.content, descriptor.scriptSetup?.content];
  function walk(node) {
    if (node.content?.content) parts.push(node.content.content);
    for (const prop of node.props ?? [])
      if (prop.exp) parts.push(prop.exp.content);
    node.children?.forEach(walk);
  }
  if (descriptor.template) walk(descriptor.template.ast);
  return parts.filter(Boolean).join(";\n");
}

const src = new URL("./src/", import.meta.url);
const missing = new Set();
for (const file of readdirSync(src)) {
  if (!/\.(ts|vue)$/.test(file) || file.endsWith("Text.ts")) continue;
  const code = expressions(file, readFileSync(new URL(file, src), "utf8"));
  const tree = ts.createSourceFile(
    file,
    code,
    ts.ScriptTarget.Latest,
    false,
    ts.ScriptKind.TS,
  );
  function check(node, direct = false) {
    if (!node) return;
    if (ts.isConditionalExpression(node)) {
      check(node.whenTrue, direct);
      check(node.whenFalse, direct);
      return;
    }
    if (
      ts.isStringLiteralLike(node) &&
      node.text &&
      (direct || /\p{Script=Han}/u.test(node.text)) &&
      !keys.has(node.text)
    )
      missing.add(`${file} → ${node.text}`);
    ts.forEachChild(node, check);
  }
  function visit(node) {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
      const name = node.expression.text;
      if (["t", "feedback", "record"].includes(name))
        check(node.arguments[0], true);
      if (name === "run") check(node.arguments[2]);
    }
    if (
      (ts.isVariableDeclaration(node) || ts.isFunctionDeclaration(node)) &&
      labels[file]?.includes(node.name?.text)
    )
      check(node.initializer ?? node.body);
    ts.forEachChild(node, visit);
  }
  visit(tree);
}
assert.deepEqual([...missing], [], "Missing UI translations");
console.log(`Checked ${keys.size} translations across six locales.`);
