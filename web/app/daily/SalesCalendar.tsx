import Link from "next/link";
import { dailySales, mondayCalendarWeeks, salesMetrics, salesPeriod, type SalesDay } from "@/lib/daily-sales";
import { dayLabel } from "@/lib/format";
import type { DailyOrderPreviews } from "@/lib/daily-reports";

const weekdays = ["월", "화", "수", "목", "금", "토", "일"];

function Amount({ value, missing, partial, tentative }: { value: number | null; missing: string; partial?: boolean; tentative?: boolean }) {
  if (value === null) return <span className="calendar-no-data" aria-label={missing} title={missing}>—</span>;
  return <span className={value < 0 ? "loss" : undefined}>
    {value.toLocaleString("ko-KR")}
    {(partial || tentative) && <small className="calendar-partial">{tentative ? "잠정" : "일부"}</small>}
  </span>;
}

export default function SalesCalendar({ month, days, selected, today, orders }: {
  month: string; days: SalesDay[]; selected: string; today: string; orders: DailyOrderPreviews;
}) {
  return (
    <div className="calendar-scroll ledger-calendar-scroll" role="region" aria-label="일별 판매·광고 달력" tabIndex={0}>
      <table className="ledger-calendar sales-calendar">
        <caption>금액 단위 원</caption>
        <thead><tr>
          <th scope="col">항목</th>
          {weekdays.map((day) => <th key={day} scope="col">{day}</th>)}
          <th scope="col">주차 합계</th>
        </tr></thead>
        {mondayCalendarWeeks(month, days).map((week, index) => {
          const reports = week.flatMap((day) => day ? [day.report ?? { date: day.date, wingSales: null, advertisingSpend: null }] : []);
          const totals = salesPeriod(reports, today, orders);
          return <tbody key={index}>
            <tr className="calendar-dates">
              <th scope="row">날짜</th>
              {week.map((day, column) => <td key={column} className={day?.date === selected ? "calendar-selected" : undefined}>
                {day && (day.report && day.date <= today
                  ? <Link href={`/daily?month=${month}&day=${day.date}#daily-items`} prefetch={false}
                    aria-label={`${dayLabel(day.date)} 판매 상품 보기`} aria-current={day.date === selected ? "date" : undefined}>{day.dayNumber}일</Link>
                  : `${day.dayNumber}일`)}
              </td>)}
              <td className="calendar-week-total">{index + 1}주차</td>
            </tr>
            {salesMetrics.map(({ key, label, row }) => <tr key={key} className={`calendar-${row}-row`}>
              <th scope="row">{label}</th>
              {week.map((day, column) => {
                const sales = dailySales(day?.report, day ? orders[day.date] : undefined);
                return <td key={column} className={day?.date === selected ? "calendar-selected" : undefined}>
                  {day && day.date <= today && <Amount value={sales[key]} tentative={key !== "advertising" && sales.tentative}
                    partial={key !== "advertising" && sales.waiting.length > 0}
                    missing={key === "advertising" ? "광고비 자료 없음" : `${label} 자료 없음`} />}
                </td>;
              })}
              <td className="calendar-week-total"><Amount value={totals[key].amount} partial={totals[key].partial}
                tentative={totals[key].tentative} missing="자료 없음" /></td>
            </tr>)}
          </tbody>;
        })}
      </table>
    </div>
  );
}
