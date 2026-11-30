export const LOCATION_NAMES = {
  ordered: "주문 완료 · 중국 입고 전",
  china: "중국 창고",
  transit: "운송 중",
  domestic: "국내 창고 · 판매자 배송",
  growth: "로켓그로스",
  domestic_check: "국내 창고 · 반품 검수",
  growth_check: "로켓그로스 · 반품 검수",
  china_bad: "중국 창고 · 불량",
  domestic_bad: "국내 창고 · 불량",
  growth_bad: "로켓그로스 · 불량",
};

export type Location = keyof typeof LOCATION_NAMES;
export type Channel = "domestic" | "growth";

export const STOCK_ROUTES: Record<string, { label: string; from: Location; to: Location | null; kind: string }> = {
  china: { label: "중국 창고 입고", from: "ordered", to: "china", kind: "transfer" },
  dispatch: { label: "중국 출고 · 운송 시작", from: "china", to: "transit", kind: "transfer" },
  domestic: { label: "국내 창고 입고", from: "transit", to: "domestic", kind: "transfer" },
  growth: { label: "로켓그로스 입고", from: "transit", to: "growth", kind: "transfer" },
  domestic_dispatch: { label: "국내 창고에서 이동 출고", from: "domestic", to: "transit", kind: "transfer" },
  growth_dispatch: { label: "로켓그로스에서 이동 출고", from: "growth", to: "transit", kind: "transfer" },
  domestic_pass: { label: "국내 반품 검수 통과", from: "domestic_check", to: "domestic", kind: "inspect_pass" },
  growth_pass: { label: "그로스 반품 검수 통과", from: "growth_check", to: "growth", kind: "inspect_pass" },
  domestic_fail: { label: "국내 반품 불량 처리", from: "domestic_check", to: "domestic_bad", kind: "inspect_fail" },
  growth_fail: { label: "그로스 반품 불량 처리", from: "growth_check", to: "growth_bad", kind: "inspect_fail" },
  china_damage: { label: "중국 창고 불량 처리", from: "china", to: "china_bad", kind: "inspect_fail" },
  domestic_damage: { label: "국내 창고 불량 처리", from: "domestic", to: "domestic_bad", kind: "inspect_fail" },
  growth_damage: { label: "그로스 불량 처리", from: "growth", to: "growth_bad", kind: "inspect_fail" },
};

export const MOVEMENT_NAMES: Record<string, string> = {
  purchase: "매입 등록", opening: "시작 재고", count_in: "실사 증가", transfer: "재고 이동",
  sale: "판매 출고", return: "반품 접수", inspect_pass: "검수 통과", inspect_fail: "불량 분류", count_out: "실사 감소",
};

export type StockProduct = { sku: string; name: string; safety_stock: number };
export type StockOption = {
  vendor_item_id: string; sku: string; channel: Channel;
  sale_price_won: number | null; platform_fee_pct: number; selling_cost_won: number;
};
export type WeekRate = { valid_from: string; valid_to: string; krw_per_cny: number; source: string };
export type Purchase = {
  id: string; supplier: string; purchased_on: string; namhae_order_no: string | null; deposit_on: string | null; paid_on: string;
  actual_rate: number; goods_won: number; purchase_fee_won: number; second_paid_on: string | null;
  freight_won: number | null; other_won: number | null; freight_basis: "quantity" | "value" | null;
  finalized_at: string | null;
};
export type Lot = {
  id: string; purchase_id: string | null; line_no: number | null; sku: string; quantity: number;
  unit_cny: number | null; goods_won: number | null; purchase_fee_won: number | null;
  freight_won: number | null; other_won: number | null; landed_won: number | null; created_at: string;
};
export type Balance = { lot_id: string; location: Location; quantity: number };
export type StockMovement = {
  id: number; lot_id: string; kind: string; from_location: Location | null; to_location: Location | null;
  quantity: number; sale_key: string | null; memo: string | null; created_at: string;
};
export type PendingSale = {
  sale_key: string; order_id: string; vendor_item_id: string; recognition_date: string; quantity: number; sku: string; channel: Channel;
};
export type ReturnableSale = {
  id: number; lot_id: string; order_id: string; sku: string; from_location: Channel; quantity: number;
};

export function stockSummary(balances: Balance[], lots: ReadonlyMap<string, Lot>) {
  let onHand = 0, incoming = 0, available = 0, awaitingCost = 0;
  const positions = new Map<Location, number>();
  for (const b of balances) {
    const qty = Number(b.quantity);
    positions.set(b.location, (positions.get(b.location) ?? 0) + qty);
    if (b.location === "ordered" || b.location === "china" || b.location === "transit" || b.location === "china_bad") {
      if (b.location !== "china_bad") incoming += qty;
      continue;
    }
    onHand += qty;
    if (b.location === "domestic" || b.location === "growth") {
      const lot = lots.get(b.lot_id);
      if (lot && lot.landed_won !== null) available += qty;
      else awaitingCost += qty;
    }
  }
  return { onHand, incoming, available, awaitingCost, positions };
}

export function currentStockCost(balances: Balance[], lots: ReadonlyMap<string, Lot>, location: Channel) {
  let known = 0, total = 0, missing = 0;
  for (const b of balances) {
    if (b.location !== location) continue;
    const qty = Number(b.quantity);
    const lot = lots.get(b.lot_id);
    if (!lot || lot.landed_won === null) missing += qty;
    else {
      known += qty;
      total += qty * Number(lot.landed_won) / Number(lot.quantity);
    }
  }
  return { unit: known ? total / known : null, known, missing };
}

export function marginAtCost(price: number, platformFeePct: number, sellingCost: number, unitCost: number | null) {
  if (price <= 0 || unitCost === null) return null;
  const profit = price - price * platformFeePct / 100 - sellingCost - unitCost;
  return { profit, margin: profit / price * 100 };
}

export function daysAfter(date: string, days: number) {
  const value = new Date(date + "T00:00:00Z");
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}
