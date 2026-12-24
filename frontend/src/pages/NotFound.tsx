import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-md space-y-3 py-10 text-center">
      <h1 className="font-display text-2xl font-semibold">Page not found</h1>
      <p className="text-muted-foreground">The link may be old, or the page may have moved.</p>
      <div className="flex justify-center gap-2">
        <Button asChild><Link to="/">Go to the home page</Link></Button>
        <Button variant="outline" asChild><Link to="/directory">Find a therapist</Link></Button>
      </div>
    </div>
  );
}
