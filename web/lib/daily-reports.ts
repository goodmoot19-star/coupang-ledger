export type OrderChannel = "seller" | "growth";
export type ProductReportSource = "wing_products" | "wing_seller" | "wing_growth";
export type DailyReportSource = ProductReportSource | "wing_summary" | "ads_growth" | "ads_archive" | "ads_archive_month";
export type ReportSaleItem = { vendorItemId: string; name: string; productName?: string; channel?: OrderChannel; amount: number; quantity: number };
export type DailyOrderPreviews = Record<string, Partial<Record<OrderChannel, ReportSaleItem[]>>>;
export type RawDailyReport = {
  report_date: string;
  source: DailyReportSource;
  amount: number;
  quantity: number | null;
  sales_items?: ReportSaleItem[] | null;
  saved_at?: string;
};

type Cell = string | number | boolean | Date | null | undefined;

function isProductReport(source: DailyReportSource): source is ProductReportSource {
  return source === "wing_products" || source === "wing_seller" || source === "wing_growth";
}

const scopedChannel = { wing_products: undefined, wing_seller: "seller", wing_growth: "growth" } as const;

export function reportDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const day = new Date(value + "T00:00:00Z");
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value;
}

export function validReport(row: RawDailyReport, today: string) {
  if (!row || !reportDate(row.report_date) || row.report_date > today) return false;
  if (row.source === "ads_archive_month") {
    return row.report_date.endsWith("-01") && row.amount >= 0 && validMonthlyAmount(row.amount)
      && row.quantity === null && row.sales_items == null;
  }
  if (!Number.isSafeInteger(row.amount)) return false;
  if (row.source === "ads_growth" || row.source === "ads_archive") {
    return row.amount >= 0 && row.quantity === null && row.sales_items == null;
  }
  if (row.source === "wing_summary") return validQuantity(row.quantity) && row.sales_items == null;
  if (!isProductReport(row.source) || !validQuantity(row.quantity) || !Array.isArray(row.sales_items)
    || row.sales_items.length > 1000) return false;
  const items = row.sales_items;
  const scope = scopedChannel[row.source];
  return items.every((item) => item && typeof item.vendorItemId === "string" && /^\d{1,30}$/.test(item.vendorItemId)
    && typeof item.name === "string" && item.name.length <= 500
    && (item.productName === undefined || (typeof item.productName === "string" && item.productName.length <= 500))
    && (scope ? item.channel === scope : item.channel === undefined || item.channel === "seller" || item.channel === "growth")
    && Number.isSafeInteger(item.amount) && validQuantity(item.quantity))
    && new Set(items.map((item) => `${item.channel ?? ""}|${item.vendorItemId}`)).size === items.length
    && items.reduce((sum, item) => sum + item.amount, 0) === row.amount
    && items.reduce((sum, item) => sum + item.quantity, 0) === row.quantity;
}

const clean = (value: Cell) => String(value ?? "").trim().replace(/^\uFEFF/, "");
const header = (value: Cell) => clean(value).toLowerCase().replace(/[\s()]/g, "");
const validQuantity = (value: unknown) => typeof value === "number" && Number.isInteger(value) && Math.abs(value) <= 2_147_483_647;
const validMonthlyAmount = (value: number) => typeof value === "number" && Number.isFinite(value)
  && Number.isSafeInteger(Math.round(value * 10)) && Number(value.toFixed(1)) === value;

function wholeNumber(value: Cell) {
  const text = clean(value).replace(/[,₩￦\s원]/g, "");
  if (!/^-?\d+(?:\.0+)?$/.test(text) || !Number.isSafeInteger(Number(text))) return null;
  return Number(text);
}

function fullDate(value: Cell) {
  if (value instanceof Date && !Number.isNaN(value.getTime())) return value.toISOString().slice(0, 10);
  const text = clean(value);
  const match = text.match(/^(\d{4})(\d{2})(\d{2})(?:\.0+)?$/)
    ?? text.match(/^(\d{4})[.\/-]\s*(\d{1,2})[.\/-]\s*(\d{1,2})\.?$/);
  if (!match) return "";
  const [, y, m, d] = match;
  return `${y}-${m.padStart(2, "0")}-${d.padStart(2, "0")}`;
}

