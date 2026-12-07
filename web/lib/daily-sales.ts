import type { RawDailyReport, ReportSaleItem } from "./daily-reports";

export type DailySalesDay = {
  date: string;
  wingSales: number | null;
  wingQuantity?: number | null;
  wingItems?: ReportSaleItem[];
  wingSource?: "wing_products" | "wing_summary";
  advertisingSpend: number | null;
  advertisingSource?: "ads_growth" | "ads_archive";
};

export function mondayCalendarWeeks<T extends { date: string }>(month: string, days: T[]) {
  const [year, number] = month.split("-").map(Number);
  const offset = (new Date(`${month}-01T00:00:00Z`).getUTCDay() + 6) % 7;
  const length = new Date(Date.UTC(year, number, 0)).getUTCDate();
  const byDate = new Map(days.map((day) => [day.date, day]));
  return Array.from({ length: Math.ceil((length + offset) / 7) }, (_, week) =>
    Array.from({ length: 7 }, (_, column) => {
      const dayNumber = week * 7 + column - offset + 1;
      if (dayNumber < 1 || dayNumber > length) return null;
      const date = `${month}-${String(dayNumber).padStart(2, "0")}`;
      return { date, dayNumber, report: byDate.get(date) };
    }));
}


export const salesMetrics = [
  { key: "revenue", label: "Wing 순매출", row: "sales" },
  { key: "advertising", label: "집행 광고비", row: "advertising" },
  { key: "afterAdvertising", label: "광고비 차감액", row: "final" },
] as const;

export function dailySales(day?: DailySalesDay) {
  const revenue = day?.wingSales ?? null;
  const advertising = day?.advertisingSpend ?? null;
  return { revenue, advertising, afterAdvertising: revenue === null || advertising === null ? null : revenue - advertising };
}

export function salesPeriod(days: DailySalesDay[], through: string) {
  const elapsed = days.filter((day) => day.date <= through).map(dailySales);
  return Object.fromEntries(salesMetrics.map(({ key }) => {
    const known = elapsed.flatMap((day) => day[key] === null ? [] : [day[key]]);
    return [key, {
      amount: known.length ? known.reduce((sum, amount) => sum + amount, 0) : null,
      partial: known.length < elapsed.length,
    }];
  })) as Record<(typeof salesMetrics)[number]["key"], { amount: number | null; partial: boolean }>;
}

export function salesMonthDays(month: string, reports: RawDailyReport[]): DailySalesDay[] {
  const [year, monthNumber] = month.split("-").map(Number);
  const length = new Date(Date.UTC(year, monthNumber, 0)).getUTCDate();
  const bySourceAndDate = new Map(reports.map((report) => [report.source + "|" + report.report_date, report]));
  return Array.from({ length }, (_, index) => {
    const date = month + "-" + String(index + 1).padStart(2, "0");
    const get = (source: RawDailyReport["source"]) => bySourceAndDate.get(source + "|" + date);
    const products = get("wing_products");
    const summary = get("wing_summary");
    const growth = get("ads_growth");
    const archive = get("ads_archive");
    const sales = products ?? summary;
    const ads = growth ?? archive;
    return {
      date,
      wingSales: sales ? Number(sales.amount) : null,
      wingQuantity: sales?.quantity ?? null,
      wingItems: products?.sales_items ?? [],
      wingSource: products ? "wing_products" : summary ? "wing_summary" : undefined,
      advertisingSpend: ads ? Number(ads.amount) : null,
      advertisingSource: growth ? "ads_growth" : archive ? "ads_archive" : undefined,
    };
  });
}
