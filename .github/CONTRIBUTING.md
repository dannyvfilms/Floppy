# Contributing

## Filing an issue

Use the issue forms at [New issue](https://github.com/dannyvfilms/Floppy/issues/new/choose).
They add the right labels and issue Type automatically.

If you file issues with a script, the GitHub API or a coding agent, it skips the
form. The following checks are mandatory for **every issue**, including each
issue in a batch and issues filed through a remote connector without a checkout.

Before creating the issue, read the current
[bug report form](ISSUE_TEMPLATE/bug_report.yml) or
[feature request form](ISSUE_TEMPLATE/feature_request.yml). Use the form's exact
title prefix and headings (`### Heading`, then the answer) and copy each
dropdown answer exactly from the applicable YAML form, including its description
when present. Put research, implementation notes and acceptance criteria inside
the existing sections (use bold text or deeper headings for subsections).
Do not replace the form with a custom structure. Check for duplicates before
filing.

Bug report (title starts `[BUG] `):

- `### What went wrong?`
- `### How can we reproduce it?`
- `### Where did this happen?` (Web browser, iOS app, Android app, Integration or background activity, Server or installation, Multiple platforms, Other / Not Sure)
- `### Floppy version & commit` (copy the installed version and commit; either is useful if both are unavailable)
- `### Database` (optional)
- `### Screenshots & additional context` (optional)
- `### Logs & diagnostics`
- `### Diagnostics privacy acknowledgment` (include the form's checked acknowledgment only after actually reviewing shared diagnostics for private information and secrets)

Before filing a bug through an agent or script, retrieve the affected installation's
build identity if the reporter has not already supplied it. Check existing logs
(the `Floppy runtime:` startup line), screenshots or Settings > About. If you
have authorized access to the affected Docker host, run the read-only command in
[the bug report form](ISSUE_TEMPLATE/bug_report.yml), even if the container is stopped.
If you cannot retrieve the identity, ask the reporter for it before filing; if the
issue must be filed anyway, state what was checked and what remains unknown.
Never substitute the agent's local checkout, a remote branch HEAD, an assumed
release or a moving image tag for the reporter's installed build. Include any
verified fragment in the version field; the intake check only flags bugs when
neither a useful version nor commit is present.

Feature request (title starts `[Feature Request] `):

- `### What does your request primarily relate to?` (Interface & Usability, Tracking & Media Management, Integrations & Data Sources, Performance & Technical, Other / Not Sure)
- `### What would you like Floppy to do?`
- `### Additional context` (optional)

### Verify triage after creation

The [issue-form labeling workflow](workflows/issue-form-labels.yml) runs only
when an issue opens. It reads the form headings to assign the `bug` or
`enhancement` label, the issue Type and the applicable category label.
Editing a malformed issue later does not rerun this workflow.

The current mappings are defined in
[`issue-labels.cjs`](scripts/issue-labels.cjs). Check that file when filing
through an API; it is the source of truth, not a guessed label name.

- Bug report: Web browser → `web`; iOS app → `ios`; Android app → `android`;
  Integration or background activity → `integration`; Server or installation
  → `server`.
- Feature request: Interface & Usability → `interface`;
  Tracking & Media Management → `tracking`; Integrations & Data Sources →
  `integration`; Performance & Technical → `technical`.
- Multiple platforms and Other / Not Sure have no automatic category mapping.
  Use these only when they accurately describe the issue, not to avoid
  classification. Apply clearly applicable existing labels for multiple
  platforms when supported; do not invent labels or guess.

When the creation tool supports labels, explicitly include the existing
bug/feature and applicable category labels in the create request. Regardless,
fetch the newly created issue and check its actual body and labels.
If the workflow has not yet applied the expected category, add the correct
existing label directly. Correct malformed form fields on the same issue
and repair its labels; do not create a duplicate. Preserve unrelated labels
and maintainers' deliberate changes. Check the Type when the tool exposes it
and correct it if supported. Re-fetch after any correction.

Do not report issue filing as complete until this check passes for every
created issue. If a category genuinely has no mapping, or permissions/tool
limitations prevent a check or repair, explicitly report the issue number,
the missing information and why. Do not claim that a label or Type was set
without evidence.

Check logs for private data before sharing them, and report security problems
privately (see [SECURITY.md](../SECURITY.md)).
