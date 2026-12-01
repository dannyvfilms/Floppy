# Contributing

## Filing an issue

Use the issue forms at [New issue](https://github.com/dannyvfilms/Floppy/issues/new/choose).
They add the right labels and issue Type automatically.

If you file issues with a script, the GitHub API or a coding agent, it skips the
form. Use the form's exact headings (`### Heading`, then the answer) so triage
still works. Pick each dropdown answer from the form's options exactly.

Bug report (title starts `[BUG] `):

- `### What went wrong?`
- `### How can we reproduce it?`
- `### Where did this happen?` (Web browser, iOS app, Android app, Integration or background activity, Server or installation, Multiple platforms, Other / Not Sure)
- `### Floppy version & commit` (copy the installed version and commit; either is useful if both are unavailable)
- `### Database` (optional)
- `### Screenshots & additional context` (optional)
- `### Logs & diagnostics`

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

Floppy adds the `bug` or `enhancement` label, the Type and a category label from
these headings when the issue opens. Check logs for private data before sharing
them, and report security problems privately (see `SECURITY.md`).
