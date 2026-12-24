import { ConfirmButton } from "@/components/ConfirmButton";
import { api } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { rupees } from "@/lib/money";

/** Cancel a session. Close to the start, the client first agrees to the practice's late fee, when it has one. */
export function CancelSession({ b, onDone }: { b: { id: number; can_change: boolean; late_fee?: number | null }; onDone: () => void }) {
  const t = useT();
  const late = !b.can_change;
  if (late && b.late_fee == null) return null;
  const question = !late ? t("cancelAsk") : b.late_fee ? t("cancelFee").replace("{fee}", rupees(b.late_fee)) : t("cancelNoReturn");
  return <ConfirmButton label={t("cancelSession")} question={question} yes={t("cancelYes")} no={t("cancelNo")} onConfirm={() => api(`/bookings/${b.id}/cancel${late ? "?accept_fee=true" : ""}`, { method: "POST" }).then(onDone)} />;
}
