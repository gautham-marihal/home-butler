// The phone number on order previews: an Indian mobile number, 10 digits starting with
// 6, 7, 8 or 9. The backend checks it too; this only keeps Save off until it fits.

export const PHONE_RULE = "10 digits, starting with 6, 7, 8 or 9";

// "+91 98450-12345", "098450 12345" or "9845012345" -> "9845012345"; null if it does not fit
export function cleanPhone(text: string) {
  let digits = text.replace(/[\s()-]/g, "");
  if (digits.startsWith("+91")) digits = digits.slice(3);
  else if (digits.startsWith("91") && digits.length === 12) digits = digits.slice(2);
  else if (digits.startsWith("0") && digits.length === 11) digits = digits.slice(1);
  return /^[6-9]\d{9}$/.test(digits) ? digits : null;
}
