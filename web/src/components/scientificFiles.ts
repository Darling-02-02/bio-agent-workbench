export function scientificFileUrl(sessionId: string, path: string) {
  return `/api/files/raw?session_id=${encodeURIComponent(sessionId)}&path=${encodeURIComponent(path)}`;
}

export function scientificError(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}
