// Conservative issue intake checks; avoid arbitrary title length limits.
const { answerFor } = require("./issue-labels.cjs");

function needsTitleFix(title) {
  const normalized = String(title || "").replace(/^\s*\[(bug|feature request|enhancement|question)\]\s*/i, "").trim().replace(/[.!?]+$/, "").trim();
  return !/[\p{L}\p{N}]/u.test(normalized) || /^(?:bugs?|broken|errors?|issues?|problems?|help|not working|doesn['’]?t work|crash(?:es)?|fix|request|feature(?: request)?|test(?:ing)?|title|placeholder|error in logs|something went wrong|asdf|dsa)$/i.test(normalized);
}

function hasBuildIdentity(answer) {
  const value = String(answer || "").replace(/\x60/g, "");
  const version = /(?:^|\s)(?:version\s*[:=]\s*)?(v?\d+\.\d+\.\d+(?:[-+][a-z0-9.+-]+)?|dev)(?=\s|\||$)/im;
  const commit = /(?:^|[\s|])commit(?:_sha)?\s*[:=]\s*[a-f0-9]{7,40}(?=\s|\||$)/im;
  return version.test(value) && commit.test(value);
}

function needsVersionFix(issue, action, previousBody) {
  const current = answerFor(issue.body, "Floppy version & commit");
  const legacy = answerFor(issue.body, "Floppy version");
  const wasNewForm = answerFor(previousBody, "Floppy version & commit") !== null;
  const flagged = (issue.labels || []).some(l => l.name === "needs-version-info");
  const isBugForm = answerFor(issue.body, "What went wrong?") !== null;
  if (!isBugForm && !flagged) return false;
  if (current === null && !wasNewForm && !flagged && action !== "opened") return false;
  const logs = answerFor(issue.body, "Logs & diagnostics") || "";
  const runtimeLines = logs.split("\n").filter(line => line.includes("Floppy runtime:"));
  return !hasBuildIdentity(current ?? legacy) && !runtimeLines.some(hasBuildIdentity);
}

module.exports = { needsTitleFix, hasBuildIdentity, needsVersionFix };
