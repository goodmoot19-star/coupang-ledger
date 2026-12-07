import Link from "next/link";
import { dailySales, mondayCalendarWeeks, salesMetrics, salesPeriod, type DailySalesDay } from "@/lib/daily-sales";
import { dayLabel } from "@/lib/format";

const weekdays = ["월", "화", "수", "목", "금", "토", "일"];

function Amount({ value, missing, partial }: { value: number | null; missing: string; partial?: boolean }) {
  if (value === null) return <span className="calendar-no-data" aria-label={missing} title={missing}>—</span>;
  return <span className={value < 0 ? "loss" : undefined}>
    {value.toLocaleString("ko-KR")}
    {partial && <small className="calendar-partial">일부</small>}
  </span>;
}

export default function SalesCalendar({ month, days, selected, today }: {
  month: string; days: DailySalesDay[]; selected: string; today: string;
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
          const reports = week.flatMap((day) => day ? [{ date: day.date, wingSales: day.report?.wingSales ?? null,
            advertisingSpend: day.report?.advertisingSpend ?? null }] : []);
          const totals = salesPeriod(reports, today);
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
              {week.map((day, column) => <td key={column} className={day?.date === selected ? "calendar-selected" : undefined}>
                {day && day.date <= today && <Amount value={dailySales(day.report)[key]}
                  missing={key === "advertising" ? "광고비 자료 없음" : `${label} 자료 없음`} />}
              </td>)}
              <td className="calendar-week-total"><Amount value={totals[key].amount} partial={totals[key].partial} missing="자료 없음" /></td>
            </tr>)}
          </tbody>;
        })}
      </table>
    </div>
  );
}
