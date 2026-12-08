import { useEffect, useRef, useState } from "react";
import { Lock, Play, ShieldAlert, Unlock } from "lucide-react";
import { api, getVaultToken, MediaItem, mediaStreamUrl, mediaTranscodeUrl, setVaultToken } from "../api";

interface ViewProps {
  onToast: (msg: string, type?: "info" | "error") => void;
}

export function VaultView({ onToast }: ViewProps) {
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [unlocked, setUnlocked] = useState(Boolean(getVaultToken()));
  const [isDecoy, setIsDecoy] = useState(false);
  const [pin, setPin] = useState("");
  const [decoyPin, setDecoyPin] = useState("");
  const [encrypt, setEncrypt] = useState(false);
  const [recoveryKey, setRecoveryKey] = useState("");
  const [items, setItems] = useState<MediaItem[]>([]);

  async function refreshStatus() {
    try {
      const st = await api.vaultStatus();
      setConfigured(st.configured);
      if (getVaultToken()) {
        const res = await api.vaultItems();
        setItems(res.items);
        setIsDecoy(res.is_decoy);
        setUnlocked(true);
      }
    } catch {
      setUnlocked(false);
      setVaultToken("");
    }
  }

  useEffect(() => {
    refreshStatus();
  }, []);

  async function handleSetup(e: React.FormEvent) {
    e.preventDefault();
    try {
      const res = await api.vaultSetup(pin, decoyPin || undefined, encrypt);
      setRecoveryKey(res.recovery_key);
      setConfigured(true);
      setPin("");
      setDecoyPin("");
      onToast("Vault configured! Save your recovery key.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Setup failed", "error");
    }
  }

  async function handleUnlock(e: React.FormEvent) {
    e.preventDefault();
    try {
      const res = await api.vaultUnlock(pin);
      setVaultToken(res.vault_token);
      setIsDecoy(res.is_decoy);
      setUnlocked(true);
      setPin("");
      const list = await api.vaultItems();
      setItems(list.items);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Unlock failed", "error");
    }
  }

  async function handleLock() {
    await api.vaultLock().catch(() => {});
    setVaultToken("");
    setUnlocked(false);
    setItems([]);
  }

  async function handleReveal(id: number) {
    try {
      await api.vaultReveal([id]);
      setItems((prev) => prev.filter((x) => x.id !== id));
      onToast("Item revealed back to library");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Reveal failed", "error");
    }
  }

  if (configured === null) {
    return <div className="h-40 animate-pulse rounded-2xl bg-slate-200 dark:bg-slate-800" />;
  }

  if (!configured) {
    return (
      <form onSubmit={handleSetup} className="mx-auto max-w-md space-y-4 rounded-2xl border border-slate-200 p-6 dark:border-slate-800">
        <div className="flex items-center gap-2 text-lg font-semibold">
          <Lock className="h-5 w-5 text-brand-500" /> Setup Private Vault
        </div>
        <input
          type="password"
          inputMode="numeric"
          placeholder="Primary PIN (4-8 digits)"
          value={pin}
          onChange={(e) => setPin(e.target.value)}
          required
          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
        <input
          type="password"
          inputMode="numeric"
          placeholder="Optional Decoy PIN (opens empty vault)"
          value={decoyPin}
          onChange={(e) => setDecoyPin(e.target.value)}
          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={encrypt} onChange={(e) => setEncrypt(e.target.checked)} />
          Encrypt vaulted files on disk with PIN-derived key
        </label>
        <button type="submit" className="w-full rounded-lg bg-brand-600 py-2 text-sm font-medium text-white hover:bg-brand-700">
          Create Vault
        </button>
      </form>
    );
  }

  if (!unlocked) {
    return (
      <div className="mx-auto max-w-md space-y-4">
        {recoveryKey && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
            <p className="font-semibold text-amber-400">Save Your Recovery Key:</p>
            <code className="mt-1 block select-all font-mono text-xs">{recoveryKey}</code>
          </div>
        )}
        <form onSubmit={handleUnlock} className="space-y-4 rounded-2xl border border-slate-200 p-6 dark:border-slate-800">
          <div className="flex items-center gap-2 text-lg font-semibold">
            <Lock className="h-5 w-5 text-amber-500" /> Unlock Private Vault
          </div>
          <input
            type="password"
            inputMode="numeric"
            placeholder="Enter PIN (4-8 digits)"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
            required
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
          <button type="submit" className="w-full rounded-lg bg-brand-600 py-2 text-sm font-medium text-white hover:bg-brand-700">
            Unlock
          </button>
        </form>
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Unlock className="h-5 w-5 text-emerald-500" />
          <h2 className="text-lg font-semibold">Private Vault ({items.length})</h2>
          {isDecoy && (
            <span className="flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-400">
              <ShieldAlert className="h-3.5 w-3.5" /> Decoy Mode
            </span>
          )}
        </div>
        <button onClick={handleLock} className="rounded-lg bg-slate-800 px-3 py-1.5 text-sm text-white hover:bg-slate-700">
          Lock Vault
        </button>
      </div>

      {items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 p-10 text-center text-sm text-slate-500 dark:border-slate-800">
          Vault is empty. Select items in the Library and click &ldquo;Hide in Vault&rdquo;.
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 md:grid-cols-6">
          {items.map((item) => (
            <div key={item.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-800">
              <p className="truncate text-xs font-medium">{item.filename}</p>
              <p className="mt-1 text-[11px] text-slate-500">{item.media_type}</p>
              <button
                onClick={() => handleReveal(item.id)}
                className="mt-3 w-full rounded bg-slate-800 py-1 text-xs text-white hover:bg-slate-700"
              >
                Reveal
              </button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function WatchHubView({ onToast }: ViewProps) {
  const [catalog, setCatalog] = useState<MediaItem[]>([]);
  const [cont, setCont] = useState<Array<MediaItem & { position_sec: number; duration_sec: number }>>([]);
  const [playing, setPlaying] = useState<MediaItem | null>(null);
  const [transcode, setTranscode] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    Promise.all([api.watchCatalog(), api.continueWatching()])
      .then(([cat, cw]) => {
        setCatalog(cat.items);
        setCont(cw.items);
      })
      .catch((err) => onToast(err instanceof Error ? err.message : "Failed to load Watch Hub", "error"));
  }, []);

  function saveProgress() {
    if (!playing || !videoRef.current) return;
    const pos = videoRef.current.currentTime;
    const dur = videoRef.current.duration || 0;
    if (pos > 2) {
      api.updateProgress(playing.id, pos, dur).catch(() => {});
    }
  }

  return (
    <section className="space-y-6">
      {playing && (
        <div className="space-y-2 rounded-2xl border border-slate-200 bg-black p-4 dark:border-slate-800">
          <div className="flex items-center justify-between text-white">
            <span className="font-medium">{playing.title || playing.filename}</span>
            <div className="flex gap-2">
              <button onClick={() => setTranscode((v) => !v)} className="rounded bg-slate-800 px-3 py-1 text-xs">
                {transcode ? "Direct Play" : "Transcode"}
              </button>
              <button
                onClick={() => {
                  saveProgress();
                  setPlaying(null);
                }}
                className="rounded bg-rose-600 px-3 py-1 text-xs"
              >
                Close
              </button>
            </div>
          </div>
          <video
            ref={videoRef}
            src={transcode ? mediaTranscodeUrl(playing.id) : mediaStreamUrl(playing.id)}
            controls
            autoPlay
            onPause={saveProgress}
            onEnded={saveProgress}
            className="max-h-[70vh] w-full rounded-xl"
          >
            <track kind="subtitles" src={`/api/watch/${playing.id}/subtitles`} label="Subtitles" default />
          </video>
        </div>
      )}

      {cont.length > 0 && (
        <div>
          <h3 className="mb-3 text-base font-semibold">Continue Watching</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 md:grid-cols-4">
            {cont.map((item) => (
              <button
                key={item.id}
                onClick={() => setPlaying(item)}
                className="flex items-center justify-between rounded-xl border border-slate-200 p-3 text-left hover:border-brand-500 dark:border-slate-800"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{item.title || item.filename}</p>
                  <p className="text-xs text-slate-500">{Math.round(item.position_sec)}s watched</p>
                </div>
                <Play className="h-5 w-5 shrink-0 text-brand-500" />
              </button>
            ))}
          </div>
        </div>
      )}

      <div>
        <h3 className="mb-3 text-base font-semibold">Movies, Series &amp; Anime ({catalog.length})</h3>
        {catalog.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 p-10 text-center text-sm text-slate-500 dark:border-slate-800">
            No movies or series indexed yet. Add a folder with category &ldquo;movies&rdquo; and scan.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 md:grid-cols-4">
            {catalog.map((item) => (
              <button
                key={item.id}
                onClick={() => setPlaying(item)}
                className="rounded-xl border border-slate-200 p-4 text-left transition hover:border-brand-500 dark:border-slate-800"
              >
                <p className="truncate font-medium">{item.title || item.filename}</p>
                <p className="mt-1 text-xs text-slate-500">
                  {item.media_type.toUpperCase()}
                  {item.season != null && item.episode != null ? ` • S${item.season}E${item.episode}` : ""}
                  {item.release_year ? ` • ${item.release_year}` : ""}
                </p>
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}