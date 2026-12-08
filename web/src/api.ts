export interface MediaItem {
  id: number;
  folder_id: number | null;
  filename: string;
  media_type: "photo" | "video" | "live_photo" | "movie" | "series" | "anime" | "music" | "document";
  mime_type?: string | null;
  size_bytes: number;
  width?: number | null;
  height?: number | null;
  duration_sec?: number | null;
  taken_at?: string | null;
  gps_lat?: number | null;
  gps_lon?: number | null;
  companion_path?: string | null;
  is_favorite: number;
  is_archived: number;
  is_trashed: number;
  safety_status?: string;
  title?: string | null;
  release_year?: number | null;
  season?: number | null;
  episode?: number | null;
  metadata_json?: string;
}

export interface WatchedFolder {
  id: number;
  path: string;
  label: string;
  category: "media" | "movies" | "private" | "documents" | "music";
  is_private: number;
  hide_on_disk: number;
  last_scanned_at: string | null;
  item_count: number;
  total_bytes: number;
}

export interface JobInfo {
  id: number;
  job_type: string;
  status: string;
  progress: number;
  total: number;
  message: string;
  updated_at: string;
}

let remoteApiKey = localStorage.getItem("ov_api_key") || "";
let ephemeralVaultToken = "";

export function setRemoteApiKey(key: string) {
  remoteApiKey = key;
  localStorage.setItem("ov_api_key", key);
}

export function setVaultToken(token: string) {
  ephemeralVaultToken = token;
}

export function getVaultToken(): string {
  return ephemeralVaultToken;
}

async function request<T>(url: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body && typeof options.body === "string") {
    headers.set("Content-Type", "application/json");
  }
  if (remoteApiKey) {
    headers.set("X-API-Key", remoteApiKey);
  }
  if (ephemeralVaultToken) {
    headers.set("X-Vault-Token", ephemeralVaultToken);
  }

  const res = await fetch(url, { ...options, headers });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export function mediaThumbUrl(id: number): string {
  const q = remoteApiKey ? `?api_key=${encodeURIComponent(remoteApiKey)}` : "";
  return `/api/library/items/${id}/thumb${q}`;
}

export function mediaStreamUrl(id: number): string {
  const q = remoteApiKey ? `?api_key=${encodeURIComponent(remoteApiKey)}` : "";
  return `/api/library/items/${id}/stream${q}`;
}

export function mediaTranscodeUrl(id: number): string {
  const q = remoteApiKey ? `?api_key=${encodeURIComponent(remoteApiKey)}` : "";
  return `/api/watch/${id}/transcode${q}`;
}

