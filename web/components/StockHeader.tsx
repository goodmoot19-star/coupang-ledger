import Link from "next/link";
import type { StockProduct } from "@/lib/stock";

export function StockHeader({ title, href, products, selected }: {
  title: string; href?: string; products?: StockProduct[]; selected?: string;
}) {
  return (
    <header className="page-header stock-header">
      <h1>{title}</h1>
      {href && products && products.length > 0 && (
        <form action={href} className="stock-picker">
          <label><span className="sr-only">상품 선택</span>
            <select name="sku" defaultValue={selected}>
              {products.map((p) => <option key={p.sku} value={p.sku}>{p.name} · {p.sku}</option>)}
            </select>
          </label>
          <button type="submit">보기</button>
        </form>
      )}
    </header>
  );
}

export function StockSetup({ title, enabled }: { title: string; enabled: boolean }) {
  return <main>
    <StockHeader title={title} />
    <section className="panel">
      <p>{enabled ? "Supabase SQL Editor에서 매입·재고 SQL을 먼저 실행해 주세요." : "장부 서버(Supabase)를 연결하면 이 화면에서 입력하고 저장할 수 있어요."}</p>
      <Link href="/" className="more">장부로 돌아가기</Link>
    </section>
  </main>;
}
