import { Avatar } from "@/components/Avatar";
import { Suspense, useEffect, useState } from "react";
import { Menu, X } from "lucide-react";
import { Link, Navigate, Outlet, useLocation } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { homeFor, useAuth } from "@/lib/auth";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Loading } from "@/components/states";
import { SignBackIn } from "@/components/SignBackIn";
import { useT } from "@/lib/i18n";
import { Bell } from "@/components/Bell";
import { Footer } from "@/components/Footer";
import { Mark, Wordmark } from "@/components/Wordmark";
import { useSite } from "@/lib/site";
import { BottomNav, SideNav, useOwnPages } from "@/components/SideNav";

export const CRISIS_NOTICE = "If you are in crisis or thinking of harming yourself, call Tele-MANAS 14416 now.";
export const SUPPORT_NOTICE = "This is skill-building support, not a replacement for therapy.";
const CRISIS_NOTICE_HI = "अगर आप संकट में हैं या खुद को नुकसान पहुँचाने के बारे में सोच रहे हैं, तो अभी Tele-MANAS 14416 पर कॉल करें।";
const SUPPORT_NOTICE_HI = "यह कौशल-निर्माण सहायता है, थेरेपी का विकल्प नहीं।";

const TITLES: [string, string][] = [["/login", "Log in"], ["/forgot-password", "Reset password"], ["/reset-password", "Reset password"], ["/account", "My account"], ["/signup", "Sign up"], ["/p/", "Practice"], ["/client", "My space"], ["/therapist", "Therapist"], ["/owner", "Practice owner"], ["/admin", "Admin"], ["/directory", "Find a therapist"], ["/match", "Find a therapist who fits"], ["/for-practices", "For practices"], ["/therapists/", "Therapist profile"], ["/resources/", "Resource"], ["/privacy", "Privacy"], ["/terms", "Terms"], ["/safety", "Safety"], ["/contact", "Contact"], ["/continue", "Your invitation"], ["/join", "Company programme"], ["/company-report", "Company report"], ["/company-invoice", "Company invoice"], ["/front-desk", "Join the front desk"], ["/desk", "Front desk"], ["/care-record", "Care record"]];

export function Layout() {
  const { pathname } = useLocation();
  const own = useSite()?.name;  // a practice's own web address carries its name, and does not list other therapists
  useEffect(() => {
    const hit = TITLES.find(([p]) => pathname.startsWith(p));
    const site = own ?? "Saarthi";
    document.title = hit ? `${hit[1]} · ${site}` : site;
  }, [pathname, own]);
  const { user, logout, signedOut } = useAuth();
  const t = useT();
  const [stillIn, setStillIn] = useState(false);
  const hindi = user?.language === "hi";
  useEffect(() => { document.documentElement.lang = hindi ? "hi" : "en"; }, [hindi]);
  const [open, setOpen] = useState(false);
  const wide = ["/", "/match", "/for-practices"].includes(pathname) || pathname.startsWith("/directory") || pathname.startsWith("/p/");
  const pages = useOwnPages(user?.role);
  const box = wide || pages.length ? "max-w-6xl" : "max-w-5xl";
  useEffect(() => setOpen(false), [pathname]);
  return (
    <div className="min-h-screen flex flex-col">
      <header className="print:hidden sticky top-0 z-40 border-b bg-background/90 backdrop-blur">
        <div className={`mx-auto flex h-16 ${box} items-center justify-between gap-2 px-4 sm:px-6`}>
          {own ? <Link to="/" className="truncate font-semibold">{own}</Link> : <Link to="/" aria-label="Saarthi home"><Mark className="sm:hidden" /><Wordmark className="hidden sm:inline-flex" /></Link>}
          {user ? (
            <nav className="flex items-center gap-1 text-sm sm:gap-2">
              <Button variant="ghost" className="whitespace-nowrap px-2 sm:px-4" asChild><Link to={homeFor(user.role)}><Avatar name={user.name} size={24} />{t("lySpace")}</Link></Button>
              <Bell />
              <Button variant="ghost" className="whitespace-nowrap px-2 sm:px-4" asChild><Link to="/account">{t("lyAccount")}</Link></Button>
              <Button variant="outline" className="whitespace-nowrap px-3 sm:px-4" onClick={() => { setStillIn(false); logout().catch(() => setStillIn(true)); }}>{t("lyLogout")}</Button>
            </nav>
          ) : (
            <>
              <nav className="hidden items-center gap-2 text-sm md:flex">
                {!own && <><Button variant="ghost" asChild><Link to="/directory">Find a therapist</Link></Button><Button variant="ghost" asChild><Link to="/for-practices">For practices</Link></Button></>}
                <Button variant="ghost" asChild><Link to="/login">Log in</Link></Button>
                <Button variant="accent" asChild><Link to="/signup">Sign up</Link></Button>
              </nav>
              <Button variant="ghost" className="px-2 md:hidden" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} aria-controls="mobile-nav" onClick={() => setOpen((o) => !o)}>
                {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
              </Button>
            </>
          )}
        </div>
        {!user && open && (
          <nav id="mobile-nav" className={`mx-auto flex ${box} flex-col gap-1 border-t px-4 py-3 text-sm sm:px-6 md:hidden`}>
            {!own && <><Button variant="ghost" className="justify-start" asChild><Link to="/directory">Find a therapist</Link></Button><Button variant="ghost" className="justify-start" asChild><Link to="/for-practices">For practices</Link></Button></>}
            <Button variant="ghost" className="justify-start" asChild><Link to="/login">Log in</Link></Button>
            <Button variant="accent" asChild><Link to="/signup">Sign up</Link></Button>
          </nav>
        )}
      </header>
      {stillIn && <p role="alert" className="border-b bg-destructive/5 px-4 py-2 text-center text-sm text-destructive">{t("lyLogoutFailed")}</p>}
      {user && signedOut === "expired" && <SignBackIn />}
      {user?.role === "client" && (
        <div className="print:hidden border-b bg-primary-soft text-sm text-center px-4 py-2">
          <p className="font-medium">{user.language === "hi" ? CRISIS_NOTICE_HI : CRISIS_NOTICE}</p>
          <p className="text-muted-foreground">{user.language === "hi" ? SUPPORT_NOTICE_HI : SUPPORT_NOTICE}</p>
        </div>
      )}
      <div className={`mx-auto flex w-full ${box} flex-1 gap-6 px-4 sm:px-6`}>
        {pages.length > 0 && <SideNav sections={pages} label={own ?? "Saarthi"} />}
        <main className="w-full min-w-0 flex-1 py-6">
          {user?.needs_two_step && pathname !== "/account" ? <Navigate to="/account" replace /> : <ErrorBoundary key={pathname}><Suspense fallback={<Loading />}><Outlet /></Suspense></ErrorBoundary>}
        </main>
      </div>
      <Footer wide={wide || pages.length > 0} />
      {pages.length > 0 && <BottomNav sections={pages} label={own ?? "Saarthi"} />}
    </div>
  );
}