export const api = {
  health: () => request<{ status: string; version: string; ffmpeg_available: boolean; memory_percent: number; disk_free_gb: number }>("/api/health"),
  folders: () => request<{ folders: WatchedFolder[] }>("/api/library/folders"),
  addFolder: (body: { path: string; label: string; category: string; is_private?: boolean; hide_on_disk?: boolean }) =>
    request<{ id: number }>("/api/library/folders", { method: "POST", body: JSON.stringify(body) }),
  deleteFolder: (id: number) => request<{ deleted: boolean }>(`/api/library/folders/${id}`, { method: "DELETE" }),
  startScan: (folder_id?: number) =>
    request<{ job_id: number }>("/api/library/scan", { method: "POST", body: JSON.stringify({ folder_id: folder_id ?? null }) }),
  stopScan: (jobId: number) => request<{ stopping: boolean }>(`/api/library/scan/${jobId}/stop`, { method: "POST" }),
  jobs: () => request<{ jobs: JobInfo[] }>("/api/library/jobs"),
  items: (params: Record<string, string | number | boolean | undefined> = {}) => {
    const sp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    });
    return request<{ total: number; items: MediaItem[] }>(`/api/library/items?${sp.toString()}`);
  },
  bulkAction: (item_ids: number[], action: string) =>
    request<{ ok: boolean }>("/api/organize/bulk", { method: "POST", body: JSON.stringify({ item_ids, action }) }),
  albums: () => request<{ albums: Array<{ id: number; name: string; item_count: number }> }>("/api/organize/albums"),
  createAlbum: (name: string) => request<{ id: number }>("/api/organize/albums", { method: "POST", body: JSON.stringify({ name }) }),
  duplicates: () => request<{ exact_duplicates: Array<{ file_hash: string; items: MediaItem[] }>; similar_images: Array<{ perceptual_hash: string; items: MediaItem[] }> }>("/api/organize/duplicates"),
  cleanup: () => request<{ screenshots: MediaItem[]; low_res: MediaItem[]; large_videos: MediaItem[]; quarantine: MediaItem[] }>("/api/organize/cleanup"),
  places: () => request<{ places: MediaItem[] }>("/api/organize/places"),
  memories: () => request<{ month_day: string; on_this_day: MediaItem[]; timeline: Array<{ ym: string; count: number }> }>("/api/organize/memories"),
  watchCatalog: () => request<{ items: MediaItem[]; encoder: string }>("/api/watch/catalog"),
  continueWatching: () => request<{ items: Array<MediaItem & { position_sec: number; duration_sec: number }> }>("/api/watch/continue"),
  updateProgress: (item_id: number, position_sec: number, duration_sec: number) =>
    request<{ ok: boolean }>("/api/watch/progress", { method: "POST", body: JSON.stringify({ item_id, position_sec, duration_sec }) }),
  vaultStatus: () => request<{ configured: boolean; encryption_enabled: boolean }>("/api/vault/status"),
  vaultSetup: (pin: string, decoy_pin?: string, encryption_enabled = false) =>
    request<{ recovery_key: string }>("/api/vault/setup", { method: "POST", body: JSON.stringify({ pin, decoy_pin: decoy_pin || null, encryption_enabled }) }),
  vaultUnlock: (pin: string) =>
    request<{ vault_token: string; is_decoy: boolean }>("/api/vault/unlock", { method: "POST", body: JSON.stringify({ pin }) }),
  vaultLock: () => request<{ locked: boolean }>("/api/vault/lock", { method: "POST" }),
  vaultItems: () => request<{ items: MediaItem[]; is_decoy: boolean }>("/api/vault/items"),
  vaultHide: (item_ids: number[]) => request<{ hidden: number }>("/api/vault/hide", { method: "POST", body: JSON.stringify({ item_ids }) }),
  vaultReveal: (item_ids: number[]) => request<{ revealed: number }>("/api/vault/reveal", { method: "POST", body: JSON.stringify({ item_ids }) }),
  aiRun: (stages = [1, 2, 3]) => request<{ job_id: number }>("/api/ai/run", { method: "POST", body: JSON.stringify({ stages }) }),
  aiSearch: (q: string) => request<{ results: Array<MediaItem & { score: number }> }>(`/api/ai/search?q=${encodeURIComponent(q)}`),
  people: () => request<{ people: Array<{ id: number; name: string | null; face_count: number; sample_item_id: number }> }>("/api/ai/people"),
  renamePerson: (id: number, name: string) => request<{ updated: boolean }>(`/api/ai/people/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  pairingQr: () => request<{ pairing: { url: string; lan_url: string; api_key: string }; qr_png_base64: string }>("/api/sync/pairing-qr"),
  devices: () => request<{ devices: Array<{ id: number; device_name: string; folder_label: string; last_seen_at: string }> }>("/api/sync/devices"),
  observability: () => request<{ counts: Array<{ media_type: string; count: number; total_bytes: number }>; vaulted: { count: number; total_bytes: number }; trashed: { count: number; total_bytes: number }; jobs: JobInfo[]; system: { cpu_percent: number; memory_percent: number; disk_free_gb: number } }>("/api/system/observability"),
};