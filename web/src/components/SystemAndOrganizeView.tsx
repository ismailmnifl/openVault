import { useEffect, useState } from "react";
import { Activity, FolderPlus, Play, QrCode, Sparkles, Square, Trash2, Users } from "lucide-react";
import { api, JobInfo, MediaItem, WatchedFolder } from "../api";

interface ViewProps {
  onToast: (msg: string, type?: "info" | "error") => void;
}

export function OrganizeView({ onToast }: ViewProps) {
  const [tab, setTab] = useState<"duplicates" | "cleanup" | "people" | "memories">("duplicates");
  const [dupes, setDupes] = useState<{ exact_duplicates: Array<{ file_hash: string; items: MediaItem[] }> }>({ exact_duplicates: [] });
  const [cleanup, setCleanup] = useState<{ screenshots: MediaItem[]; low_res: MediaItem[]; large_videos: MediaItem[]; quarantine: MediaItem[] } | null>(null);
  const [people, setPeople] = useState<Array<{ id: number; name: string | null; face_count: number }>>([]);
  const [memories, setMemories] = useState<{ month_day: string; on_this_day: MediaItem[]; timeline: Array<{ ym: string; count: number }> } | null>(null);

  useEffect(() => {
    if (tab === "duplicates") api.duplicates().then(setDupes).catch((e) => onToast(e.message, "error"));
    if (tab === "cleanup") api.cleanup().then(setCleanup).catch((e) => onToast(e.message, "error"));
    if (tab === "people") api.people().then((r) => setPeople(r.people)).catch((e) => onToast(e.message, "error"));
    if (tab === "memories") api.memories().then(setMemories).catch((e) => onToast(e.message, "error"));
  }, [tab]);

  async function renameCluster(id: number) {
    const name = window.prompt("Enter person name:");
    if (!name) return;
    await api.renamePerson(id, name);
    setPeople((prev) => prev.map((p) => (p.id === id ? { ...p, name } : p)));
    onToast("Person renamed");
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {(["duplicates", "cleanup", "people", "memories"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`min-h-[40px] rounded-lg px-4 text-sm font-medium capitalize ${
              tab === t ? "bg-brand-600 text-white" : "bg-slate-200 dark:bg-slate-800"
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {tab === "duplicates" && (
        <div className="space-y-3">
          {dupes.exact_duplicates.length === 0 ? (
            <p className="text-sm text-slate-500">No exact duplicate files found.</p>
          ) : (
            dupes.exact_duplicates.map((grp) => (
              <div key={grp.file_hash} className="rounded-xl border border-slate-200 p-3 dark:border-slate-800">
                <p className="text-xs font-mono text-slate-500">Hash: {grp.file_hash}</p>
                <ul className="mt-2 space-y-1 text-sm">
                  {grp.items.map((it) => (
                    <li key={it.id} className="flex justify-between">
                      <span>{it.filename}</span>
                      <span className="text-xs text-slate-500">{(it.size_bytes / 1024).toFixed(1)} KB</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))
          )}
        </div>
      )}

      {tab === "cleanup" && cleanup && (
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="font-semibold">Screenshots ({cleanup.screenshots.length})</h3>
            <p className="mt-1 text-xs text-slate-500">Detected by filename patterns</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="font-semibold">Low Resolution ({cleanup.low_res.length})</h3>
            <p className="mt-1 text-xs text-slate-500">Images smaller than 640x480</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="font-semibold">Large Videos ({cleanup.large_videos.length})</h3>
            <p className="mt-1 text-xs text-slate-500">Videos larger than 250 MB</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="font-semibold">AI Quarantine ({cleanup.quarantine.length})</h3>
            <p className="mt-1 text-xs text-slate-500">Flagged for safety review</p>
          </div>
        </div>
      )}

      {tab === "people" && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {people.length === 0 ? (
            <p className="col-span-full text-sm text-slate-500">No face clusters yet. Run AI Stage 3 in System &amp; Sync.</p>
          ) : (
            people.map((p) => (
              <button
                key={p.id}
                onClick={() => renameCluster(p.id)}
                className="flex items-center gap-3 rounded-xl border border-slate-200 p-3 text-left hover:border-brand-500 dark:border-slate-800"
              >
                <Users className="h-6 w-6 text-brand-500" />
                <div>
                  <p className="text-sm font-medium">{p.name || `Person #${p.id}`}</p>
                  <p className="text-xs text-slate-500">{p.face_count} face(s)</p>
                </div>
              </button>
            ))
          )}
        </div>
      )}

      {tab === "memories" && memories && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="font-semibold">On This Day ({memories.month_day})</h3>
            <p className="mt-1 text-sm text-slate-500">{memories.on_this_day.length} item(s) from previous years.</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <h3 className="mb-2 font-semibold">Timeline</h3>
            <div className="flex flex-wrap gap-2">
              {memories.timeline.slice(0, 24).map((t) => (
                <span key={t.ym} className="rounded-lg bg-slate-200 px-2.5 py-1 text-xs dark:bg-slate-800">
                  {t.ym}: {t.count}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

export function SystemView({ onToast }: ViewProps) {
  const [folders, setFolders] = useState<WatchedFolder[]>([]);
  const [jobs, setJobs] = useState<JobInfo[]>([]);
  const [obs, setObs] = useState<{ system: { cpu_percent: number; memory_percent: number; disk_free_gb: number }; vaulted: { count: number } } | null>(null);
  const [qrData, setQrData] = useState<{ qr_png_base64: string; pairing: { url: string; api_key: string } } | null>(null);

  const [newPath, setNewPath] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [newCategory, setNewCategory] = useState("media");

  async function loadAll() {
    try {
      const [fRes, oRes] = await Promise.all([api.folders(), api.observability()]);
      setFolders(fRes.folders);
      setJobs(oRes.jobs);
      setObs(oRes);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Failed to load system info", "error");
    }
  }

  useEffect(() => {
    loadAll();
    const timer = setInterval(loadAll, 4000);
    return () => clearInterval(timer);
  }, []);

  async function handleAddFolder(e: React.FormEvent) {
    e.preventDefault();
    try {
      await api.addFolder({ path: newPath, label: newLabel || newPath, category: newCategory });
      setNewPath("");
      setNewLabel("");
      onToast("Watched folder added");
      loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Could not add folder", "error");
    }
  }

  async function showQr() {
    try {
      const res = await api.pairingQr();
      setQrData(res);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "QR generation failed", "error");
    }
  }

  return (
    <section className="space-y-6">
      {obs && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <p className="text-xs text-slate-500">CPU Usage</p>
            <p className="text-xl font-bold">{obs.system.cpu_percent}%</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <p className="text-xs text-slate-500">RAM Usage</p>
            <p className="text-xl font-bold">{obs.system.memory_percent}%</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <p className="text-xs text-slate-500">Disk Free</p>
            <p className="text-xl font-bold">{obs.system.disk_free_gb} GB</p>
          </div>
          <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <p className="text-xs text-slate-500">Vaulted Items</p>
            <p className="text-xl font-bold">{obs.vaulted.count}</p>
          </div>
        </div>
      )}

      <div className="rounded-2xl border border-slate-200 p-5 dark:border-slate-800">
        <h3 className="mb-3 flex items-center gap-2 font-semibold">
          <FolderPlus className="h-5 w-5 text-brand-500" /> Watched Folders
        </h3>
        <form onSubmit={handleAddFolder} className="mb-4 flex flex-wrap gap-2">
          <input
            type="text"
            placeholder="e.g. D:\Photos"
            value={newPath}
            onChange={(e) => setNewPath(e.target.value)}
            required
            className="min-w-[220px] flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          <input
            type="text"
            placeholder="Label (optional)"
            value={newLabel}
            onChange={(e) => setNewLabel(e.target.value)}
            className="w-40 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          <select
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="media">Media</option>
            <option value="movies">Movies / Series</option>
            <option value="music">Music</option>
            <option value="documents">Documents</option>
            <option value="private">Private</option>
          </select>
          <button type="submit" className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700">
            Add Folder
          </button>
        </form>

        <div className="space-y-2">
          {folders.map((f) => (
            <div key={f.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-100 p-3 text-sm dark:bg-slate-900">
              <div>
                <p className="font-medium">{f.label} <span className="text-xs text-slate-500">({f.category})</span></p>
                <p className="text-xs text-slate-500">{f.path} • {f.item_count} items</p>
              </div>
              <div className="flex gap-2">
                <button
                  onClick={() => api.startScan(f.id).then(() => onToast("Scan started"))}
                  className="flex items-center gap-1 rounded-lg bg-brand-600 px-3 py-1.5 text-xs text-white"
                >
                  <Play className="h-3.5 w-3.5" /> Scan
                </button>
                <button
                  onClick={() => api.deleteFolder(f.id).then(loadAll)}
                  className="rounded-lg bg-rose-600/20 p-1.5 text-rose-400 hover:bg-rose-600/30"
                  aria-label="Remove folder"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
          ))}
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          <button onClick={() => api.startScan().then(() => onToast("Full library scan started"))} className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white">
            <Play className="h-4 w-4" /> Scan All Folders
          </button>
          <button onClick={() => api.aiRun([1, 2, 3]).then(() => onToast("Sequential AI pipeline started"))} className="flex items-center gap-1.5 rounded-lg bg-purple-600 px-4 py-2 text-sm font-medium text-white">
            <Sparkles className="h-4 w-4" /> Run Local AI Pipeline
          </button>
          <button onClick={showQr} className="flex items-center gap-1.5 rounded-lg bg-slate-800 px-4 py-2 text-sm font-medium text-white">
            <QrCode className="h-4 w-4" /> Pair iPhone (QR)
          </button>
        </div>
      </div>

      {qrData && (
        <div className="flex flex-wrap items-center gap-6 rounded-2xl border border-slate-200 p-5 dark:border-slate-800">
          <img src={qrData.qr_png_base64} alt="Mobile Pairing QR Code" className="h-44 w-44 rounded-xl bg-white p-2" />
          <div className="space-y-1 text-sm">
            <p className="font-semibold">Scan with openVault iOS App</p>
            <p className="text-xs text-slate-500">URL: {qrData.pairing.url}</p>
            <p className="text-xs font-mono text-slate-500">API Key: {qrData.pairing.api_key}</p>
          </div>
        </div>
      )}

      <div className="rounded-2xl border border-slate-200 p-5 dark:border-slate-800">
        <h3 className="mb-3 flex items-center gap-2 font-semibold">
          <Activity className="h-5 w-5 text-brand-500" /> Background Jobs
        </h3>
        <div className="space-y-2">
          {jobs.slice(0, 8).map((j) => (
            <div key={j.id} className="flex items-center justify-between rounded-lg bg-slate-100 p-2.5 text-xs dark:bg-slate-900">
              <div>
                <span className="font-semibold uppercase">{j.job_type}</span> • <span className="capitalize">{j.status}</span> — {j.message} ({j.progress}/{j.total})
              </div>
              {j.status === "running" && (
                <button onClick={() => api.stopScan(j.id)} className="flex items-center gap-1 rounded bg-rose-600 px-2 py-1 text-white">
                  <Square className="h-3 w-3" /> Stop
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}