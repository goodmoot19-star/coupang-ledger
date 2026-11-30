"use client";

import { useState } from "react";
import StockForm, { StockField } from "@/components/StockForm";
import { LOCATION_NAMES, STOCK_ROUTES, type Balance, type Lot, type PendingSale, type ReturnableSale } from "@/lib/stock";
import { unitWon } from "@/lib/format";

function lotLabel(lot: Lot | undefined) {
  if (!lot) return "매입 정보 없음";
  const name = lot.purchase_id ? `매입 ${lot.purchase_id.slice(0, 8)}-${lot.line_no}` : `시작·실사 ${lot.id.slice(0, 8)}`;
  return lot.landed_won === null ? `${name} · 원가 미확정`
    : `${name} · 개당 ${unitWon(Number(lot.landed_won) / Number(lot.quantity))}`;
}

type StockChoices = { lots: Lot[]; balances: Balance[] };

export function LocationMove({ lots, balances }: StockChoices) {
  const [route, setRoute] = useState("");
  const [selected, setSelected] = useState("");
  const lotMap = new Map(lots.map((l) => [l.id, l]));
  const availableRoutes = Object.entries(STOCK_ROUTES).filter(([, move]) => balances.some((b) => b.location === move.from));
  const choices = balances.filter((b) => route === "count_out" || b.location === STOCK_ROUTES[route]?.from);
  const balanceKey = (b: Balance) => `${b.lot_id}/${b.location}`;
  const active = choices.find((b) => balanceKey(b) === selected) ?? choices[0];
  if (!balances.length) return <p className="panel-note">이동하거나 조정할 재고가 없어요.</p>;

  return <StockForm operation="move" submit="이동 기록">
    <input type="hidden" name="lot" value={active?.lot_id ?? ""} />
    <input type="hidden" name="location" value={active?.location ?? ""} />
    <div className="stock-grid">
      <StockField label="이동 유형">
        <select name="route" value={route} required onChange={(e) => { setRoute(e.target.value); setSelected(""); }}>
          <option value="">선택해 주세요</option>
          {availableRoutes.map(([key, movement]) => <option key={key} value={key}>{movement.label}</option>)}
          <option value="count_out">실사 감소</option>
        </select>
      </StockField>
      <StockField label="출발 위치와 매입 건">
        <select value={active ? balanceKey(active) : ""} onChange={(e) => setSelected(e.target.value)} required>
          {!choices.length && <option value="">이동 유형을 먼저 선택하세요</option>}
          {choices.map((b) => <option key={balanceKey(b)} value={balanceKey(b)}>
            {LOCATION_NAMES[b.location]} · {lotLabel(lotMap.get(b.lot_id))} · {b.quantity}개
          </option>)}
        </select>
      </StockField>
      <StockField label="수량"><input name="quantity" type="number" min={1} max={active?.quantity} required /></StockField>
      <StockField label={route === "count_out" ? "실사 사유" : "메모 (선택)"}>
        <input name="memo" maxLength={200} required={route === "count_out"} />
      </StockField>
    </div>
  </StockForm>;
}

export function SaleIssue({ lots, balances, sales }: StockChoices & { sales: PendingSale[] }) {
  const [selected, setSelected] = useState("");
  const sale = sales.find((s) => s.sale_key === selected);
  const lotMap = new Map(lots.map((l) => [l.id, l]));
  const candidates = balances.filter((b) => sale && b.location === sale.channel && Number(b.quantity) >= Number(sale.quantity)
    && lotMap.get(b.lot_id)?.landed_won != null);
  if (!sales.length) return <p className="panel-note">연결한 옵션에서 출고할 쿠팡 판매가 없어요.</p>;

  return <StockForm operation="sale" submit="출고·판매원가 확정">
    <div className="stock-grid">
      <StockField label="쿠팡 정산 판매">
        <select name="sale" value={sale?.sale_key ?? ""} required onChange={(e) => setSelected(e.target.value)}>
          <option value="">선택해 주세요</option>
          {sales.map((s) => <option key={s.sale_key} value={s.sale_key}>
            {s.recognition_date} · 주문 {s.order_id} · {s.quantity}개 · {LOCATION_NAMES[s.channel]}
          </option>)}
        </select>
      </StockField>
      <StockField label="판매에 사용할 매입 건">
        <select name="lot" key={sale?.sale_key ?? "none"} defaultValue="">
          <option value="">먼저 입고된 물량부터 자동 선택</option>
          {candidates.map((b) => <option key={b.lot_id} value={b.lot_id}>{lotLabel(lotMap.get(b.lot_id))} · {b.quantity}개</option>)}
        </select>
      </StockField>
    </div>
    <p className="panel-note">출고를 기록하면 해당 판매 위치의 재고가 빠지고 매입원가가 기존 정산 장부에 반영돼요.</p>
  </StockForm>;
}

export function ReceiveReturn({ lots, returns }: { lots: Lot[]; returns: ReturnableSale[] }) {
  const [selected, setSelected] = useState("");
  const sold = returns.find((r) => r.id.toString() === selected);
  const lotMap = new Map(lots.map((l) => [l.id, l]));
  if (!returns.length) return <p className="panel-note">등록한 판매 출고가 있어야 반품을 받을 수 있어요.</p>;

  return <StockForm operation="return" submit="반품 검수 대기로 이동">
    <div className="stock-grid">
      <StockField label="원래 판매 출고">
        <select name="sale_movement" value={sold?.id ?? ""} required onChange={(e) => setSelected(e.target.value)}>
          <option value="">선택해 주세요</option>
          {returns.map((r) => <option value={r.id} key={r.id}>
            주문 {r.order_id} · {lotLabel(lotMap.get(r.lot_id))} · {r.quantity}개까지
          </option>)}
        </select>
      </StockField>
      <StockField label="실제로 받은 수량"><input name="quantity" type="number" min={1} max={sold?.quantity} required /></StockField>
      <StockField label="메모 (선택)"><input name="memo" maxLength={200} /></StockField>
    </div>
    <p className="panel-note">받은 물량은 검수 대기에 쌓여요. 재고 이동에서 통과 또는 불량을 기록하세요.</p>
  </StockForm>;
}
