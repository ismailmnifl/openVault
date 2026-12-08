import { useState } from "react";
import { Film, FolderCog, Images, Lock, Moon, Sparkles, Sun } from "lucide-react";
import { LibraryView } from "./components/LibraryView";
import { OrganizeView, SystemView } from "./components/SystemAndOrganizeView";
import { VaultView, WatchHubView } from "./components/VaultAndWatchView";

type Page = "library" | "watch" | "organize" | "vault" | "system";

export default function App() {
  const [page, setPage] = useState<Page>("library");
  const [dark, setDark] = useState(true);
  const [toast, setToast] = useState<{ msg: string; type: "info" | "error" } | null>(null);

  function notify(msg: string, type: "info" | "error" = "info") {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 3500);
  }

  function toggleTheme() {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
  }

  const navItems: Array<{ id: Page; label: string; icon: typeof Images }> = [
    { id: "library", label: "Library", icon: Images },
    { id: "watch", label: "Watch Hub", icon: Film },
    { id: "organize", label: "Organize & AI", icon: Sparkles },
    { id: "vault", label: "Private Vault", icon: Lock },
    { id: "system", label: "System & Sync", icon: FolderCog },
  ];

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/80 backdrop-blur dark:border-slate-800 dark:bg-slate-950/80">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-600 font-bold text-white">
              OV
            </div>
            <span className="text-lg font-bold tracking-tight">openVault</span>
          </div>

          <nav aria-label="Primary" className="hidden gap-1 md:flex">
            {navItems.map((n) => {
              const Icon = n.icon;
              return (
                <button
                  key={n.id}
                  onClick={() => setPage(n.id)}
                  className={`flex min-h-[40px] items-center gap-2 rounded-lg px-3 text-sm font-medium transition ${
                    page === n.id
                      ? "bg-brand-600 text-white"
                      : "text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  {n.label}
                </button>
              );
            })}
          </nav>

          <button
            onClick={toggleTheme}
            aria-label="Toggle dark/light theme"
            className="flex h-10 w-10 items-center justify-center rounded-lg border border-slate-200 dark:border-slate-800"
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>

        <nav aria-label="Mobile" className="flex overflow-x-auto border-t border-slate-200 px-2 py-1.5 md:hidden dark:border-slate-800">
          {navItems.map((n) => (
            <button
              key={n.id}
              onClick={() => setPage(n.id)}
              className={`shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium ${
                page === n.id ? "bg-brand-600 text-white" : "text-slate-500"
              }`}
            >
              {n.label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl p-4 sm:p-6">
        {page === "library" && <LibraryView onToast={notify} />}
        {page === "watch" && <WatchHubView onToast={notify} />}
        {page === "organize" && <OrganizeView onToast={notify} />}
        {page === "vault" && <VaultView onToast={notify} />}
        {page === "system" && <SystemView onToast={notify} />}
      </main>

      {toast && (
        <div
          role="status"
          className={`fixed bottom-5 right-5 z-50 rounded-xl px-4 py-3 text-sm font-medium text-white shadow-lg ${
            toast.type === "error" ? "bg-rose-600" : "bg-slate-900 dark:bg-brand-600"
          }`}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}