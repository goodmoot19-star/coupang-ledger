/**
 * 장부 데이터 읽기.
 *
 * - Supabase 모드(web/.env.local 에 주소와 Publishable key가 있을 때): 로그인한 사용자로 Supabase에서 원본 표를 읽어
 *   lib/ledger-core.ts 로 계산한다.
 * - 파일 모드: 수집기가 만든 data/snapshot.json 을 읽는다(로그인 없음, 같은 와이파이 시연용).
 * 두 경우 모두 같은 Snapshot 모양을 돌려주므로 화면 코드는 이 파일의 타입만 알면 된다.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";
import type { SalesDay } from "./daily-sales";
import type { DailyOrderPreviews } from "./daily-reports";
import { supabaseEnabled } from "./supabase/server";

export type MonthSummary = {
  orderNet: number;
  orderGross: number;
  orderClaimed: number;
  orderCount: number;
  claimCount: number;
  settlement: number;
  profit: number;
  expenses: number;
  profitAfterExpenses: number;
  missingCost: { vendorItemId: string; name: string }[];
};

export type ProductRow = {
  vendorItemId: string;
  name: string;
  quantity: number;
  settlement: number;
  cost: number;
  profit: number | null;
  margin: number | null;
  missingCost: boolean;
  unitCost: number | null;
};

export type DailyRow = { date: string; orders: number; settlement: number };

export type Payout = {
  date: string;
  amount: number;
  status: string; // SUBJECT(예정) | DONE(지급완료)
  from: string;
  to: string;
};

export type SyncRun = {
  startedAt: string;
  finishedAt: string | null;
  status: "running" | "success" | "failed" | "interrupted";
  mode: "mock" | "live";
  error: string | null;
  rocketGrowth?: "failed" | "success";
};

export type Snapshot = {
  generatedAt: string;
  today: string;
  mode: "mock" | "live";
  lastSync: string | null;
  keyExpiresOn: string | null;
  warnings: string[];
  months: string[];
  summaries: Record<string, MonthSummary>;
  daily: Record<string, DailyRow[]>;
  dailyMargins?: Record<string, SalesDay[]>;
  orderPreviews?: DailyOrderPreviews;
  products: Record<string, ProductRow[]>;
  payouts: Payout[];
  runs: SyncRun[];
};

const SNAPSHOT_PATH = process.env.LEDGER_SNAPSHOT_PATH ?? path.join(process.cwd(), "data", "snapshot.json");

export { supabaseEnabled } from "./supabase/server";

export async function getSnapshot(): Promise<Snapshot | null> {
  if (supabaseEnabled()) {
    const { loadSnapshotFromSupabase } = await import("./supabase/load");
    return loadSnapshotFromSupabase();
  }
  try {
    // 실행 중에 수집기가 새로 쓰는 파일이라 빌드에 포함하지 않는다.
    const text = await readFile(/*turbopackIgnore: true*/ SNAPSHOT_PATH, "utf-8");
    return JSON.parse(text) as Snapshot;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}

/** ?month= 값이 장부에 있는 달이면 그 달, 아니면 가장 최근 달 */
export function pickMonth(snapshot: Snapshot, requested: string | string[] | undefined): string {
  const value = Array.isArray(requested) ? requested[0] : requested;
  return value && snapshot.months.includes(value) ? value : snapshot.months[0];
}

/** 이익 영수증: 정산액에서 무엇을 빼서 예상이익이 되었는지 */
export function profitBreakdown(summary: MonthSummary, products: ProductRow[]) {
  const excluded = products.filter((p) => p.missingCost).reduce((sum, p) => sum + p.settlement, 0);
  const cost = products.filter((p) => !p.missingCost).reduce((sum, p) => sum + p.cost, 0);
  return {
    settlement: summary.settlement,
    excluded,
    cost,
    expenses: summary.expenses,
    profit: summary.profitAfterExpenses,
  };
}
