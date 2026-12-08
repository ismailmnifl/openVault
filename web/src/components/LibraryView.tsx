import { useEffect, useState } from "react";
import { Check, Film, Heart, Lock, Search, Sparkles, Trash2, X } from "lucide-react";
import { api, MediaItem, mediaStreamUrl, mediaThumbUrl, mediaTranscodeUrl } from "../api";

interface LibraryViewProps {
  onToast: (msg: string, type?: "info" | "error") => void;
}

const FILTERS = [
  { label: "All", value: "" },
  { label: "Photos", value: "photo" },
  { label: "Live Photos", value: "live_photo" },
  { label: "Videos", value: "video" },
  { label: "Music", value: "music" },
  { label: "Documents", value: "document" },
];

export function LibraryView({ onToast }: LibraryViewProps) {
  const [items, setItems] = useState<MediaItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [mediaType, setMediaType] = useState("");
  const [search, setSearch] = useState("");
  const [aiMode, setAiMode] = useState(false);
  const [selected, setSelected] = useState<number[]>([]);
  const [activeItem, setActiveItem] = useState<MediaItem | null>(null);
  const [useTranscode, setUseTranscode] = useState(false);

  async function loadItems() {
    setLoading(true);
    setError("");
    try {
      if (aiMode && search.trim()) {
        const res = await api.aiSearch(search.trim());
        setItems(res.results);
        setTotal(res.results.length);
      } else {
        const res = await api.items({ media_type: mediaType || undefined, search: search.trim() || undefined, limit: 120 });
        setItems(res.items);
        setTotal(res.total);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load library");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadItems();
  }, [mediaType]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActiveItem(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function toggleSelect(id: number) {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  async function runBulk(action: string) {
    if (!selected.length) return;
    try {
      if (action === "vault") {
        await api.vaultHide(selected);
        onToast(`Moved ${selected.length} item(s) to Private Vault`);
      } else {
        await api.bulkAction(selected, action);
        onToast(`Applied "${action}" to ${selected.length} item(s)`);
      }
      setSelected([]);
      loadItems();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Action failed", "error");
    }
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <button
              key={f.label}
              onClick={() => setMediaType(f.value)}
              className={`min-h-[40px] rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                mediaType === f.value
                  ? "bg-brand-600 text-white"
                  : "bg-slate-200 text-slate-800 hover:bg-slate-300 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            loadItems();
          }}
          className="flex items-center gap-2"
        >
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={aiMode ? "Semantic AI search..." : "Search filename, OCR..."}
              className="min-h-[40px] w-64 rounded-lg border border-slate-300 bg-white pl-9 pr-3 text-sm dark:border-slate-700 dark:bg-slate-900"
            />
          </div>
          <button
            type="button"
            onClick={() => setAiMode((v) => !v)}
            title="Toggle AI Semantic Search"
            className={`min-h-[40px] flex items-center gap-1.5 rounded-lg px-3 text-sm font-medium ${
              aiMode ? "bg-purple-600 text-white" : "bg-slate-200 dark:bg-slate-800"
            }`}
          >
            <Sparkles className="h-4 w-4" /> AI
          </button>
          <button type="submit" className="min-h-[40px] rounded-lg bg-brand-600 px-3 text-sm font-medium text-white hover:bg-brand-700">
            Search
          </button>
        </form>
      </div>

      {selected.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-brand-500/40 bg-brand-500/10 p-3">
          <span className="text-sm font-medium">{selected.length} selected</span>
          <div className="flex flex-wrap gap-2">
            <button onClick={() => runBulk("favorite")} className="flex items-center gap-1 rounded-lg bg-slate-800 px-3 py-1.5 text-xs text-white">
              <Heart className="h-3.5 w-3.5" /> Favorite
            </button>
            <button onClick={() => runBulk("vault")} className="flex items-center gap-1 rounded-lg bg-amber-600 px-3 py-1.5 text-xs text-white">
              <Lock className="h-3.5 w-3.5" /> Hide in Vault
            </button>
            <button onClick={() => runBulk("trash")} className="flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs text-white">
              <Trash2 className="h-3.5 w-3.5" /> Trash
            </button>
            <button onClick={() => setSelected([])} className="rounded-lg px-2 py-1.5 text-xs text-slate-400 hover:text-white">
              Clear
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-400">{error}</div>
      )}

      {loading ? (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="aspect-square animate-pulse rounded-xl bg-slate-200 dark:bg-slate-800" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 p-12 text-center dark:border-slate-800">
          <p className="text-base font-medium">No media items found</p>
          <p className="mt-1 text-sm text-slate-500">Add a watched folder in Settings &amp; System and run a scan.</p>
        </div>
      ) : (
        <>
          <p className="text-xs text-slate-500">Showing {items.length} of {total} items</p>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6">
            {items.map((item) => {
              const isSelected = selected.includes(item.id);
              const isVisual = ["photo", "live_photo", "video", "movie", "series", "anime"].includes(item.media_type);
              return (
                <div
                  key={item.id}
                  className={`group relative aspect-square overflow-hidden rounded-xl border transition ${
                    isSelected ? "border-brand-500 ring-2 ring-brand-500" : "border-slate-200 dark:border-slate-800"
                  } bg-slate-900`}
                >
                  <button
                    onClick={() => {
                      setUseTranscode(false);
                      setActiveItem(item);
                    }}
                    className="h-full w-full text-left"
                    aria-label={`Open ${item.filename}`}
                  >
                    {isVisual ? (
                      <img
                        src={mediaThumbUrl(item.id)}
                        alt={item.filename}
                        loading="lazy"
                        className="h-full w-full object-cover transition duration-200 group-hover:scale-105"
                      />
                    ) : (
                      <div className="flex h-full flex-col items-center justify-center p-3 text-center text-xs text-slate-300">
                        <Film className="mb-2 h-6 w-6 text-slate-400" />
                        <span className="line-clamp-2 break-all">{item.filename}</span>
                      </div>
                    )}
                  </button>

                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      toggleSelect(item.id);
                    }}
                    aria-label={`Select ${item.filename}`}
                    className={`absolute left-2 top-2 flex h-7 w-7 items-center justify-center rounded-full border transition ${
                      isSelected
                        ? "border-brand-500 bg-brand-600 text-white"
                        : "border-white/50 bg-black/40 text-transparent group-hover:text-white/70"
                    }`}
                  >
                    <Check className="h-4 w-4" />
                  </button>

                  {item.media_type === "live_photo" && (
                    <span className="absolute bottom-2 left-2 rounded bg-black/60 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                      LIVE
                    </span>
                  )}
                  {item.is_favorite === 1 && (
                    <Heart className="absolute bottom-2 right-2 h-4 w-4 fill-rose-500 text-rose-500" />
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {activeItem && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4"
          role="dialog"
          aria-modal="true"
        >
          <button
            onClick={() => setActiveItem(null)}
            aria-label="Close viewer"
            className="absolute right-4 top-4 rounded-full bg-slate-800 p-2 text-white hover:bg-slate-700"
          >
            <X className="h-5 w-5" />
          </button>

          <div className="max-h-[90vh] max-w-5xl space-y-3 text-center">
            {["video", "movie", "series", "anime"].includes(activeItem.media_type) ? (
              <div className="space-y-2">
                <video
                  src={useTranscode ? mediaTranscodeUrl(activeItem.id) : mediaStreamUrl(activeItem.id)}
                  controls
                  autoPlay
                  className="max-h-[78vh] w-full rounded-xl bg-black"
                />
                <button
                  onClick={() => setUseTranscode((v) => !v)}
                  className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
                >
                  {useTranscode ? "Switch to Direct Stream" : "Compatibility Transcode (FFmpeg)"}
                </button>
              </div>
            ) : (
              <img
                src={mediaStreamUrl(activeItem.id)}
                alt={activeItem.filename}
                className="max-h-[82vh] rounded-xl object-contain"
              />
            )}
            <p className="text-sm text-slate-300">{activeItem.filename}</p>
          </div>
        </div>
      )}
    </section>
  );
}