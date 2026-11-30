import Link from "next/link";
import StockForm, { StockField } from "@/components/StockForm";
import { StockHeader, StockSetup } from "@/components/StockHeader";
import { LOCATION_NAMES, MOVEMENT_NAMES, stockSummary, type Location } from "@/lib/stock";
import { supabaseEnabled } from "@/lib/supabase/server";
import { loadStock, loadStockActivity } from "@/lib/supabase/stock";
import { LocationMove, ReceiveReturn, SaleIssue } from "./InventoryForms";

export const dynamic = "force-dynamic";
const num = (value: number) => Number(value).toLocaleString("ko-KR");
const shownLocations: Location[] = ["ordered", "china", "transit", "domestic", "growth", "domestic_check",
  "growth_check", "china_bad", "domestic_bad", "growth_bad"];

export default async function InventoryPage({ searchParams }: { searchParams: Promise<{ sku?: string }> }) {
  if (!supabaseEnabled()) return <StockSetup title="재고" enabled={false} />;
  const stock = await loadStock();
  if (!stock) return <StockSetup title="재고" enabled />;
  const { sku } = await searchParams;
  const { db, products, options, lots, balances } = stock;
  const product = products.find((p) => p.sku === sku) ?? products[0];
  const productLots = lots.filter((l) => l.sku === product?.sku);
  const lotMap = new Map(productLots.map((l) => [l.id, l]));
  const productBalances = balances.filter((b) => lotMap.has(b.lot_id));
  const totals = stockSummary(productBalances, lotMap);
  const linked = options.filter((o) => o.sku === product?.sku);
  const activity = product ? await loadStockActivity(db, product.sku, productLots) : null;

  return <main>
    <StockHeader title="재고" href="/inventory" products={products} selected={product?.sku} />
    {product && <section className="panel" aria-labelledby="balance-title">
      <div className="panel-head">
        <h2 id="balance-title">{product.name}</h2>
        <Link href={`/purchases?sku=${encodeURIComponent(product.sku)}`} className="more">원가·마진 보기</Link>
      </div>
      <dl className="product-figures stock-metrics">
        <div><dt>판매지 현재고</dt><dd>{num(totals.onHand)}개</dd></div>
        <div><dt>판매지 입고 예정</dt><dd>{num(totals.incoming)}개</dd></div>
        <div><dt>판매 가능</dt><dd>{num(totals.available)}개</dd></div>
        <div><dt>안전재고</dt><dd>{num(product.safety_stock)}개</dd></div>
      </dl>
      {totals.available < product.safety_stock && <p className="form-error" role="status">
        안전재고보다 {num(product.safety_stock - totals.available)}개 부족해요.
      </p>}
      {totals.awaitingCost > 0 && <p className="panel-note">입고 수량 중 {num(totals.awaitingCost)}개가 원가 확정 대기 중이에요.</p>}
      <div className="stock-table-wrap">
        <table className="stock-table">
          <thead><tr><th>위치·상태</th><th>수량</th></tr></thead>
          <tbody>{shownLocations.map((location) => <tr key={location}>
            <th scope="row">{LOCATION_NAMES[location]}</th><td>{num(totals.positions.get(location) ?? 0)}개</td>
          </tr>)}</tbody>
        </table>
      </div>
      {linked.length > 0 && <p className="panel-note">연결한 옵션 {linked.map((o) => `${o.vendor_item_id} (${o.channel === "growth" ? "로켓그로스" : "판매자 배송"})`).join(", ")}</p>}
    </section>}

    <details className="panel stock-details" open={!product}>
      <summary>상품 등록·안전재고 변경</summary>
      <StockForm operation="product" submit="상품 저장">
        <div className="stock-grid">
          <StockField label="내부 상품코드"><input name="sku" maxLength={60} required /></StockField>
          <StockField label="상품명"><input name="name" maxLength={150} required /></StockField>
          <StockField label="안전재고"><input name="safety" type="number" min={0} defaultValue={0} required /></StockField>
        </div>
        <p className="panel-note">기존 상품코드를 입력하면 상품명과 안전재고를 갱신해요.</p>
      </StockForm>
    </details>

    {product && activity && <div key={product.sku}>
      <details className="panel stock-details">
        <summary>쿠팡 옵션·판매방식 연결</summary>
        <StockForm operation="option" submit="옵션 연결 저장">
          <input type="hidden" name="sku" value={product.sku} />
          <div className="stock-grid">
            <StockField label="쿠팡 옵션 ID"><input name="vendor_item_id" pattern="[0-9]{1,30}" inputMode="numeric" required /></StockField>
            <StockField label="판매방식"><select name="channel"><option value="domestic">판매자 배송</option><option value="growth">로켓그로스</option></select></StockField>
            <StockField label="비교용 판매가 (원, 선택)"><input name="price" type="number" min={1} /></StockField>
            <StockField label="플랫폼 비용률 (%)"><input name="fee" type="number" min={0} max={100} step="0.0001" defaultValue={0} required /></StockField>
            <StockField label="판매 배송비 (원)"><input name="selling_cost" type="number" min={0} defaultValue={0} required /></StockField>
          </div>
        </StockForm>
      </details>
      <details className="panel stock-details">
        <summary>시작 재고·실사 증가 입력</summary>
        <StockForm operation="opening" submit="재고 추가">
          <input type="hidden" name="sku" value={product.sku} />
          <div className="stock-grid">
            <StockField label="기록 유형"><select name="kind"><option value="opening">시작 재고</option><option value="count_in">실사 증가</option></select></StockField>
            <StockField label="위치"><select name="location" defaultValue="domestic">
              {(["china", "transit", "domestic", "growth"] as const).map((loc) => <option key={loc} value={loc}>{LOCATION_NAMES[loc]}</option>)}
            </select></StockField>
            <StockField label="수량"><input name="quantity" type="number" min={1} required /></StockField>
            <StockField label="확인한 개당 원가 (원)"><input name="unit" type="number" min={0} required /></StockField>
            <StockField label="실사 사유 또는 시작 재고 메모"><input name="memo" maxLength={200} /></StockField>
          </div>
        </StockForm>
      </details>
      <details className="panel stock-details"><summary>재고 이동·검수·불량·실사 감소</summary>
        <LocationMove lots={productLots} balances={productBalances} />
      </details>
      <details className="panel stock-details">
        <summary>판매 출고와 원가 연결 ({activity.sales.length}건 대기)</summary>
        <SaleIssue lots={productLots} balances={productBalances} sales={activity.sales} />
      </details>
      <details className="panel stock-details"><summary>판매 반품 접수</summary>
        <ReceiveReturn lots={productLots} returns={activity.returns} />
      </details>
      <section className="panel" aria-labelledby="history-title">
        <h2 id="history-title">최근 재고 이력</h2>
        {activity.movements.length === 0 && <p className="panel-note">아직 재고 이력이 없어요.</p>}
        <ul className="ledger-list">{activity.movements.map((movement) => <li key={movement.id}>
          <div>
            <strong>{MOVEMENT_NAMES[movement.kind]} · {num(movement.quantity)}개</strong>
            <p className="ledger-sub">{[movement.from_location, movement.to_location].filter((loc) => loc !== null)
              .map((loc) => LOCATION_NAMES[loc]).join(" → ") || "판매 출고"}{movement.memo && ` · ${movement.memo}`}</p>
          </div>
          <span className="ledger-sub">{new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "short" })
            .format(new Date(movement.created_at))}</span>
        </li>)}</ul>
      </section>
    </div>}
  </main>;
}
