// The backend sends money in paise; the page shows rupees

const RUPEES = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 2,
});

export function rupees(paise: number | null | undefined) {
  if (paise === null || paise === undefined) return "—";
  return RUPEES.format(paise / 100);
}

// "₹120.00 more than last week", "₹30.00 less than last week" or "Same as last week"
export function againstLastWeek(thisWeek: number, lastWeek: number) {
  const change = thisWeek - lastWeek;
  if (change === 0) return "Same as last week";
  const word = change > 0 ? "more" : "less";
  return `${rupees(Math.abs(change))} ${word} than last week`;
}

// Short axis labels: 950 -> "₹950", 1250 -> "₹1.3k"
export function shortRupees(amount: number) {
  if (amount >= 1000) return `₹${(amount / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return `₹${Math.round(amount)}`;
}
