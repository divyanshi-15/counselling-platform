import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "./api";

type Site = { slug: string | null; name: string | null };
const SAARTHI: Site = { slug: null, name: null };
const Ctx = createContext<Site | null>(null);
/** The practice whose own web address this is, if any. Null while that is not known yet. */
export const useSite = () => useContext(Ctx);

export function SiteProvider({ children }: { children: ReactNode }) {
  const [site, setSite] = useState<Site | null>(null);
  useEffect(() => { api<Site>("/site").then(setSite).catch(() => setSite(SAARTHI)); }, []);
  return <Ctx.Provider value={site}>{children}</Ctx.Provider>;
}
