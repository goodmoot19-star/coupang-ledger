import Link from "next/link";
import StockForm, { StockField } from "@/components/StockForm";
import { StockHeader, StockSetup } from "@/components/StockHeader";
import { unitWon, won } from "@/lib/format";
import { currentStockCost, daysAfter, type Lot } from "@/lib/stock";
import { todayKst } from "@/lib/supabase/read";
import { supabaseEnabled } from "@/lib/supabase/server";
import { loadPurchases, loadStock } from "@/lib/supabase/stock";
import MarginComparison from "./MarginComparison";
import { FinalizePurchase, PurchaseForm } from "./PurchaseForms";

export const dynamic = "force-dynamic";

export default async function PurchasesPage({ searchParams }: {
  searchParams: Promise<{ sku?: string }>;
}) {
  if (!supabaseEnabled()) return <StockSetup title="매입·환율" enabled={false} />;
  const stock = await loadStock();
  if (!stock) return <StockSetup title="매입·환율" enabled />;
  const { db, products, options, lots, balances } = stock;
  const { sku } = await searchParams;
  const product = products.find((p) => p.sku === sku) ?? products[0];
  const today = todayKst();
  const weekStart = daysAfter(today, -new Date(today + "T00:00:00Z").getUTCDay());
  const { purchases, rates, namhae } = await loadPurchases(db);
  const rate = rates.find((r) => r.valid_from <= today && r.valid_to >= today);
  const purchasesById = new Map(purchases.map((p) => [p.id, p]));
  const namhaeFreight = new Map<string, { paid: number; drafts: number }>();
  for (const purchase of purchases) {
    if (!purchase.namhae_order_no) continue;
    const info = namhaeFreight.get(purchase.namhae_order_no) ?? { paid: 0, drafts: 0 };
    if (purchase.finalized_at) info.paid += Number(purchase.freight_won);
    else info.drafts += 1;
    namhaeFreight.set(purchase.namhae_order_no, info);
  }
  const ordersByNo = new Map(namhae.map((n) => [n.order_no, n]));
  const allLots = new Map(lots.map((lot) => [lot.id, lot]));
  const productLots = lots.filter((lot) => product && lot.sku === product.sku);
  const productBalances = balances.filter((balance) => allLots.get(balance.lot_id)?.sku === product?.sku);
  const recent = productLots.filter((l) => l.unit_cny !== null && l.landed_won !== null)
    .sort((a, b) => (purchasesById.get(b.purchase_id!)?.purchased_on ?? "").localeCompare(purchasesById.get(a.purchase_id!)?.purchased_on ?? "")
      || b.created_at.localeCompare(a.created_at) || Number(b.line_no) - Number(a.line_no))[0];
  const lotsByPurchase = new Map<string, Lot[]>();
  for (const lot of lots) {
    if (!lot.purchase_id) continue;
    const group = lotsByPurchase.get(lot.purchase_id) ?? [];
    group.push(lot);
    lotsByPurchase.set(lot.purchase_id, group);
  }

  return <main>
    <StockHeader title="매입·환율" href="/purchases" products={products} selected={product?.sku} />
    <section className="panel" aria-labelledby="comparison-title">
      <h2 id="comparison-title">상품별 원가와 마진</h2>
      {product ? <MarginComparison key={product.sku} options={options.filter((o) => o.sku === product.sku)} rate={rate}
        actual={{ domestic: currentStockCost(productBalances, allLots, "domestic"), growth: currentStockCost(productBalances, allLots, "growth") }}
        recent={recent ? { id: recent.id, cny: Number(recent.unit_cny), fee: Number(recent.purchase_fee_won) / recent.quantity,
          shipping: (Number(recent.freight_won) + Number(recent.other_won)) / recent.quantity } : undefined} />
        : <p>먼저 <Link href="/inventory">재고의 상품 등록</Link>에서 내부 상품코드를 저장해 주세요.</p>}
    </section>

    <details className="panel stock-details">
      <summary>주간 적용환율 등록과 이력</summary>
      <StockForm operation="rate" submit="주간 환율 저장">
        <div className="stock-grid">
          <StockField label="적용 시작일"><input type="date" name="valid_from" defaultValue={weekStart} required /></StockField>
          <StockField label="적용환율 (원/위안)"><input type="number" name="rate" min="0.0001" step="0.0001" required /></StockField>
          <StockField label="출처"><input name="source" defaultValue="남해운송 주간 적용환율" maxLength={250} required /></StockField>
        </div>
        <p className="panel-note">시작일부터 7일간 적용합니다. 남해운송의 공시 적용환율을 확인해 입력하세요.</p>
      </StockForm>
      {rates.length > 0 && <ul className="ledger-list">{rates.map((r) => <li key={r.valid_from}>
        <div><strong>{r.valid_from}~{r.valid_to}</strong><p className="ledger-sub">{r.source}</p></div>
        <span>{Number(r.krw_per_cny).toLocaleString("ko-KR")}원</span>
      </li>)}</ul>}
    </details>

    {product && <section className="panel" aria-labelledby="purchase-new">
      <h2 id="purchase-new">새 매입</h2>
      <PurchaseForm key={product.sku} products={products} selected={product.sku} orders={namhae} today={today} />
    </section>}

    {product && <section aria-labelledby="purchase-list">
      <h2 id="purchase-list">매입 내역 · {product.name}</h2>
      {!productLots.some((l) => l.purchase_id) && <p className="panel-note">이 상품의 매입 기록이 없어요.</p>}
      {purchases.filter((p) => (lotsByPurchase.get(p.id) ?? []).some((l) => l.sku === product.sku)).map((p) => {
        const order = p.namhae_order_no ? ordersByNo.get(p.namhae_order_no) : undefined;
        const allocation = order ? namhaeFreight.get(order.order_no) : undefined;
        const freightBalance = order?.shipping_payment_status === "Y" && order.shipping_amount !== null
          ? Math.max(0, Number(order.shipping_amount) - (allocation?.paid ?? 0)) : null;
        const freight = allocation?.drafts === 1 ? freightBalance : null;
        const lines = (lotsByPurchase.get(p.id) ?? []).slice().sort((a, b) => Number(a.line_no) - Number(b.line_no));
        return <article key={p.id} className="panel stock-purchase">
          <div className="product-head">
            <h3>{p.purchased_on} · {p.supplier}</h3>
            <span className="product-id">{p.finalized_at ? "원가 확정" : "2차 비용 확인 필요"}</span>
          </div>
          <p className="panel-note">1차 결제 {p.paid_on} · 실제 환율 {Number(p.actual_rate)}원/위안 · 상품대금 {won(Number(p.goods_won))} · 구매수수료 {won(Number(p.purchase_fee_won))}</p>
          {p.deposit_on && <p className="panel-note">예치금 충전 {p.deposit_on}</p>}
          {order && <p className="panel-note">남해운송 {order.order_no} · {order.shipping_amount === null ? "운임 미확정" : won(Number(order.shipping_amount))}
            {order.shipping_payment_status === "Y" ? " · 결제 완료" : ""}
            {!p.finalized_at && freightBalance !== null && ` · 배분 가능액 ${won(freightBalance)}`}</p>}
          {p.finalized_at && <p className="panel-note">2차 결제 {p.second_paid_on} · 운임 {won(Number(p.freight_won))}
            {" · "}기타 입고비 {won(Number(p.other_won))} · {p.freight_basis === "value" ? "상품가 비례" : "수량 비례"}</p>}
          <div className="stock-table-wrap">
            <table className="stock-table">
              <thead><tr><th>상품코드</th><th>수량</th><th>위안 단가</th><th>운임 배분액</th><th>기타 배분액</th><th>개당 입고원가</th></tr></thead>
              <tbody>{lines.map((lot) => <tr key={lot.id}>
                <th scope="row">{lot.sku} · {p.id.slice(0, 8)}-{lot.line_no}</th><td>{lot.quantity}개</td><td>{Number(lot.unit_cny)}위안</td>
                <td>{lot.freight_won === null ? "—" : won(Number(lot.freight_won))}</td>
                <td>{lot.other_won === null ? "—" : won(Number(lot.other_won))}</td>
                <td>{lot.landed_won === null ? "미확정" : unitWon(Number(lot.landed_won) / lot.quantity)}</td>
              </tr>)}</tbody>
            </table>
          </div>
          {!p.finalized_at && <FinalizePurchase id={p.id} today={today} paidOn={p.paid_on} suggestedFreight={freight} />}
        </article>;
      })}
    </section>}
  </main>;
}
