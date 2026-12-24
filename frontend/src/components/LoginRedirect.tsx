import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "@/lib/auth";

/** Sends a signed-out visitor to the login page and, unless they chose to log out, back here afterwards. */
export function LoginRedirect() {
  const { pathname } = useLocation();
  const { signedOut } = useAuth();
  if (signedOut === "chosen") return <Navigate to="/login" replace />;
  const query = new URLSearchParams({ next: pathname, ...(signedOut === "expired" ? { expired: "1" } : {}) });
  return <Navigate to={`/login?${query}`} replace />;
}
