// Conservative issue intake checks; avoid arbitrary title length limits.
const { answerFor } = require("./issue-labels.cjs");

function needsTitleFix(title) {
  const normalized = String(title || "").replace(/^\s*\[(bug|feature request|enhancement|question)\]\s*/i, "").trim().replace(/[.!?]+$/, "").trim();
  return !/[\p{L}\p{N}]/u.test(normalized) || /^(?:bugs?|broken|errors?|issues?|problems?|help|not working|doesn['’]?t work|crash(?:es)?|fix|request|feature(?: request)?|test(?:ing)?|title|placeholder|error in logs|something went wrong|asdf|dsa)$/i.test(normalized);
}

function hasBuildIdentity(answer) {
  const value = String(answer || "").replace(/[`*_]/g, "");
  // In the dedicated version field, either an explicit version or a SHA is useful.
  const version = /(?:^|[^\w.])v?\d+\.\d+\.\d+(?:[-+][a-z0-9.+-]+)?(?=$|[^\w.])/i;
  const commit = /(?:^|[^a-z0-9])(?:commit(?:sha)?|sha)\s*[:=]?\s*[a-f0-9]{7,40}(?![a-z0-9])/i;
  const bareCommit = /^[a-f0-9]{7,40}$/im;
  return version.test(value) || commit.test(value) || bareCommit.test(value.trim());
}

function hasBuildIdentityInBody(body) {
  const value = String(body || "").replace(/[`*]/g, "");
  // Prefer explicit Floppy identity evidence outside its dedicated field:
  // startup logs, named version/commit lines, pinned image tags, or release strings.
  const lines = value.split(/\r?\n/);
  return lines.some(line => {
    if (/\bFloppy runtime:/i.test(line)) return hasBuildIdentity(line);
    if (/^\s*(?:[-+]\s+)?(?:Floppy\s+|installed\s+)?(?:version|commit(?:_sha)?|sha)\s*[:=]/i.test(line)) return hasBuildIdentity(line);
    if (/\bFloppy(?:\s+(?:version|build|commit))?\s*[:=]?\s+v?\d+\.\d+\.\d+/i.test(line)) return true;
    if (/\bv\d{2}\.\d{1,2}\.\d{1,2}(?:-bundled|-\d+-g[a-f0-9]{7,40})?\b/i.test(line)) return true;
    if (/\b(?:ghcr\.io\/dannyvfilms\/floppy|dannyvfilms\/floppy):v?\d+\.\d+\.\d+\b/i.test(line)) return true;
    return false;
  });
}

function needsVersionFix(issue, action, previousBody) {
  const current = answerFor(issue.body, "Floppy version & commit");
  const legacy = answerFor(issue.body, "Floppy version");
  const labels = (issue.labels || []).map(l => typeof l === "string" ? l : l.name);
  const flagged = labels.includes("needs-version-info");
  const bug = answerFor(issue.body, "What went wrong?") !== null ||
    /^\s*\[bug\]/i.test(issue.title || "") || labels.includes("bug") ||
    String(issue.type?.name || issue.type || "").toLowerCase() === "bug";
  if (!bug && !flagged) return false;
  // Do not nag legacy issues during unrelated edits.
  const newForm = /^### Floppy version & commit\s*$/m.test(String(issue.body || "")) ||
    /^### Floppy version & commit\s*$/m.test(String(previousBody || ""));
  if (!newForm && !flagged && action !== "opened") return false;
  return !hasBuildIdentity(current) && !hasBuildIdentity(legacy) && !hasBuildIdentityInBody(issue.body);
}

module.exports = { needsTitleFix, hasBuildIdentity, needsVersionFix };
