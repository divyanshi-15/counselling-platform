import { Component, type ReactNode } from "react";
import { Button } from "@/components/ui/button";

/** Keeps the header, crisis notice and footer on screen when a page fails, for example after an update replaced its files. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="mx-auto max-w-md space-y-3 py-10 text-center">
        <h1 className="font-display text-2xl font-semibold">This page could not be shown</h1>
        <p className="text-muted-foreground">Your saved information is safe. Reloading usually fixes this.</p>
        <Button onClick={() => window.location.reload()}>Reload the page</Button>
      </div>
    );
  }
}
