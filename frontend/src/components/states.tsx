import { Loader2 } from "lucide-react";

export const Loading = () => (
  <p className="flex items-center gap-2 py-4 text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> {document.documentElement.lang === "hi" ? "लोड हो रहा है…" : "Loading…"}</p>
);
export const Empty = ({ children }: { children: React.ReactNode }) => (
  <p className="rounded-2xl border border-dashed bg-card p-8 text-center text-muted-foreground">{children}</p>
);
export const ErrorMsg = ({ error }: { error: unknown }) => (
  <p role="alert" className="rounded-xl border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
    {error instanceof Error ? error.message : document.documentElement.lang === "hi" ? "कुछ गड़बड़ हुई।" : "Something went wrong."}
  </p>
);
