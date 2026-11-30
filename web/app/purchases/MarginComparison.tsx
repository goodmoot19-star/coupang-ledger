"use client";

import { useState } from "react";
import { StockField } from "@/components/StockForm";
import { LOCATION_NAMES, marginAtCost, type Channel, type StockOption, type WeekRate } from "@/lib/stock";
import { unitWon } from "@/lib/format";

type Props = {
  rate?: WeekRate;
  options: StockOption[];
  actual: Record<Channel, { unit: number | null; known: number; missing: number }>;
  recent?: { id: string; cny: number; fee: number; shipping: number };
};

const money = (value: number | null) => value === null ? "자료 없음" : unitWon(value);

export default function MarginComparison({ rate, options, actual, recent }: Props) {
  const [optionId, setOptionId] = useState(options[0]?.vendor_item_id ?? "domestic");
  const option = options.find((o) => o.vendor_item_id === optionId);
  const location = option?.channel ?? (optionId === "growth" ? "growth" : "domestic");
  const key = `${option?.vendor_item_id ?? location}:${recent?.id ?? ""}`;
  return <>
    <StockField label="비교할 판매방식·옵션">
      <select value={optionId} onChange={(event) => setOptionId(event.target.value)}>
        {options.length ? options.map((o) => (
          <option value={o.vendor_item_id} key={o.vendor_item_id}>{LOCATION_NAMES[o.channel]} · {o.vendor_item_id}</option>
        )) : <><option value="domestic">{LOCATION_NAMES.domestic}</option><option value="growth">{LOCATION_NAMES.growth}</option></>}
      </select>
    </StockField>
    <PriceScenario key={key} rate={rate} option={option} existing={actual[location]} recent={recent} />
  </>;
}

function PriceScenario({ rate, option, existing, recent }: {
  rate?: WeekRate; option?: StockOption; existing: Props["actual"][Channel]; recent: Props["recent"];
}) {
  const [price, setPrice] = useState(option?.sale_price_won?.toString() ?? "");
  const [fee, setFee] = useState(option?.platform_fee_pct.toString() ?? "0");
  const [selling, setSelling] = useState(option?.selling_cost_won.toString() ?? "0");
  const [cny, setCny] = useState(recent?.cny.toString() ?? "");
  const [fxOverride, setFx] = useState<string | null>(null);
  const fx = fxOverride ?? rate?.krw_per_cny.toString() ?? "";
  const [purchaseFee, setPurchaseFee] = useState(recent?.fee.toFixed(2) ?? "0");
  const [shipping, setShipping] = useState(recent?.shipping.toFixed(2) ?? "0");
  const priceValid = +price > 0 && fee !== "" && +fee >= 0 && +fee <= 100 && selling !== "" && +selling >= 0;
  const costValid = cny !== "" && +cny >= 0 && +fx > 0 && purchaseFee !== "" && +purchaseFee >= 0 && shipping !== "" && +shipping >= 0;
  const projected = costValid ? +cny * +fx + +purchaseFee + +shipping : null;
  const oldResult = priceValid ? marginAtCost(+price, +fee, +selling, existing.unit) : null;
  const newResult = priceValid ? marginAtCost(+price, +fee, +selling, projected) : null;
  return <>
    <p className="panel-note">{rate ? `주간 적용환율 ${Number(rate.krw_per_cny)}원 · ${rate.valid_from}~${rate.valid_to} · ${rate.source}`
      : "이번 주 적용환율이 없어요. 환율을 입력하면 예상 마진을 볼 수 있어요."}</p>
    <div className="stock-grid">
      {([
        ["판매가 (원)", price, setPrice, "1", "1", undefined],
        ["플랫폼 비용률 (%)", fee, setFee, "0", "0.01", "100"],
        ["판매 배송비 (원)", selling, setSelling, "0", "1", undefined],
        ["재매입 위안 단가", cny, setCny, "0", "0.0001", undefined],
        ["가정 환율 (원/위안)", fx, setFx, "0.0001", "0.0001", undefined],
        ["개당 구매수수료 (원)", purchaseFee, setPurchaseFee, "0", "0.01", undefined],
        ["개당 운임·기타 입고비 (원)", shipping, setShipping, "0", "0.01", undefined],
      ] as const).map(([label, value, setter, min, step, max]) => (
        <StockField key={label} label={label}>
          <input type="number" min={min} max={max} step={step} value={value}
            onChange={(event) => setter(event.target.value)} />
        </StockField>
      ))}
    </div>
    <div className="stock-table-wrap" aria-live="polite">
      <table className="stock-table">
        <thead><tr><th>기준</th><th>개당 입고원가</th><th>개당 마진</th><th>마진율</th></tr></thead>
        <tbody>
          <tr><th scope="row">기존 재고 ({existing.known}개)</th><td>{money(existing.unit)}</td>
            <td>{money(oldResult?.profit ?? null)}</td><td>{oldResult ? `${oldResult.margin.toFixed(1)}%` : "—"}</td></tr>
          <tr><th scope="row">다음 매입 가정</th><td>{money(projected)}</td>
            <td>{money(newResult?.profit ?? null)}</td><td>{newResult ? `${newResult.margin.toFixed(1)}%` : "—"}</td></tr>
        </tbody>
      </table>
    </div>
    {oldResult && newResult && <p className="panel-note">마진율 차이 {(newResult.margin - oldResult.margin).toFixed(1)}%p</p>}
    {existing.missing > 0 && <p className="panel-note">이 위치에서 원가 확정 대기 중인 {existing.missing}개가 있어요.</p>}
  </>;
}