function parseWingProducts(rows: Cell[][], headings: string[], businessDate: string, source: ProductReportSource): RawDailyReport[] {
  const idCol = headings.indexOf("옵션id");
  const amountCol = headings.indexOf("매출원");
  const quantityCol = headings.indexOf("판매량");
  const dateCol = headings.findIndex((c) => ["날짜", "일자", "date"].includes(c));
  const nameCol = headings.indexOf("상품명");
  const optionCol = headings.indexOf("옵션명");
  const channelCol = headings.indexOf("판매방식");
  const scope = scopedChannel[source];
  if (idCol < 0 || amountCol < 0 || quantityCol < 0) {
    throw new Error("Wing 판매분석에서 내려받은 상품별 판매 파일인지 확인해 주세요. 옵션 ID, 매출(원), 판매량 열이 필요합니다.");
  }
  if (dateCol < 0 && !reportDate(businessDate)) {
    throw new Error("상품별 판매 파일에 날짜 열이 없습니다. Wing 조회 기간을 하루로 지정한 뒤 그 날짜를 입력하세요.");
  }
  const days = new Map<string, Map<string, ReportSaleItem>>();
  if (dateCol < 0) days.set(businessDate, new Map());
  for (const [index, row] of rows.slice(1).entries()) {
    const id = clean(row[idCol]);
    if (!id || /^(합계|총계|전체합계|total)$/i.test(id.replace(/\s/g, ""))) continue;
    const date = dateCol < 0 ? businessDate : fullDate(row[dateCol]);
    const amount = wholeNumber(row[amountCol]);
    const quantity = wholeNumber(row[quantityCol]);
    if (!/^\d{1,30}$/.test(id) || !reportDate(date) || amount === null || quantity === null) {
      throw new Error(`${index + 2}번째 줄의 날짜, 옵션 ID, 매출(원), 판매량을 확인해 주세요.`);
    }
    const items = days.get(date) ?? new Map();
    const rawChannel = header(row[channelCol]);
    const channel: OrderChannel | undefined = rawChannel === "판매자배송" ? "seller" : rawChannel === "로켓그로스" ? "growth" : undefined;
    if (scope && channelCol >= 0 && channel !== scope) {
      throw new Error(`${index + 2}번째 줄의 판매방식이 올리려는 자료 종류와 달라요.`);
    }
    const itemChannel = scope ?? channel;
    const key = `${itemChannel ?? ""}|${id}`;
    if (items.has(key)) throw new Error(`${date} 옵션 ${id}가 여러 번 나와요. 중복된 파일 행을 확인해 주세요.`);
    const productName = clean(row[nameCol]).slice(0, 500);
    const optionName = clean(row[optionCol]).slice(0, 500);
    items.set(key, { vendorItemId: id, name: optionName || productName,
      ...(optionName && productName && optionName !== productName && { productName }),
      ...(itemChannel && { channel: itemChannel }), amount, quantity });
    days.set(date, items);
  }
  if (!days.size || days.size > 3660) throw new Error("상품별 판매 자료의 날짜를 확인해 주세요.");
  return [...days.entries()].map(([report_date, items]) => {
    const sales_items = [...items.values()];
    return { report_date, source, amount: sales_items.reduce((sum, item) => sum + item.amount, 0),
      quantity: sales_items.reduce((sum, item) => sum + item.quantity, 0), sales_items };
  });
}

