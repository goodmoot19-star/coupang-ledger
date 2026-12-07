"use client";

import { useState, type FormEvent } from "react";
import { delimitedReport, parseDailyReport, type DailyReportSource } from "@/lib/daily-reports";
import { importDailyReport } from "./actions";

export default function DailyReportForm() {
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const source = String(form.get("source")) as DailyReportSource;
    const file = form.get("report");
    if (!(file instanceof File) || !file.size || file.size > 12_000_000) {
      setMessage("12MB 이하의 자료 파일을 선택해 주세요.");
      return;
    }
    setPending(true);
    setMessage("");
    try {
      const rows = /\.xlsx$/i.test(file.name)
        ? await (await import("read-excel-file/browser")).readSheet(file, 1)
        : await file.arrayBuffer().then((bytes) => {
          try { return delimitedReport(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); }
          catch (error) {
            if (!(error instanceof TypeError)) throw error;
            return delimitedReport(new TextDecoder("euc-kr").decode(bytes));
          }
        });
      const result = await importDailyReport(parseDailyReport(rows, source, String(form.get("rangeStart") ?? "")));
      setMessage(result.message);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "자료 파일을 읽지 못했습니다.");
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="panel">
      <summary>Wing 매출·광고센터 자료 올리기</summary>
      <form className="entry-form" onSubmit={save}>
        <label>
          자료 종류
          <select name="source" required>
            <option value="wing_products">Wing 상품별 판매 엑셀 (전체 판매방식)</option>
            <option value="wing_seller">Wing 상품별 판매 엑셀 (판매자배송만)</option>
            <option value="wing_growth">Wing 상품별 판매 엑셀 (로켓그로스만)</option>
            <option value="ads_growth">광고센터 매출성장 집행 광고비 CSV</option>
          </select>
        </label>
        <label>
          자료 파일
          <input name="report" type="file" accept=".xlsx,.csv,.tsv" required />
        </label>
        <label>
          조회일 (파일에 날짜나 연도가 없는 경우)
          <input name="rangeStart" type="date" />
        </label>
        <p className="panel-note">Wing에서 하루를 조회하고 같은 판매방식의 자료 종류를 선택하세요. 광고비는 광고센터 매출성장 화면의 일별 CSV를 올리세요.</p>
        <button className="btn" type="submit" disabled={pending}>{pending ? "확인 중…" : "자료 저장"}</button>
        {message && <p role="status">{message}</p>}
      </form>
    </details>
  );
}
