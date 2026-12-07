import NoData from "@/components/NoData";
import PageHeader from "@/components/PageHeader";
import { getSnapshot, pickMonth, supabaseEnabled } from "@/lib/data";
import type { RawDailyReport } from "@/lib/daily-reports";
import { channelNames, dailySales, salesMetrics, salesMonthDays, salesPeriod } from "@/lib/daily-sales";
import { dayLabel, monthLabel, won } from "@/lib/format";
import { missingRelation } from "@/lib/supabase/read";
import { signedInClient } from "@/lib/supabase/server";
import DailyReportForm from "./DailyReportForm";
import SalesCalendar from "./SalesCalendar";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

async function loadDailyReports(month: string, through: string): Promise<RawDailyReport[] | null> {
  const db = await signedInClient();
  const [year, monthNumber] = month.split("-").map(Number);
  const nextMonth = new Date(Date.UTC(year, monthNumber, 1)).toISOString().slice(0, 10);
  const { data, error } = await db.from("daily_reports").select("report_date,source,amount,quantity,sales_items,saved_at")
    .in("source", ["wing_products", "wing_seller", "wing_growth", "wing_summary", "ads_growth", "ads_archive"])
    .gte("report_date", month + "-01").lt("report_date", nextMonth).lte("report_date", through)
    .order("report_date").order("source");
  if (missingRelation(error)) return null;
  if (error) throw error;
  return (data ?? []) as RawDailyReport[];
}

