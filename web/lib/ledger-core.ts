/**
 * 장부 계산 (Supabase 모드에서 사용).
 *
 * collector/ledger/report.py 와 export.py 의 계산을 그대로 옮겼다.
 * tests/parity.test.ts 가 같은 원본 데이터로 파이썬 결과와 숫자가 같은지 확인한다.
 * 이 파일은 다른 파일을 가져오지 않는다(테스트에서 Node로 바로 실행하기 위해).
 */

import type { DailyOrderPreviews, OrderChannel, ReportSaleItem } from "./daily-reports";

export type RawOrder = {
  order_id: string;
  vendor_item_id: string;
  product_name?: string;
  source?: string;
  ordered_at: string;
  quantity: number;
  order_amount: number;
};
export type RawClaim = {
  receipt_id: string;
  order_id: string;
  vendor_item_id: string;
  claim_status: string;
  quantity: number;
};
export type RawSale = {
  sale_key?: string;
  vendor_item_id: string;
  product_name: string;
  recognition_date: string;
  quantity: number;
  settlement_amount: number;
};
export type RawPayout = {
  settlement_date: string;
  status: string;
  recognition_from: string;
  recognition_to: string;
  final_amount: number;
};
export type RawCost = { vendor_item_id: string; unit_cost: number; effective_from: string };
export type RawSaleCost = { sale_key: string; quantity: number; cost_amount: number };
export type RawExpense = { expense_date: string; amount: number };
export type RawRun = {
  started_at: string;
  finished_at: string | null;
  status: string;
  mode: string;
  error: string | null;
  counts_json?: { rocket_growth_orders?: number; rocket_growth_failed?: number } | null;
};
export type RawLedger = {
  orders: RawOrder[];
  claims: RawClaim[];
  sales: RawSale[];
  payouts: RawPayout[];
  product_costs: RawCost[];
  inventory_sale_costs?: RawSaleCost[];
  expenses: RawExpense[];
  sync_runs: RawRun[];
};
export type LedgerMeta = { today: string; mode: "mock" | "live"; keyExpiresOn: string | null };

export const COMPLETED_CLAIMS = new Set(["CANCEL_COMPLETED", "RETURNS_COMPLETED", "CANCEL", "RETURNS_COMPLETE"]);
const MONTHS_TO_SHOW = 4;
const KEY_WARN_DAYS = 14;

/** 날짜·시각 문자열을 한국 날짜(YYYY-MM-DD)로. Supabase는 UTC로 돌려주므로 꼭 바꿔야 한다. */
export function kstDate(value: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const ms = Date.parse(value.includes("T") || value.includes(" ") ? value : `${value}T00:00:00+09:00`);
  return new Date(ms + 9 * 3_600_000).toISOString().slice(0, 10);
}

