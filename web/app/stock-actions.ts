"use server";

import { revalidatePath } from "next/cache";
import type { FormState } from "@/app/actions";
import { LOCATION_NAMES, STOCK_ROUTES } from "@/lib/stock";
import { signedInClient } from "@/lib/supabase/server";

function checked(value: string, valid: boolean, label: string) {
  if (!valid) throw new Error(label + " 값을 확인해 주세요.");
  return value;
}

function input(form: FormData, name: string, label: string, max = 150, optional = false) {
  const value = String(form.get(name) ?? "").trim();
  return checked(value, (optional || Boolean(value)) && value.length <= max, label);
}

function integer(value: string, label: string, min = 0, max = 1_000_000_000_000) {
  const n = Number(value);
  checked(value, /^\d+$/.test(value) && Number.isSafeInteger(n) && n >= min && n <= max, label);
  return n;
}

function decimal(value: string, label: string, min = 0, max = 100_000_000) {
  const n = Number(value);
  checked(value, /^\d+(?:\.\d{1,4})?$/.test(value) && n >= min && n <= max, label);
  return value;
}

function date(value: string, label: string, optional = false) {
  if (optional && !value) return null;
  const parsed = new Date(value + "T00:00:00Z");
  return checked(value, /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(+parsed)
    && parsed.toISOString().slice(0, 10) === value, label);
}

function uuid(value: string, label: string) {
  return checked(value, /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value), label);
}

function stockRequest(form: FormData) {
  const text = (name: string, label: string, max?: number, optional?: boolean) => input(form, name, label, max, optional);
  const number = (name: string, label: string, min?: number, max?: number) => integer(text(name, label), label, min, max);
  const request = () => uuid(text("request_id", "저장 요청"), "저장 요청");
  const sku = () => text("sku", "내부 상품코드", 60);
  const memo = () => text("memo", "사유", 200, true) || null;
  const quantity = () => number("quantity", "수량", 1, 1_000_000);
  switch (form.get("operation")) {
    case "product":
      return ["stock_save_product", { p_sku: sku(), p_name: text("name", "상품명"), p_safety: number("safety", "안전재고", 0, 1_000_000) }] as const;
    case "option": {
      const price = text("price", "판매가", 20, true);
      return ["stock_save_option", {
        p_id: checked(text("vendor_item_id", "쿠팡 옵션 ID"), /^\d{1,30}$/.test(String(form.get("vendor_item_id")).trim()), "쿠팡 옵션 ID"),
        p_sku: sku(), p_channel: text("channel", "판매방식"),
        p_price: price ? integer(price, "판매가", 1) : null,
        p_fee: decimal(text("fee", "플랫폼 비용률"), "플랫폼 비용률", 0, 100),
        p_selling_cost: number("selling_cost", "판매 배송비"),
      }] as const;
    }
    case "rate":
      return ["stock_save_rate", {
        p_from: date(text("valid_from", "적용 시작일"), "적용 시작일"),
        p_rate: decimal(text("rate", "적용환율"), "적용환율", 0.0001),
        p_source: text("source", "환율 출처", 250),
      }] as const;
    case "purchase": {
      const skus = form.getAll("line_sku");
      const quantities = form.getAll("line_qty");
      const prices = form.getAll("line_cny");
      if (!skus.length || skus.length > 60 || quantities.length !== skus.length || prices.length !== skus.length) {
        throw new Error("매입 상품과 수량, 위안 단가를 입력해 주세요.");
      }
      return ["stock_create_purchase", {
        p_id: request(), p_supplier: text("supplier", "공급처"),
        p_purchase_on: date(text("purchase_on", "매입일"), "매입일"),
        p_paid_on: date(text("paid_on", "1차 결제일"), "1차 결제일"),
        p_deposit_on: date(text("deposit_on", "예치금 충전일", 10, true), "예치금 충전일", true),
        p_namhae: text("namhae", "남해운송 주문번호", 15, true) || null,
        p_rate: decimal(text("rate", "실제 적용환율"), "실제 적용환율", 0.0001),
        p_goods: number("goods", "상품대금"), p_fee: number("fee", "구매수수료"),
        p_lines: skus.map((item, index) => ({
          sku: checked(String(item), String(item).length > 0 && String(item).length <= 60, "상품코드"),
          quantity: integer(String(quantities[index]), "수량", 1, 1_000_000),
          unit_cny: decimal(String(prices[index]), "위안 단가"),
        })),
      }] as const;
    }
    case "finalize":
      return ["stock_finalize_purchase", {
        p_id: uuid(text("purchase_id", "매입 번호"), "매입 번호"),
        p_paid_on: date(text("second_on", "2차 결제일"), "2차 결제일"),
        p_freight: number("freight", "운임"), p_other: number("other", "기타 입고비"),
        p_basis: text("basis", "배분 기준"),
      }] as const;
    case "opening":
      return ["stock_opening", {
        p_id: request(), p_sku: sku(), p_location: text("location", "재고 위치"), p_qty: quantity(),
        p_unit: number("unit", "개당 원가"), p_kind: text("kind", "입력 유형"), p_memo: memo(),
      }] as const;
    case "move": {
      const route = text("route", "이동 유형");
      const movement = Object.hasOwn(STOCK_ROUTES, route) ? STOCK_ROUTES[route] : null;
      const from = movement?.from ?? text("location", "재고 위치", 30, true);
      if (!movement && (route !== "count_out" || !Object.hasOwn(LOCATION_NAMES, from))) {
        throw new Error("이동 유형을 선택해 주세요.");
      }
      return ["stock_move", {
        p_id: request(), p_lot: uuid(text("lot", "매입 건"), "매입 건"),
        p_kind: movement?.kind ?? "count_out", p_from: from, p_to: movement?.to ?? null,
        p_qty: quantity(), p_memo: memo(),
      }] as const;
    }
    case "sale": {
      const lot = text("lot", "매입 건", 36, true);
      return ["stock_record_sale", {
        p_id: request(), p_sale_key: text("sale", "판매 건", 220), p_lot: lot ? uuid(lot, "매입 건") : null,
      }] as const;
    }
    case "return":
      return ["stock_receive_return", {
        p_id: request(), p_movement: number("sale_movement", "원래 출고 건", 1, Number.MAX_SAFE_INTEGER),
        p_qty: quantity(), p_memo: memo(),
      }] as const;
    default:
      throw new Error("저장할 작업을 선택해 주세요.");
  }
}

export async function applyStock(form: FormData): Promise<FormState> {
  let request: ReturnType<typeof stockRequest>;
  try {
    request = stockRequest(form);
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : "입력값을 확인해 주세요." };
  }
  const db = await signedInClient();
  const { error } = await db.rpc(request[0], request[1]);
  if (error) {
    const message = error.code === "P0001" ? error.message
      : error.code === "PGRST202" ? "Supabase에서 매입·재고 SQL을 먼저 실행해 주세요."
      : error.code === "23503" ? "등록한 상품이나 남해운송 주문이 있는지 확인해 주세요."
      : error.code === "23514" ? "입력값과 날짜의 범위를 확인해 주세요."
      : "저장하지 못했어요. 입력 내용과 장부 서버 연결을 확인해 주세요.";
    return { ok: false, message };
  }
  revalidatePath("/", "layout");
  return { ok: true, message: form.get("operation") === "finalize" ? "입고원가를 확정했어요." : "저장했어요." };
}
