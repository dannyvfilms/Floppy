import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

const { labelsFromIssueBody } = createRequire(import.meta.url)("../.github/scripts/issue-labels.cjs");

const feature = (a) => `### What does your request primarily relate to?\n\n${a}\n\n### What would you like Floppy to do?\n\nx`;
const bug = (a) => `### What went wrong?\n\nx\n\n### Where did this happen?\n\n${a}\n\n### Floppy version\n\nv1`;

test("every feature category maps to its label", () => {
  const cases = {
    "Interface & Usability — Appearance, navigation, sorting and filtering": "interface",
    "Tracking & Media Management — Progress, ratings, notes and collections": "tracking",
    "Integrations & Data Sources — External services, metadata, imports and sync": "integration",
    "Performance & Technical — Speed, resources, deployment, API and MCP": "technical",
  };
  for (const [answer, label] of Object.entries(cases)) assert.deepEqual(labelsFromIssueBody(feature(answer)), [label]);
});

test("every bug platform maps to its label", () => {
  const cases = {
    "Web browser": "web",
    "iOS app": "ios",
    "Android app": "android",
    "Integration or background activity": "integration",
    "Server or installation": "server",
  };
  for (const [answer, label] of Object.entries(cases)) assert.deepEqual(labelsFromIssueBody(bug(answer)), [label]);
});

test("other, multiple, unknown, missing and legacy answers add nothing", () => {
  for (const a of ["Other / Not Sure", "Multiple platforms", "Something new", "", "_No response_"]) {
    assert.deepEqual(labelsFromIssueBody(feature(a)), []);
    assert.deepEqual(labelsFromIssueBody(bug(a)), []);
  }
  assert.deepEqual(labelsFromIssueBody(null), []);
  assert.deepEqual(labelsFromIssueBody("**Describe the solution you'd like**\nstuff"), []);
});

test("CRLF bodies and plain-hyphen separators still match", () => {
  assert.deepEqual(labelsFromIssueBody(feature("Performance & Technical - Speed").replace(/\n/g, "\r\n")), ["technical"]);
});

const { classifyIssueBody } = createRequire(import.meta.url)("../.github/scripts/issue-labels.cjs");

test("form-shaped bodies from scripts get the base label, Type and category", () => {
  assert.deepEqual(classifyIssueBody(bug("Integration or background activity")), { type: "Bug", labels: ["bug", "integration"] });
  assert.deepEqual(classifyIssueBody(bug("Other / Not Sure")), { type: "Bug", labels: ["bug"] });
  assert.deepEqual(classifyIssueBody(feature("Interface & Usability — x")), { type: "Feature", labels: ["enhancement", "interface"] });
});

test("bodies without form headings get nothing", () => {
  assert.deepEqual(classifyIssueBody("### Describe the bug\n\nold form"), { type: null, labels: [] });
  assert.deepEqual(classifyIssueBody(null), { type: null, labels: [] });
});

const { needsTitleFix, hasBuildIdentity, needsVersionFix } = createRequire(import.meta.url)("../.github/scripts/issue-quality.cjs");

test("meaningful short and historical false-positive titles pass", () => {
  for (const title of ["[Feature Request] Gonic Integration","[Feature Request] Auto Update!","[Feature Request] Network View Option","[Feature Request] Media Status Colors","[Feature Request] Editing existing Collection-Entrys","[BUG] Audiobookshelf Integration Issue","[BUG] Conflicting migrations","[BUG] Slow performance","[Feature Request] Favourites ❤️","[BUG] UI","[BUG] 500"]) assert.equal(needsTitleFix(title), false, title);
});
test("only empty or clearly placeholder titles fail", () => {
  for (const title of ["[BUG]","[Feature Request] ","[BUG] error in logs","[BUG] not working","[BUG] Test","...","[BUG] help"]) assert.equal(needsTitleFix(title), true, title);
});
const goodIdentities = ["Version: v26.11.26-4-g4a61a7ac0 | Commit: 4a61a7a","VERSION=v26.11.26\nCOMMIT_SHA=4a61a7ac009f132be6510343a8c072fb64526e80","[entrypoint] Floppy runtime: version=v26.11.26 commit=4a61a7a hostname=x"];
test("build identities accept UI, CLI and runtime logs, not moving tags", () => {
  for (const value of goodIdentities) assert.equal(hasBuildIdentity(value), true, value);
  for (const value of ["latest","release","v26.11.26","Not sure","Version: latest | Commit: 4a61a7a","Version: v26.11.26 | Commit: unknown","Version: v26.11.26 | Commit: 123"]) assert.equal(hasBuildIdentity(value), false, value);
});
const bugBody = (x,heading="Floppy version & commit",logs="n/a")=>`### What went wrong?\n\nBug\n\n### ${heading}\n\n${x}\n\n### Logs & diagnostics\n\n${logs}`;
test("version checks target new bug forms and already flagged reports", () => {
  assert.equal(needsVersionFix({body:bugBody("latest")}, "opened"), true);
  assert.equal(needsVersionFix({body:bugBody(goodIdentities[0])}, "opened"), false);
  assert.equal(needsVersionFix({body:bugBody("latest", "Floppy version & commit", goodIdentities[2])}, "opened"), false);
  assert.equal(needsVersionFix({body:bugBody("latest", "Floppy version")}, "edited"), false);
  assert.equal(needsVersionFix({body:bugBody("latest", "Floppy version"), labels:[{name:"needs-version-info"}]}, "edited"), true);
  assert.equal(needsVersionFix({body:"### What would you like Floppy to do?\n\nAdd something"}, "opened"), false);
  assert.equal(needsVersionFix({body:bugBody("latest", "Floppy version")}, "opened"), true);
  assert.equal(needsVersionFix({body:bugBody(goodIdentities[0]), labels:[{name:"needs-version-info"}]}, "edited"), false);
});
