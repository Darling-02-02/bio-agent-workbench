# geng-skills and daily digest integration

Vendored from https://github.com/HoneyMeta/geng-skills at
`daa8fc5c95358a24abab1c30dc3b06c3b91abe55` (MIT).
Only LICENSE, SKILL.md, requirements.txt, references and scripts are included:
27 runtime files, 725,707 bytes, without Python caches.

The actual upstream interface is `geng_check.py data --input FILE --out findings.json`,
`images --input FILE --out-dir DIR`, and `report --findings FILE --out report.html`.
There is no upstream refs-only flag; the adapter filters reference findings before
generating a refs-only report. Online verification is opt-in via `--verify-refs`.
The audit timeout covers the combined subprocess work. Frozen execution dispatches
through `run_server.py --geng-cli`, because the backend executable is not a Python interpreter.
Optional PDF auditing requires modern PyMuPDF (`pip install PyMuPDF`); the normal
TUNA install hint covers the other optional parsers. PyInstaller includes pymupdf
when installed on the build machine and retains the explicit ML runtime exclusions.

All routes are registered from `app/literature_tools.py` by `app/main.py` before
the static frontend mount. Journal catalog responses are arrays of `{id,label,journals}`.
Audit artifacts are filename strings; download with the authenticated run file endpoint.
Signals serialize `stat` as a string for the existing frontend. Config secrets are
omitted from responses and replaced with `_set` booleans and `_masked` previews.
Blank secrets preserve stored values; `clear_wechat_mp_secret: true` and
`clear_webhook_target: true` explicitly clear them.

The 60-second scheduler uses the host's local date/time. It creates at most one
scheduled issue per user/day in the single backend process, and skips a day that
already has a manually generated issue. It runs only while the backend is running.
Push results are persisted; failed automatic pushes are visible in issue history
and can be retried manually. Official-account push creates a draft, not a public post.
Robot URLs must use their corresponding official HTTPS platform domain.

Validation: `C:\Python313\python.exe -m pytest tests -q` completed with
132 passed, 23 subtests passed, and 5 existing deprecation warnings.
New tests cover a real tiny LaTeX audit, authorization/path guards, skill registration,
PubMed retry, inline HTML escaping, secret preservation/masking, mocked platform
pushes and scheduler duplicate suppression. No live push, PyInstaller build or
real-account credential validation was performed.