function parseWorkbookMonthlyAdvertising(rows: Cell[][]): RawDailyReport[] {
  const headings = rows.findIndex((row) => row.map(header).includes("월") && row.map(header).includes("광고비"));
  const year = rows.slice(0, headings).flat().map(clean).find((cell) => /^\d{4}년$/.test(cell));
  if (headings < 0 || !year) throw new Error("엑셀 월 합계에서 연도, 월, 광고비 열을 확인해 주세요.");
  const columns = rows[headings].map(header);
  const monthCol = columns.indexOf("월");
  const amountCol = columns.indexOf("광고비");
  const reports = new Map<string, RawDailyReport>();
  for (const row of rows.slice(headings + 1)) {
    const month = clean(row[monthCol]).match(/^(0?[1-9]|1[0-2])월$/)?.[1];
    const text = clean(row[amountCol]).replace(/[,₩￦\s원]/g, "");
    if (!month || !text) continue;
    const amount = Number(text);
    if (!/^\d+(?:\.\d+)?$/.test(text) || !validMonthlyAmount(amount)) throw new Error(`${month}월 광고비를 확인해 주세요.`);
    const report_date = `${year.slice(0, 4)}-${month.padStart(2, "0")}-01`;
    if (reports.has(report_date)) throw new Error(`${month}월 광고비가 여러 줄입니다.`);
    reports.set(report_date, { report_date, source: "ads_archive_month", amount, quantity: null });
  }
  if (!reports.size) throw new Error("엑셀에 입력된 월 광고비 합계가 없습니다.");
  return [...reports.values()];
}

export function parseDailyReport(rows: Cell[][], source: DailyReportSource, rangeStart: string): RawDailyReport[] {
  if (source === "ads_archive_month") return parseWorkbookMonthlyAdvertising(rows);
  const headings = (rows[0] ?? []).map(header);
  if (isProductReport(source)) return parseWingProducts(rows, headings, rangeStart, source);
  const dateCol = headings.findIndex((c) => ["날짜", "일자", "date", "category", "카테고리"].includes(c));
  const amountCol = headings.findIndex((c) => ["집행광고비원", "집행광고비"].includes(c));
  if (dateCol < 0 || amountCol < 0 || headings.includes("캠페인id")) {
    throw new Error("광고센터 매출성장 화면에서 받은 CSV인지 확인해 주세요. 날짜와 집행 광고비 열이 필요합니다.");
  }
  const days = new Map<string, RawDailyReport>();
  let year = reportDate(rangeStart) ? Number(rangeStart.slice(0, 4)) : null;
  let previousMonth = reportDate(rangeStart) ? Number(rangeStart.slice(5, 7)) : null;

  for (const [index, row] of rows.slice(1).entries()) {
    const rawDate = row[dateCol];
    const text = clean(rawDate);
    if (!text || /^(합계|총계|total)$/i.test(text)) continue;
    let date = fullDate(rawDate);
    const short = text.match(/^(\d{1,2})[.\/-]\s*(\d{1,2})(?:\s*\([^)]*\))?$/);
    if (!date && short && year !== null) {
      const [, m, d] = short;
      if (previousMonth === 12 && Number(m) === 1) year++;
      previousMonth = Number(m);
      date = `${year}-${m.padStart(2, "0")}-${d.padStart(2, "0")}`;
    }
    const amount = wholeNumber(row[amountCol]);
    if (!reportDate(date) || amount === null || amount < 0) {
      throw new Error(`${index + 2}번째 줄의 날짜나 금액을 확인해 주세요. 날짜에 연도가 없으면 조회 시작일을 입력하세요.`);
    }
    if (days.has(date)) throw new Error(`${date} 집행 광고비가 여러 줄입니다. 매출성장 화면의 CSV를 올려주세요.`);
    days.set(date, { report_date: date, source: "ads_growth", amount, quantity: null });
  }
  if (days.size < 1 || days.size > 3660) throw new Error("일별 자료가 없거나 10년 범위를 넘습니다.");
  return [...days.values()];
}

export function delimitedReport(text: string) {
  const delimiter = text.split(/\r?\n/, 1)[0].includes("\t") ? "\t" : ",";
  const rows: string[][] = [];
  let row: string[] = [];
  let value = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === '"' && quoted && text[i + 1] === '"') {
      value += ch;
      i++;
    } else if (ch === '"') {
      quoted = !quoted;
    } else if (quoted || (ch !== delimiter && ch !== "\r" && ch !== "\n")) {
      value += ch;
    } else {
      row.push(value);
      value = "";
      if (ch !== delimiter) {
        rows.push(row);
        row = [];
        if (ch === "\r" && text[i + 1] === "\n") i++;
      }
    }
  }
  if (quoted) throw new Error("CSV의 따옴표 형식을 확인해 주세요.");
  if (value || row.length) rows.push([...row, value]);
  return rows;
}
