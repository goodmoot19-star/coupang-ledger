export function won(value: number): string {
  return `${Math.round(value).toLocaleString("ko-KR")}원`;
}

export function unitWon(value: number): string {
  return `${value.toLocaleString("ko-KR", { maximumFractionDigits: 2 })}원`;
}

export function signedWon(value: number): string {
  if (value === 0) return "0원";
  return `${value < 0 ? "−" : ""}${Math.abs(Math.round(value)).toLocaleString("ko-KR")}원`;
}

export function monthLabel(month: string): string {
  const [year, m] = month.split("-");
  return `${year}년 ${Number(m)}월`;
}

export function shortMonth(month: string): string {
  return `${Number(month.split("-")[1])}월`;
}

const WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"];

export function dayLabel(isoDate: string): string {
  const d = new Date(`${isoDate}T00:00:00+09:00`);
  const kst = new Date(d.getTime() + 9 * 3600 * 1000);
  return `${kst.getUTCMonth() + 1}월 ${kst.getUTCDate()}일 (${WEEKDAYS[kst.getUTCDay()]})`;
}

export function shortDay(isoDate: string): string {
  const [, m, d] = isoDate.split("-");
  return `${Number(m)}/${Number(d)}`;
}

export function daysUntil(isoDate: string, today: string): number {
  const a = Date.parse(`${isoDate}T00:00:00+09:00`);
  const b = Date.parse(`${today}T00:00:00+09:00`);
  return Math.round((a - b) / 86_400_000);
}

/** "12분 전", "3시간 전", "2일 전" */
export function ago(iso: string, now: Date = new Date()): string {
  const minutes = Math.max(0, Math.round((now.getTime() - Date.parse(iso)) / 60_000));
  if (minutes < 1) return "방금";
  if (minutes < 60) return `${minutes}분 전`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}시간 전`;
  return `${Math.round(hours / 24)}일 전`;
}

export function freshness(iso: string | null, now: Date = new Date()): "fresh" | "stale" | "old" {
  if (!iso) return "old";
  const hours = (now.getTime() - Date.parse(iso)) / 3_600_000;
  if (hours < 2) return "fresh";
  if (hours < 24) return "stale";
  return "old";
}

export function kstDateTime(iso: string): string {
  const d = new Date(Date.parse(iso) + 9 * 3600 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