export default async function DailyPage({ searchParams }: Props) {
  const snapshot = await getSnapshot();
  if (!snapshot) return <NoData />;
  const params = await searchParams;
  const month = pickMonth(snapshot, params.month);
  const connected = supabaseEnabled();
  const reports = connected ? await loadDailyReports(month, snapshot.today) : null;
  const days = reports === null
    ? snapshot.dailyMargins?.[month] ?? salesMonthDays(month, [])
    : salesMonthDays(month, reports);
  const calendarDays = days;
  const orders = snapshot.orderPreviews ?? {};
  const elapsed = calendarDays.filter((day) => day.date <= snapshot.today);
  const selectedDay = elapsed.find((day) => day.date === params.day)
    ?? elapsed.findLast((day) => day.wingSales != null || day.wingByChannel || day.advertisingSpend != null || orders[day.date])
    ?? elapsed.at(-1);
  const salesTotals = salesPeriod(calendarDays, snapshot.today, orders);
  const selectedSales = dailySales(selectedDay, selectedDay ? orders[selectedDay.date] : undefined);
  const soldItems = selectedSales.items;
  const lastRun = snapshot.runs[0];
  const periods = [...snapshot.months].sort();

  return (
    <main className="daily-ledger-page">
      <PageHeader snapshot={{ ...snapshot, months: periods }} title={`${monthLabel(month)} 일별 판매·광고 장부`} month={month} basePath="/daily" />
      {selectedDay && <>
        <section className="panel calendar-ledger-panel" aria-label="판매와 광고비">
          <dl className="ledger-month-summary sales-month-summary" aria-label="월 합계">
            {salesMetrics.map(({ key, label }) => {
              const { amount, partial, tentative } = salesTotals[key];
              return <div key={key}><dt>{label}</dt><dd className={amount !== null && amount < 0 ? "loss" : undefined}>
                {amount === null ? "—" : won(amount)}{amount !== null && (partial || tentative) && <small>{tentative ? "잠정" : "일부"}</small>}
              </dd></div>;
            })}
          </dl>
          <SalesCalendar month={month} days={calendarDays} selected={selectedDay.date} today={snapshot.today} orders={orders} />
          {lastRun?.rocketGrowth === "failed" && <p className="panel-note">최근 로켓그로스 주문을 가져오지 못했습니다. 이전 자료로 표시하고 다음 수집 때 다시 시도합니다.</p>}
          {lastRun && ["failed", "interrupted"].includes(lastRun.status) && <p className="panel-note">최근 주문 수집이 끝나지 않았습니다. 이전에 가져온 자료를 표시합니다.</p>}
          {salesTotals.afterAdvertising.partial && <p className="panel-note">차감액 합계는 매출과 광고비가 모두 있는 날짜만 더한 금액입니다.</p>}
        </section>

        <section id="daily-items" className="panel" aria-labelledby="daily-items-title">
          <h2 id="daily-items-title">{dayLabel(selectedDay.date)} 판매 상품</h2>
          <dl className="daily-metrics sales-day-metrics">
            <div><dt>{selectedSales.tentative ? "매출·주문금액 (잠정)" : "Wing 순매출"}</dt>
              <dd>{selectedSales.revenue === null ? "매출 자료 없음" : won(selectedSales.revenue)}</dd></div>
            <div><dt>{selectedDay.advertisingSource === "ads_archive" ? "집행 광고비 (엑셀 보관값)" : "집행 광고비"}</dt>
              <dd>{selectedSales.advertising === null ? "광고비 자료 없음" : won(selectedSales.advertising)}</dd></div>
            <div><dt>광고비 차감액{selectedSales.tentative && " (잠정)"}</dt><dd className={(selectedSales.afterAdvertising ?? 0) < 0 ? "loss" : undefined}>
              {selectedSales.afterAdvertising === null ? "계산 대기" : won(selectedSales.afterAdvertising)}
            </dd></div>
          </dl>
          {selectedSales.tentative && <p className="panel-note">‘주문 기준 잠정’은 수집된 주문입니다. Wing 파일을 올리면 해당 판매방식의 금액과 수량이 Wing 기준으로 바뀝니다.</p>}
          {selectedSales.waiting.length > 0 && <p className="panel-note">{selectedSales.waiting.map((channel) => channelNames[channel]).join(" · ")} 자료 대기.
            {selectedSales.waiting.includes("growth") && " 로켓그로스 주문은 출고 뒤에 조회됩니다."}</p>}
          {selectedSales.needsNewFullReport && <p className="panel-note">이전에 올린 자료에 판매방식별 내역이 없습니다. Wing 전체 판매방식 파일을 다시 올려 주세요.</p>}
          {soldItems.length > 0 ? <div className="calendar-scroll">
            <table className="daily-items-table wing-sales-items" aria-label="상품별 판매와 주문">
              <thead><tr><th scope="col">상품·옵션</th><th scope="col">수량</th><th scope="col">금액</th></tr></thead>
              <tbody>{soldItems.map((item) => <tr key={`${item.channel ?? ""}|${item.vendorItemId}`}>
                <th scope="row">{item.productName || item.name || "상품명 자료 없음"}
                  {item.productName && <small>{item.name}</small>}
                  <small>옵션 {item.vendorItemId}</small>
                  <small>{item.channel && `${channelNames[item.channel]} · `}{item.origin === "wing" ? "Wing" : "주문 기준 잠정"}</small>
                </th>
                <td>{item.quantity.toLocaleString("ko-KR")}개</td><td>{won(item.amount)}</td>
              </tr>)}</tbody>
              <tfoot><tr><th scope="row">합계</th>
                <td>{selectedSales.quantity === null ? "—" : `${selectedSales.quantity.toLocaleString("ko-KR")}개`}</td>
                <td>{selectedSales.revenue === null ? "—" : won(selectedSales.revenue)}</td>
              </tr></tfoot>
            </table>
          </div> : <p className="panel-note">{selectedDay.wingSource === "wing_products"
            ? "이 날짜의 Wing 판매 파일에 상품 내역이 없습니다."
            : "이 날짜의 Wing 상품별 판매 파일을 올리면 상품과 옵션을 볼 수 있습니다."}</p>}
        </section>
      </>}
      {reports !== null ? <DailyReportForm /> : connected && <p className="panel-note">운영 장부에 일별 자료 저장 표가 필요합니다.</p>}
    </main>
  );
}
