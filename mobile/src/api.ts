import * as FileSystem from "expo-file-system";
import * as SecureStore from "expo-secure-store";

export interface ServerConfig {
  url: string;
  apiKey: string;
  deviceId?: number;
  deviceName?: string;
}

export interface MobileMediaItem {
  id: number;
  filename: string;
  media_type: string;
  size_bytes: number;
  taken_at?: string | null;
}

let cachedConfig: ServerConfig | null = null;
// Ephemeral network session for Private Vault (never persisted to disk)
let ephemeralVaultToken = "";

export function setMobileVaultToken(token: string) {
  ephemeralVaultToken = token;
}

export function getMobileVaultToken(): string {
  return ephemeralVaultToken;
}

export async function loadServerConfig(): Promise<ServerConfig | null> {
  if (cachedConfig) return cachedConfig;
  const raw = await SecureStore.getItemAsync("ov_server_config");
  if (!raw) return null;
  cachedConfig = JSON.parse(raw) as ServerConfig;
  return cachedConfig;
}

export async function saveServerConfig(cfg: ServerConfig): Promise<void> {
  cachedConfig = cfg;
  await SecureStore.setItemAsync("ov_server_config", JSON.stringify(cfg));
}

export async function clearServerConfig(): Promise<void> {
  cachedConfig = null;
  ephemeralVaultToken = "";
  await SecureStore.deleteItemAsync("ov_server_config");
}

async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const cfg = await loadServerConfig();
  if (!cfg) throw new Error("Not paired with an openVault server.");

  const headers: Record<string, string> = {
    "X-API-Key": cfg.apiKey,
    ...(options.headers as Record<string, string> | undefined),
  };
  if (options.body && typeof options.body === "string" && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (ephemeralVaultToken) {
    headers["X-Vault-Token"] = ephemeralVaultToken;
  }

  const res = await fetch(`${cfg.url.replace(/\/$/, "")}${path}`, {
    ...options,
    headers,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export function thumbUrl(cfg: ServerConfig, id: number): string {
  return `${cfg.url.replace(/\/$/, "")}/api/library/items/${id}/thumb?api_key=${encodeURIComponent(cfg.apiKey)}`;
}

export const mobileApi = {
  health: () => apiRequest<{ status: string; version: string }>("/api/health"),
  pair: (device_name: string, pairing_key: string) =>
    apiRequest<{ device_id: number; paired: boolean }>("/api/sync/pair", {
      method: "POST",
      body: JSON.stringify({ device_name, folder_label: "Camera Roll", pairing_key }),
    }),
  items: (limit = 60) => apiRequest<{ total: number; items: MobileMediaItem[] }>(`/api/library/items?limit=${limit}`),
  vaultUnlock: (pin: string) =>
    apiRequest<{ vault_token: string; is_decoy: boolean }>("/api/vault/unlock", {
      method: "POST",
      body: JSON.stringify({ pin }),
    }),
  vaultItems: () => apiRequest<{ items: MobileMediaItem[]; is_decoy: boolean }>("/api/vault/items"),
  vaultLock: () => apiRequest<{ locked: boolean }>("/api/vault/lock", { method: "POST" }),
  initUpload: (filename: string, total_bytes: number, device_id?: number) =>
    apiRequest<{ session_id: string; uploaded_bytes: number }>("/api/sync/upload/init", {
      method: "POST",
      body: JSON.stringify({ filename, total_bytes, device_id, target_folder: "iPhone" }),
    }),
  completeUpload: (sessionId: string) =>
    apiRequest<{ completed: boolean; file_hash: string }>(`/api/sync/upload/${sessionId}/complete`, {
      method: "POST",
    }),
};

export async function backgroundUploadFile(fileUri: string, filename: string, sizeBytes: number): Promise<string> {
  const cfg = await loadServerConfig();
  if (!cfg) throw new Error("Server not paired.");

  const init = await mobileApi.initUpload(filename, sizeBytes, cfg.deviceId);
  const uploadUrl = `${cfg.url.replace(/\/$/, "")}/api/sync/upload/${init.session_id}/chunk?offset=0`;

  const result = await FileSystem.uploadAsync(uploadUrl, fileUri, {
    httpMethod: "PUT",
    uploadType: FileSystem.FileSystemUploadType.BINARY_CONTENT,
    sessionType: FileSystem.FileSystemSessionType.BACKGROUND,
    headers: {
      "X-API-Key": cfg.apiKey,
    },
  });

  if (result.status < 200 || result.status >= 300) {
    throw new Error(`Upload failed with status ${result.status}`);
  }
  const done = await mobileApi.completeUpload(init.session_id);
  return done.file_hash;
}