export function monthsBack(today: string, count = MONTHS_TO_SHOW): string[] {
  let [y, m] = today.split("-").map(Number);
  const out: string[] = [];
  for (let i = 0; i < count; i++) {
    out.push(`${y}-${String(m).padStart(2, "0")}`);
    m -= 1;
    if (m === 0) {
      m = 12;
      y -= 1;
    }
  }
  return out;
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

function costIndex(costs: RawCost[]) {
  const byItem = new Map<string, { from: string; cost: number }[]>();
  for (const c of costs) {
    const list = byItem.get(c.vendor_item_id) ?? [];
    list.push({ from: kstDate(c.effective_from), cost: Number(c.unit_cost) });
    byItem.set(c.vendor_item_id, list);
  }
  for (const list of byItem.values()) list.sort((a, b) => b.from.localeCompare(a.from));
  return (vendorItemId: string, day: string): number | null => {
    const hit = byItem.get(vendorItemId)?.find((c) => c.from <= day);
    return hit ? hit.cost : null;
  };
}

function pyRound1(x: number): number {
  return Math.round(x * 10) / 10;
}

export function dailyOrderPreviews(orders: RawOrder[], mode: LedgerMeta["mode"] = "live"): DailyOrderPreviews {
  const days = new Map<string, Partial<Record<OrderChannel, Map<string, ReportSaleItem>>>>();
  for (const order of orders) {
    if ((order.source === "mock") !== (mode === "mock")) continue;
    const channel = order.source === "rocket_growth_api" ? "growth" : order.source === "api" || order.source === "mock" ? "seller" : null;
    if (!channel) continue;
    const date = kstDate(order.ordered_at);
    const byChannel = days.get(date) ?? {};
    const items = byChannel[channel] ?? new Map<string, ReportSaleItem>();
    const item = items.get(order.vendor_item_id) ?? { vendorItemId: order.vendor_item_id, name: "", channel, amount: 0, quantity: 0 };
    item.quantity += Number(order.quantity);
    item.amount += Number(order.order_amount);
    if (order.product_name && order.product_name > item.name) item.name = order.product_name;
    items.set(order.vendor_item_id, item);
    byChannel[channel] = items;
    days.set(date, byChannel);
  }
  return Object.fromEntries([...days].map(([date, channels]) => [date, Object.fromEntries(
    Object.entries(channels).map(([channel, items]) => [channel, [...items.values()]]),
  )]));
}

export function buildSnapshot(raw: RawLedger, meta: LedgerMeta) {
  const months = monthsBack(meta.today);
  const costOn = costIndex(raw.product_costs);
  const saleCosts = new Map((raw.inventory_sale_costs ?? []).map((row) => [row.sale_key, row]));

  const orders = raw.orders.map((o) => ({ ...o, day: kstDate(o.ordered_at), qty: Number(o.quantity), amt: Number(o.order_amount) }));
  const orderByKey = new Map<string, (typeof orders)[number][]>();
  for (const o of orders) {
    const key = `${o.order_id}|${o.vendor_item_id}`;
    orderByKey.set(key, [...(orderByKey.get(key) ?? []), o]);
  }
  const claims = raw.claims.filter((c) => COMPLETED_CLAIMS.has(c.claim_status));
  const sales = raw.sales.map((s) => {
    const day = kstDate(s.recognition_date);
    const qty = Number(s.quantity);
    const tracked = s.sale_key ? saleCosts.get(s.sale_key) : undefined;
    if (tracked && qty !== 0 && Number(tracked.quantity) === qty) {
      const cost = Number(tracked.cost_amount);
      return { ...s, day, qty, cost, unitCost: Math.round(cost / qty) };
    }
    const unitCost = costOn(s.vendor_item_id, day);
    return { ...s, day, qty, unitCost, cost: unitCost === null ? null : unitCost * qty };
  });

  // 취소·반품 금액을 그 주문의 주문일에 붙인다
  const claimed = claims.flatMap((c) =>
    (orderByKey.get(`${c.order_id}|${c.vendor_item_id}`) ?? []).map((o) => ({
      receipt: c.receipt_id,
      day: o.day,
      amount: o.qty ? (o.amt * Number(c.quantity)) / o.qty : 0,
    })),
  );

  const summaries: Record<string, unknown> = {};
  const products: Record<string, unknown> = {};
  const daily: Record<string, unknown> = {};

  for (const month of months) {
    const inMonth = (day: string) => day.startsWith(month);
    const mOrders = orders.filter((o) => inMonth(o.day));
    const mClaims = claimed.filter((c) => inMonth(c.day));
    const mSales = sales.filter((s) => inMonth(s.day));

    let settlement = 0;
    let profit = 0;
    const missing = new Map<string, string>();
    for (const s of mSales) {
      const settle = Number(s.settlement_amount);
      settlement += settle;
      if (s.vendor_item_id === "DELIVERY") {
        profit += settle;
        continue;
      }
      if (s.cost === null) {
        missing.set(s.vendor_item_id, s.product_name);
        continue;
      }
      profit += settle - s.cost;
    }
    const expenses = raw.expenses
      .filter((e) => inMonth(kstDate(e.expense_date)))
      .reduce((sum, e) => sum + Number(e.amount), 0);
    const orderGross = mOrders.reduce((sum, o) => sum + o.amt, 0);
    const orderClaimed = Math.round(mClaims.reduce((sum, c) => sum + c.amount, 0));

    summaries[month] = {
      orderNet: orderGross - orderClaimed,
      orderGross,
      orderClaimed,
      orderCount: new Set(mOrders.map((o) => o.order_id)).size,
      claimCount: new Set(mClaims.map((c) => c.receipt)).size,
      settlement,
      profit,
      expenses,
      profitAfterExpenses: profit - expenses,
      missingCost: [...missing.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([vendorItemId, name]) => ({ vendorItemId, name })),
    };

    // 상품별
    const byItem = new Map<string, { name: string; rows: typeof sales }>();
    for (const s of mSales) {
      if (s.vendor_item_id === "DELIVERY") continue;
      const item = byItem.get(s.vendor_item_id) ?? { name: s.product_name, rows: [] };
      if (s.product_name > item.name) item.name = s.product_name;
      item.rows.push(s);
      byItem.set(s.vendor_item_id, item);
    }
    const rows = [...byItem.entries()].map(([vendorItemId, item]) => {
      let quantity = 0;
      let settle = 0;
      let cost = 0;
      let missingCost = false;
      let unitCost: number | null = null;
      for (const sale of item.rows.sort((a, b) => a.day.localeCompare(b.day) || (a.sale_key ?? "").localeCompare(b.sale_key ?? ""))) {
        quantity += sale.qty;
        settle += Number(sale.settlement_amount);
        if (sale.cost === null) missingCost = true;
        else {
          unitCost = sale.unitCost;
          cost += sale.cost;
        }
      }
      const rowProfit = missingCost ? null : settle - cost;
      return {
        vendorItemId,
        name: item.name,
        quantity,
        settlement: settle,
        cost,
        profit: rowProfit,
        missingCost,
        unitCost,
        margin: rowProfit !== null && settle ? pyRound1((rowProfit / settle) * 100) : null,
      };
    });
    rows.sort((a, b) => Number(!a.missingCost) - Number(!b.missingCost) || b.settlement - a.settlement);
    products[month] = rows;

    // 하루별
    const [y, m] = month.split("-").map(Number);
    const lastDay = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const days = Array.from({ length: lastDay }, (_, i) => ({
      date: `${month}-${String(i + 1).padStart(2, "0")}`,
      orders: 0,
      settlement: 0,
    }));
    const dayMap = new Map(days.map((d) => [d.date, d]));
    for (const o of mOrders) dayMap.get(o.day)!.orders += o.amt;
    const claimByDay = new Map<string, number>();
    for (const c of mClaims) claimByDay.set(c.day, (claimByDay.get(c.day) ?? 0) + c.amount);
    for (const [day, amt] of claimByDay) dayMap.get(day)!.orders -= Math.round(amt);
    for (const s of mSales) dayMap.get(s.day)!.settlement += Number(s.settlement_amount);
    daily[month] = days;
  }

  // 지급: 날짜·상태별로 묶어 최근 12개
  const payoutGroups = new Map<string, { date: string; status: string; amount: number; from: string; to: string }>();
  for (const p of raw.payouts) {
    const date = kstDate(p.settlement_date);
    const key = `${date}|${p.status}`;
    const g = payoutGroups.get(key) ?? { date, status: p.status, amount: 0, from: kstDate(p.recognition_from), to: kstDate(p.recognition_to) };
    g.amount += Number(p.final_amount);
    if (kstDate(p.recognition_from) < g.from) g.from = kstDate(p.recognition_from);
    if (kstDate(p.recognition_to) > g.to) g.to = kstDate(p.recognition_to);
    payoutGroups.set(key, g);
  }
  const payouts = [...payoutGroups.values()].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 12);

  const runs = [...raw.sync_runs]
    .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
    .slice(0, 10)
    .map((r) => ({ startedAt: r.started_at, finishedAt: r.finished_at, status: r.status, mode: r.mode, error: r.error,
      rocketGrowth: r.counts_json?.rocket_growth_failed ? "failed" as const
        : typeof r.counts_json?.rocket_growth_orders === "number" ? "success" as const : undefined }));
  const lastSuccess = raw.sync_runs
    .filter((r) => r.status === "success" && r.finished_at)
    .sort((a, b) => Date.parse(b.finished_at!) - Date.parse(a.finished_at!))[0];

  const warnings: string[] = [];
  if (meta.keyExpiresOn) {
    const left = daysBetween(meta.today, meta.keyExpiresOn);
    if (left < 0) warnings.push(`쿠팡 API 키가 ${meta.keyExpiresOn}에 만료됐습니다. WING에서 재발급하세요.`);
    else if (left <= KEY_WARN_DAYS)
      warnings.push(`쿠팡 API 키가 ${left}일 뒤(${meta.keyExpiresOn}) 만료됩니다. WING에서 재발급하세요.`);
  }
  if (runs[0] && (runs[0].status === "failed" || runs[0].status === "interrupted")) {
    warnings.push(`최근 수집이 실패했습니다: ${runs[0].error ?? runs[0].status}`);
  }

  return {
    generatedAt: new Date().toISOString(),
    today: meta.today,
    mode: meta.mode,
    lastSync: lastSuccess?.finished_at ?? null,
    keyExpiresOn: meta.keyExpiresOn,
    warnings,
    months,
    summaries,
    daily,
    orderPreviews: dailyOrderPreviews(raw.orders, meta.mode),
    products,
    payouts,
    runs,
  };
}
