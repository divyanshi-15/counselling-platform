/** Amounts travel as whole paise. */
export const rupees = (paise: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: paise % 100 ? 2 : 0 }).format(paise / 100);
export const newKey = () => crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
