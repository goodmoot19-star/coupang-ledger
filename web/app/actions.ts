"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { createClient, signedInClient, supabaseEnabled } from "@/lib/supabase/server";

export type FormState = { ok: boolean; message: string } | null;

function wholeWon(value: FormDataEntryValue | null): number | null {
  const text = String(value ?? "").replace(/[,\s원]/g, "");
  if (!/^\d+$/.test(text)) return null;
  const n = Number(text);
  return Number.isSafeInteger(n) ? n : null;
}

function isoDate(value: FormDataEntryValue | null): string | null {
  const text = String(value ?? "");
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : null;
}

export async function saveCost(_prev: FormState, form: FormData): Promise<FormState> {
  const vendorItemId = String(form.get("vendorItemId") ?? "");
  const unitCost = wholeWon(form.get("unitCost"));
  const scope = String(form.get("scope") ?? "all");
  const from = scope === "all" ? "2000-01-01" : isoDate(form.get("from"));
  if (!/^\d+$/.test(vendorItemId)) return { ok: false, message: "상품을 찾을 수 없어요." };
  if (unitCost === null) return { ok: false, message: "원가를 숫자로 입력하세요. 예: 7200" };
  if (!from) return { ok: false, message: "적용 시작일을 고르세요." };

  const supabase = await signedInClient();
  const { error } = await supabase
    .from("product_costs")
    .upsert({ vendor_item_id: vendorItemId, unit_cost: unitCost, effective_from: from }, { onConflict: "vendor_item_id,effective_from" });
  if (error) return { ok: false, message: `저장하지 못했어요: ${error.message}` };
  revalidatePath("/", "layout");
  return { ok: true, message: `원가 ${unitCost.toLocaleString("ko-KR")}원을 저장했어요.` };
}

export async function addExpense(_prev: FormState, form: FormData): Promise<FormState> {
  const date = isoDate(form.get("date"));
  const amount = wholeWon(form.get("amount"));
  const category = String(form.get("category") ?? "").trim();
  const memo = String(form.get("memo") ?? "").trim().slice(0, 200) || null;
  if (!date) return { ok: false, message: "날짜를 고르세요." };
  if (amount === null || amount === 0) return { ok: false, message: "금액을 숫자로 입력하세요. 예: 50000" };
  if (!category) return { ok: false, message: "항목을 고르세요." };

  const supabase = await signedInClient();
  const { error } = await supabase.from("expenses").insert({ expense_date: date, category, amount, memo });
  if (error) return { ok: false, message: `저장하지 못했어요: ${error.message}` };
  revalidatePath("/", "layout");
  return { ok: true, message: `${category} ${amount.toLocaleString("ko-KR")}원을 추가했어요.` };
}

export async function deleteExpense(form: FormData): Promise<void> {
  const id = Number(form.get("id"));
  if (!Number.isSafeInteger(id)) return;
  const supabase = await signedInClient();
  await supabase.from("expenses").delete().eq("id", id);
  revalidatePath("/", "layout");
}

export async function signIn(_prev: FormState, form: FormData): Promise<FormState> {
  if (!supabaseEnabled()) return { ok: false, message: "Supabase가 연결되지 않았어요." };
  const supabase = await createClient();
  const { error } = await supabase.auth.signInWithPassword({
    email: String(form.get("email") ?? "").trim(),
    password: String(form.get("password") ?? ""),
  });
  if (error) return { ok: false, message: "이메일 또는 비밀번호가 맞지 않아요." };
  redirect("/");
}

export async function signOut(): Promise<void> {
  if (supabaseEnabled()) {
    const supabase = await createClient();
    await supabase.auth.signOut();
  }
  redirect("/login");
}
