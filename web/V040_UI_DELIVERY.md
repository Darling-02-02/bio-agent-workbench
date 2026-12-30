# v0.4.0-dev frontend and desktop delivery

Implemented the SOP catalog and parameter runner, multi-round reference plot reproduction, scientific report export, and desktop version bump. Existing template, code, Notebook, and chat reproduction actions remain available through the workshop mode buttons. Imported chat code and generated scripts open the code mode automatically.

## Exact source files created

- `web/src/components/BioPipelinesPanel.tsx`
- `web/src/components/AutoReproducePanel.tsx`
- `web/src/components/ExportReportModal.tsx`
- `web/src/components/scientificFiles.ts`
- `web/V040_UI_DELIVERY.md` (this report)

## Exact source files modified

- `web/src/components/CoderView.tsx`
- `web/src/components/ChatView.tsx`
- `web/src/styles.css`
- `desktop/installer/YcfsWorkbench.iss`
- `desktop/YcfsWorkbench/YcfsWorkbench.csproj`
- `desktop/YcfsWorkbench/Form1.cs`

The workspace already contained unrelated uncommitted changes. They were preserved, including existing edits within the modified files. No files under `server/` were modified.

## Verification

| Working directory | Command | Exit code |
| --- | --- | --- |
| `web/` | `npm run typecheck` | 0 |
| `web/` | `npm run build` | 0 |
| `desktop/YcfsWorkbench/` | `dotnet build -c Release` | 0 |

Desktop build: zero errors, one MSB3277 WindowsBase 4.0/5.0 reference conflict warning from the WebView2 package. Installer AppId and version-based OutputBaseFilename were preserved. Desktop version is `0.4.0-dev`, assembly version `0.4.0.0`.

Final web build regenerated `web/dist/index.html`, `web/dist/assets/index-in3c0dqD.css`, and `web/dist/assets/index-Cu7HlFEj.js`, replacing the previous generated bundles.

## Integration observation

At verification time, `GET /api/pipelines/catalog` returned `bio_pipelines.PIPELINE_CATALOG` directly, whose input items were strings rather than the agreed `{name, label?, required?, type?, default?}` objects. The frontend reports an explicit catalog incompatibility error for this response and includes a refresh action. Backend normalization is needed for end-to-end SOP execution; this was recorded on the coordinator's task. The frontend consumes the exact supplied API contract without modifying server code.

Live Agent execution, report generation, and browser interaction were not exercised. Build and type verification passed; end-to-end integration remains for the coordinator after backend wiring is complete.
