import type { Session } from "./types";

export function workspacePath(s: Session) {
  return s.effective_work_dir || s.work_dir || "";
}

export function workspaceKey(s: Session) {
  const path = workspacePath(s);
  // Compare the full resolved path, including the drive, not just the last folder name.
  if (!path) return s.id;
  return /^(?:[a-z]:\\|\\\\)/i.test(path) ? path.toLowerCase() : path;
}

export function groupWorkspaces(sessions: Session[]) {
  const groups = new Map<string, Session[]>();
  for (const s of sessions) {
    const key = workspaceKey(s);
    const items = groups.get(key) || [];
    items.push(s);
    groups.set(key, items);
  }
  return Array.from(groups, ([key, items]) => {
    const path = workspacePath(items[0]);
    const legacy = items.find(s => !s.work_dir);
    const name = legacy ? "历史 · " + legacy.title : path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;
    return { key, name, path, items };
  });
}
