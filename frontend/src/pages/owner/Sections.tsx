import { Empty, ErrorMsg, Loading } from "@/components/states";
import { useFetch } from "@/lib/useFetch";
import { fmt, type Schemas } from "../client/common";
import { Billing } from "./Billing";
import { Companies } from "./Companies";
import { OwnerPage } from "./common";
import { PlanPage } from "./Plan";
import { WebAddress } from "./WebAddress";

function Enquiries({ p }: { p: Schemas["PracticeItemOut"] }) {
  const { data, error, loading } = useFetch<Schemas["EnquiryOut"][]>(`/owner/practices/${p.id}/enquiries`);
  if (loading && !data) return <Loading />;
  if (error != null) return <ErrorMsg error={error} />;
  if (!data?.length) return <Empty>No enquiries for {p.name} yet. Messages from its public page appear here.</Empty>;
  return (
    <ul className="space-y-2">
      {data.map((m) => (
        <li key={m.id} className="rounded-md border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{m.name}</span>
            <a className="break-all text-primary hover:underline" href={`mailto:${m.email}`}>{m.email}</a>
            <span className="ml-auto text-xs text-muted-foreground">{p.name} · {fmt(m.created_at)}</span>
          </div>
          <p className="mt-1 whitespace-pre-wrap break-words">{m.message}</p>
        </li>
      ))}
    </ul>
  );
}

export const OwnerPayments = () => <OwnerPage title="Payments" subtitle="What came in, what is owed, and how clients pay." render={(p) => <Billing key={p.id} practice={p} />} />;
export const OwnerCompanies = () => <OwnerPage title="Companies" subtitle="Offer counselling to an employer's staff. The company pays, and never learns who came." render={(p) => <Companies key={p.id} p={p} />} />;
export const OwnerAddress = () => <OwnerPage title="Your own web address" subtitle="Show your practice page at an address you own." render={(p) => <WebAddress key={p.id} p={p} />} />;
export const OwnerPlan = () => <OwnerPage title="Plan" subtitle="What your practice has from Saarthi." render={(p) => <PlanPage key={p.id} p={p} />} />;
export const OwnerEnquiries = () => <OwnerPage title="Enquiries" subtitle="Messages from your public page." render={(p) => <Enquiries key={p.id} p={p} />} />;
