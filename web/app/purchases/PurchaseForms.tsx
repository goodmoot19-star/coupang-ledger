"use client";

import { useRef, useState } from "react";
import StockForm, { StockField } from "@/components/StockForm";
import type { StockProduct } from "@/lib/stock";
import { won } from "@/lib/format";

type LinkedOrder = { order_no: string; shipping_amount: number | null; shipping_payment_status: string | null };

export function PurchaseForm({ products, selected, orders, today }: {
  products: StockProduct[]; selected: string; orders: LinkedOrder[]; today: string;
}) {
  const next = useRef(2);
  const [lines, setLines] = useState([1]);
  return (
    <StockForm operation="purchase" submit="매입 등록">
      <div className="stock-grid">
        <StockField label="공급처"><input name="supplier" required maxLength={150} /></StockField>
        <StockField label="매입일"><input name="purchase_on" type="date" max={today} defaultValue={today} required /></StockField>
        <StockField label="예치금 충전일 (선택)"><input name="deposit_on" type="date" max={today} /></StockField>
        <StockField label="1차 결제일"><input name="paid_on" type="date" max={today} defaultValue={today} required /></StockField>
        <StockField label="실제 적용환율 (원/위안)"><input name="rate" type="number" min="0.0001" step="0.0001" required /></StockField>
        <StockField label="실제 상품대금 (원)"><input name="goods" type="number" min="0" step="1" required /></StockField>
        <StockField label="구매수수료 (원)"><input name="fee" type="number" min="0" step="1" defaultValue={0} required /></StockField>
        <StockField label="남해운송 주문 연결 (선택)">
          <select name="namhae" defaultValue="">
            <option value="">선택 안 함</option>
            {orders.map((order) => <option key={order.order_no} value={order.order_no}>
              {order.order_no} · {order.shipping_amount === null ? "운임 미확정" : won(Number(order.shipping_amount))}
            </option>)}
          </select>
        </StockField>
      </div>
      <fieldset className="stock-lines">
        <legend>매입 상품</legend>
        {lines.map((id, index) => (
          <div key={id} className="stock-grid stock-line">
            <StockField label={`상품 ${index + 1}`}>
              <select name="line_sku" defaultValue={selected} required>
                {products.map((p) => <option value={p.sku} key={p.sku}>{p.name} · {p.sku}</option>)}
              </select>
            </StockField>
            <StockField label="수량"><input name="line_qty" type="number" min="1" step="1" required /></StockField>
            <StockField label="위안 단가"><input name="line_cny" type="number" min="0" step="0.0001" required /></StockField>
            {lines.length > 1 && <button type="button" className="link-button" onClick={() => setLines(lines.filter((line) => line !== id))}>이 행 빼기</button>}
          </div>
        ))}
        <button type="button" className="link-button" disabled={lines.length >= 60}
          onClick={() => { const id = next.current++; setLines([...lines, id]); }}>상품 행 추가</button>
      </fieldset>
    </StockForm>
  );
}

export function FinalizePurchase({ id, today, paidOn, suggestedFreight }: {
  id: string; today: string; paidOn: string; suggestedFreight: number | null;
}) {
  return <StockForm operation="finalize" submit="입고원가 확정">
    <input type="hidden" name="purchase_id" value={id} />
    <div className="stock-grid">
      <StockField label="2차 결제 또는 비용 확인일">
        <input name="second_on" type="date" min={paidOn} max={today} defaultValue={today} required />
      </StockField>
      <StockField label="확인한 공동 운임 (원)">
        <input name="freight" type="number" min={0} defaultValue={suggestedFreight ?? ""} required />
      </StockField>
      <StockField label="기타 입고비 (원)"><input name="other" type="number" min={0} defaultValue={0} required /></StockField>
      <StockField label="운임·기타 입고비 배분">
        <select name="basis"><option value="quantity">수량 비례</option><option value="value">상품가 비례</option></select>
      </StockField>
    </div>
    <p className="panel-note">운임이 없는 경우 0원을 입력하세요. 원가를 확정하면 해당 매입 건의 환율과 원가가 고정돼요.</p>
  </StockForm>;
}
