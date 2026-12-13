import type { Alert } from "../api/types";
import { humanize } from "./format";

export const alertTitle = (code: string): string => humanize(code);

export function alertDetail({ code, message, value }: Alert): string {
  const text = message.trim();
  const battery = code === "LOW_BATTERY" || code === "CRITICAL_BATTERY";
  const plain = text.toLowerCase().replace(/[.!]$/, "");
  if (plain === alertTitle(code).toLowerCase() || (battery && /^battery (low|critical)$/.test(plain))) {
    return battery && value !== null ? `Battery at ${Math.round(value)}%` : "";
  }
  return text;
}
