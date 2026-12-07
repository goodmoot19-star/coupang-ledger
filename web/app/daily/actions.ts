"use server";

import { revalidatePath } from "next/cache";
import { validReport, type RawDailyReport } from "@/lib/daily-reports";
import { dayLabel } from "@/lib/format";
import { missingRelation, todayKst } from "@/lib/supabase/read";
import { signedInClient } from "@/lib/supabase/server";

export async function importDailyReport(rows: RawDailyReport[]) {
  const db = await signedInClient();
  const today = todayKst();
  if (!Array.isArray(rows) || rows.length < 1 || rows.length > 3660
    || !rows.every((row) => validReport(row, today))) {
    return { message: "날짜와 금액을 확인해 주세요. 오늘까지의 일별 자료를 올릴 수 있습니다." };
  }
  const savedAt = new Date().toISOString();
  const reports = rows.map(({ report_date, source, amount, quantity, sales_items }) => ({
    report_date, source, amount, quantity, saved_at: savedAt,
    sales_items: sales_items?.map(({ vendorItemId, name, amount, quantity, productName, channel }) => ({
      vendorItemId, name, amount, quantity, productName, channel,
    })) ?? null,
  }));
  const { error } = await db.from("daily_reports").upsert(reports, { onConflict: "owner_id,report_date,source", defaultToNull: false });
  if (error) return { message: missingRelation(error)
    ? "운영 장부에 일별 자료 저장 표가 아직 설치되지 않았습니다."
    : "자료를 저장하지 못했습니다. 다시 시도해 주세요." };
  revalidatePath("/daily");
  const unit = rows.every((row) => row.source === "ads_archive_month") ? "개월" : "일";
  if (rows.length === 1 && unit === "일") return { message: `${dayLabel(rows[0].report_date)} 자료를 저장했습니다.` };
  return { message: `${rows.length.toLocaleString("ko-KR")}${unit}의 자료를 저장했습니다.` };
}
