import { Navigate } from "react-router-dom";
import { LoginRedirect } from "@/components/LoginRedirect";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useAuth } from "@/lib/auth";
import { useFetch } from "@/lib/useFetch";
import type { Schemas } from "../client/common";

export type Practice = Schemas["PracticeItemOut"];

export function RequireOwner({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <Loading />;
  if (!user) return <LoginRedirect />;
  if (user.role !== "practice_owner") return <Navigate to="/" replace />;
  return <>{children}</>;
}

function Each({ render }: { render: (p: Practice) => React.ReactNode }) {
  const { data, error } = useFetch<Schemas["PracticesOut"]>("/practices");
  if (error != null) return <ErrorMsg error={error} />;
  if (!data) return <Loading />;
  if (!data.items.length) return <Empty>Set up your practice first, on the overview page.</Empty>;
  return <>{data.items.map(render)}</>;
}

/** One part of running a practice, shown for each practice the person owns. */
export function OwnerPage({ title, subtitle, render }: { title: string; subtitle: string; render: (p: Practice) => React.ReactNode }) {
  return <RequireOwner><div className="space-y-5"><PageHeader title={title} subtitle={subtitle} /><Each render={render} /></div></RequireOwner>;
}
