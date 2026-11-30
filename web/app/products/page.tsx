import Link from "next/link";
import NoData from "@/components/NoData";
import PageHeader from "@/components/PageHeader";
import CostForm from "@/components/CostForm";
import { getSnapshot, pickMonth, supabaseEnabled } from "@/lib/data";
import { monthLabel, won } from "@/lib/format";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function ProductsPage({ searchParams }: Props) {
  const snapshot = await getSnapshot();
  if (!snapshot) return <NoData />;

  const month = pickMonth(snapshot, (await searchParams).month);
  const products = snapshot.products[month] ?? [];
  const missing = products.filter((p) => p.missingCost);

  return (
    <main>
      <PageHeader snapshot={snapshot} title="상품별 이익" month={month} basePath="/products" />
      {supabaseEnabled() && <p className="lead"><Link className="inline-link" href="/purchases">매입 차수별 원가와 환율별 마진 비교</Link></p>}
      <p className="lead">
        {monthLabel(month)}에 매출이 확정된 상품 {products.length}개
        {missing.length > 0 && `, 그중 ${missing.length}개는 원가가 없어 이익을 계산하지 못했어요`}.
      </p>

      {products.length === 0 ? (
        <p className="empty">이 달에 확정된 매출이 없어요.</p>
      ) : (
        <ul className="products">
          {products.map((p) => (
            <li key={p.vendorItemId} className={p.missingCost ? "product needs-cost" : "product"}>
              <div className="product-head">
                <h2>{p.name}</h2>
                <span className="product-id">옵션 {p.vendorItemId}</span>
              </div>
              <dl className="product-figures">
                <div>
                  <dt>판매</dt>
                  <dd>{p.quantity.toLocaleString("ko-KR")}개</dd>
                </div>
                <div>
                  <dt>정산액</dt>
                  <dd>{won(p.settlement)}</dd>
                </div>
                <div>
                  <dt>개당 원가</dt>
                  <dd>{p.unitCost === null ? "미입력" : won(p.unitCost)}</dd>
                </div>
                <div className="profit">
                  <dt>예상이익</dt>
                  <dd>
                    {p.profit === null ? (
                      "원가 입력 필요"
                    ) : (
                      <>
                        {won(p.profit)}
                        {p.margin !== null && <small> {p.margin}%</small>}
                      </>
                    )}
                  </dd>
                </div>
              </dl>
              {supabaseEnabled() ? (
                <CostForm
                  vendorItemId={p.vendorItemId}
                  unitCost={p.unitCost}
                  today={snapshot.today}
                  monthStart={`${month}-01`}
                />
              ) : (
                p.missingCost && (
                  <p className="product-fix">
                    원가는 지금은 수집기 폴더에서 입력해요.
                    <code>python -m ledger set-cost {p.vendorItemId} 금액</code>
                  </p>
                )
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="footnote">
        재고에서 출고를 기록한 판매는 실제 출고한 매입 원가를 써요. 그 외에는 매출 확정일의 입력 원가를 써요.
        배송비 정산액은 이번 달 합계에 포함돼요.
      </p>
    </main>
  );
}
