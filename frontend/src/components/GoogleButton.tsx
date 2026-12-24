import { Button } from "@/components/ui/button";
import { useFetch } from "@/lib/useFetch";

/** Shown only where the site has Google sign-in set up. A plain link: Google sends the person back here. */
export function GoogleButton({ role }: { role?: string }) {
  const { data } = useFetch<{ google: boolean }>("/config");
  if (!data?.google) return null;
  return (
    <div className="space-y-3">
      <p className="flex items-center gap-3 text-xs text-muted-foreground before:h-px before:flex-1 before:bg-border after:h-px after:flex-1 after:bg-border">or</p>
      <Button variant="outline" className="w-full" asChild><a href={`/api/auth/google/start${role ? `?role=${role}` : ""}`}>Continue with Google</a></Button>
    </div>
  );
}
