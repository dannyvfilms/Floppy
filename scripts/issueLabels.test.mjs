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
const goodIdentities = ["Version: v26.11.26-4-g4a61a7ac0 | Commit: 4a61a7a","VERSION=v26.11.26\nCOMMIT_SHA=4a61a7ac009f132be6510343a8c072fb64526e80","[entrypoint] Floppy runtime: version=v26.11.26 commit=4a61a7a hostname=x","v26.11.26","26.11.26","4a61a7a","Commit: 4a61a7a","Version: latest | Commit: 4a61a7a","Version: v26.11.26 | Commit: unknown","Version: v26.11.26 | Commit: 123","COMMIT_SHA=4a61a7ac009f132be6510343a8c072fb64526e80","ghcr.io/dannyvfilms/floppy:26.11.26","v26.11.26-4-g4a61a7ac0","**Commit:** 4a61a7a"];
const missingIdentities = ["latest","release","latest-bundled","release-bundled","Not sure","dev","Version: dev | Commit: unknown","Version: latest | Commit: 123","_No response_","n/a","unknown",""];
test("either a concrete version or commit passes; moving tags alone do not", () => {
  for (const value of goodIdentities) assert.equal(hasBuildIdentity(value), true, value);
  for (const value of missingIdentities) assert.equal(hasBuildIdentity(value), false, value);
});
test("version checks accept partial evidence in forms and agent-created bugs", () => {
  for (const [issue, action, previousBody, expected] of [
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nlatest\n\n### Logs & diagnostics\n\nn/a"
    },
    "opened",
    null,
    true
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nv26.11.26\n\n### Logs & diagnostics\n\nn/a"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\n4a61a7a\n\n### Logs & diagnostics\n\nn/a"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nlatest\n\n### Logs & diagnostics\n\n[entrypoint] Floppy runtime: version=v26.11.26 commit=unknown"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nlatest\n\n### Logs & diagnostics\n\n[entrypoint] Floppy runtime: version=dev commit=4a61a7a hostname=x"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nlatest\n\n### Logs & diagnostics\n\nRedis version 8.0.1"
    },
    "opened",
    null,
    true
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version\n\nlatest\n\n### Logs & diagnostics\n\nn/a"
    },
    "edited",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version\n\nlatest\n\n### Logs & diagnostics\n\nn/a",
      "labels": [
        {
          "name": "needs-version-info"
        }
      ]
    },
    "edited",
    null,
    true
  ],
  [
    {
      "body": "### What would you like Floppy to do?\n\nAdd something"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version\n\nlatest\n\n### Logs & diagnostics\n\nn/a"
    },
    "opened",
    null,
    true
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\n4a61a7a\n\n### Logs & diagnostics\n\nn/a",
      "labels": [
        {
          "name": "needs-version-info"
        }
      ]
    },
    "edited",
    null,
    false
  ],
  [
    {
      "title": "[BUG] startup fails",
      "body": "Unable to start Floppy."
    },
    "opened",
    null,
    true
  ],
  [
    {
      "title": "[BUG] startup fails",
      "body": "Running Floppy v26.11.26 and startup fails."
    },
    "opened",
    null,
    false
  ],
  [
    {
      "title": "[BUG] startup fails",
      "body": "**Floppy commit:** 4a61a7a"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "title": "[BUG] startup fails",
      "body": "Image: ghcr.io/dannyvfilms/floppy:26.11.26"
    },
    "opened",
    null,
    false
  ],
  [
    {
      "title": "[Feature Request] X",
      "body": "Please add X",
      "labels": [
        {
          "name": "enhancement"
        }
      ]
    },
    "opened",
    null,
    false
  ],
  [
    {
      "body": "No version available",
      "type": {
        "name": "Bug"
      }
    },
    "opened",
    null,
    true
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\n"
    },
    "edited",
    null,
    true
  ],
  [
    {
      "body": "### What went wrong?\n\nBug\n\n### Floppy version & commit\n\nlatest\n\n### Logs & diagnostics\n\nn/a",
      "labels": [
        {
          "name": "bug"
        }
      ]
    },
    "edited",
    null,
    true
  ],
  [
    {
      "title": "[BUG] error",
      "body": "Issue with Redis version 8.0.1"
    },
    "opened",
    null,
    true
  ]
]) {
    assert.equal(needsVersionFix(issue, action, previousBody), expected, JSON.stringify(issue));
  }
});
