// Compare the actual distributed texts, not just a package's SPDX identifier.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const read = file => fs.readFileSync(path.join(__dirname, file), "utf8").replace(/\r\n/g, "\n").trim();
const notices = read("../../THIRD_PARTY_NOTICES.txt");
const {packages} = require("./package-lock.json");
const dependencies = require("./package.json").dependencies;
assert.deepEqual(packages[""].dependencies, dependencies);
for (const [key, entry] of Object.entries(packages)) {
  if (!key || entry.dev) continue;
  const name = key.slice("node_modules/".length);
  assert.equal(dependencies[name], entry.version, `Review new runtime dependency: ${key}`);
  assert.equal(JSON.parse(read(key + "/package.json")).version, entry.version);
  const license = read(key + (name === "jsonc-parser" ? "/LICENSE.md" : "/LICENSE"));
  const section = `${name} ${entry.version}\n${"-".repeat(48)}\n\n${license}`;
  assert.ok(notices.includes(section), `Missing or changed license: ${name} ${entry.version}`);
}
