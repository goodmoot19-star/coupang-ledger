"""쿠팡 장부 수집기 — 트레이 프로그램.

컴퓨터를 잘 모르는 사람이 쓴다고 생각하고 만들었다.
- 트레이 아이콘 색으로 상태를 보여 준다(초록 정상 · 파랑 가져오는 중 · 노랑 확인 필요 · 빨강 문제 · 회색 설정 전).
- 아이콘을 누르면 상태 창, 오른쪽 클릭하면 메뉴.
- 키 입력·연결 테스트·자동 실행·연습→실제 전환을 모두 설정 창에서 한다(명령어 없음).
- 정해진 간격(기본 30분)마다 수집하고, 문제가 생겼을 때만 Windows 알림을 띄운다.

실행: python -m ledger.app   (실행 파일로 묶으면 더블클릭)
"""

from __future__ import annotations

import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
import webbrowser
from contextlib import closing
from datetime import date, datetime
from tkinter import messagebox, ttk

from . import paths
from .alerts import Notifier
from .config import Config, load_config, split_order_numbers
from .coupang_client import CoupangError
from .envfile import ensure_env, update_env
from .icons import COLORS, make_icon
from .jobs import collect_namhae, run_collection, supabase
from .namhae_client import NamhaeClient, NamhaeError, NamhaeOrder, validate_order_number
from .runlock import AlreadyRunning, RunLock, redirect_output_to_log
from .runner import KEY_LIFETIME_DAYS, current_public_ip
from .status import Status, evaluate, next_run_at
from .store import Store
from .timeutil import KST, now_kst
from .tools import (autostart_enabled, create_desktop_shortcut, purge_mock, set_autostart, support_report,
                    test_coupang, test_supabase)

APP_TITLE = "쿠팡 장부 수집기"
INSTANCE_PORT = 47213
INK, SOFT, PAPER, CARD, RULE = "#17233B", "#5B6678", "#EEF1F6", "#FFFFFF", "#D9DEE7"
FONT = "Malgun Gothic" if sys.platform == "win32" else "Noto Sans CJK KR"


class AppNotifier(Notifier):
    """수집기 내부 알림은 로그에만 남긴다. 사용자 알림은 상태가 나빠질 때 트레이가 한 번 띄운다."""

    def send(self, title: str, message: str) -> None:
        print(f"[알림] {title}: {message}")


# ---------------------------------------------------------------- 한 번만 실행

def signal_running_instance() -> bool:
    """이미 켜져 있으면 그쪽 창을 띄우라고 알리고 True."""
    try:
        with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1) as conn:
            conn.sendall(b"show")
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 앱

class LedgerApp:
    def __init__(self, *, minimized: bool = False, use_tray: bool = True) -> None:
        self.home = paths.app_home()
        os.chdir(self.home)
        ensure_env(paths.env_path())
        self.config = load_config(paths.env_path())
        self.events: queue.Queue = queue.Queue()
        self.running = False
        self.last_attempt: datetime | None = None
        self.last_level: str | None = None
        self.status = Status("gray", "준비 중이에요", "")
        self.coupang_ok = False

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_TITLE)
        try:   # 창 왼쪽 위·작업 표시줄에도 같은 장부 아이콘
            from PIL import ImageTk
            self._window_icon = ImageTk.PhotoImage(make_icon("green", 64))
            self.root.iconphoto(True, self._window_icon)
        except Exception:
            pass
        self._style()
        self.status_win: tk.Toplevel | None = None
        self.settings_win: tk.Toplevel | None = None

        self.tray = self._start_tray() if use_tray else None
        threading.Thread(target=self._instance_server, daemon=True).start()

        self.root.after(300, self._pump)
        self.root.after(2_000, self._tick)
        self.refresh()
        if not minimized:
            self.show_status()
        if not self.config.has_coupang_keys and self.config.mode != "mock":
            self.root.after(800, self.show_settings)

    # ---------- 바탕 ----------

    def _style(self) -> None:
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure(".", font=(FONT, 10))
        style.configure("TNotebook.Tab", padding=(14, 6))
        style.configure("Big.TButton", font=(FONT, 10, "bold"), padding=(10, 8))
        style.configure("Card.TCheckbutton", background=CARD)

    def _start_tray(self):
        import pystray   # 윈도에서는 트레이, 다른 OS에서는 시험용

        def act(name):
            return lambda icon, item: self.events.put(name)

        menu = pystray.Menu(
            pystray.MenuItem("상태 보기", act("status"), default=True),
            pystray.MenuItem("지금 가져오기", act("collect")),
            pystray.MenuItem("장부 열기", act("web")),
            pystray.MenuItem("설정", act("settings")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("끄기", act("quit")),
        )
        icon = pystray.Icon("CoupangLedger", make_icon("gray"), APP_TITLE, menu)
        try:
            icon.run_detached()   # 윈도: 트레이가 따로 돌고 tkinter 가 주 스레드를 쓴다
        except NotImplementedError:   # 시험용 백엔드
            threading.Thread(target=icon.run, daemon=True).start()
        return icon

    def _instance_server(self) -> None:
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", INSTANCE_PORT))
            server.listen(2)
        except OSError:
            return
        while True:
            conn, _ = server.accept()
            with conn:
                if conn.recv(16) == b"show":
                    self.events.put("status")

    def _pump(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if callable(event):
                event()
            elif event == "status":
                self.show_status()
            elif event == "collect":
                self.collect_now()
            elif event == "web":
                self.open_web()
            elif event == "settings":
                self.show_settings()
            elif event == "quit":
                self.quit()
        self.root.after(300, self._pump)

    def _tick(self) -> None:
        now = datetime.now(KST)
        if self.can_collect and not self.running and now >= next_run_at(self.last_attempt, self.config.collect_every_minutes, now):
            self.collect_now()
        self.refresh()
        self.root.after(15_000, self._tick)

    # ---------- 수집 ----------

    @property
    def can_collect(self) -> bool:
        """실제 모드인데 키가 없으면 자동 수집을 쉬게 한다(빨간 불이 쌓이지 않게)."""
        return self.config.mode == "mock" or self.config.has_coupang_keys

    def collect_now(self) -> None:
        if self.running:
            return
        if not self.can_collect:
            messagebox.showinfo(APP_TITLE, "쿠팡 키를 먼저 넣어 주세요. 설정 창을 열게요.")
            self.show_settings()
            return
        self.running = True
        self.last_attempt = datetime.now(KST)
        self.refresh()
        threading.Thread(target=self._collect_worker, daemon=True).start()

    def _collect_worker(self) -> None:
        try:
            with RunLock(self.home / "ledger.lock"):
                run_collection(self.config, AppNotifier(self.config))
        except AlreadyRunning as exc:
            print(exc)
        except CoupangError as exc:   # 키 없음, 확인 전 연결 등: 실행 자체를 못 함
            print(f"수집을 시작하지 못했습니다: {exc}")
            message = str(exc)
            self.events.put(lambda: self._record_start_failure(message))
        except Exception as exc:   # 앱이 죽지 않게 한다
            print(f"예상하지 못한 오류: {type(exc).__name__}: {exc}")
        finally:
            self.events.put(self._collect_done)

    def _record_start_failure(self, message: str) -> None:
        store = Store(self.config.db_path)
        try:
            stamp = now_kst().isoformat()
            run_id = f"start-{int(time.time())}"
            store.start_run(run_id, self.config.mode, stamp, stamp[:10], stamp[:10])
            store.finish_run(run_id, stamp, "failed", error=message)
        finally:
            store.close()

    def _collect_done(self) -> None:
        self.running = False
        self.refresh()

    # ---------- 상태 ----------

    def refresh(self) -> None:
        store = Store(self.config.db_path)
        try:
            self.status = evaluate(store, self.config, datetime.now(KST), running=self.running)
        finally:
            store.close()
        if self.tray is not None:
            self.tray.icon = make_icon(self.status.level)
            self.tray.title = self.status.tooltip
            if self.status.level in ("red", "yellow") and self.status.level != self.last_level:
                try:
                    self.tray.notify(self.status.detail[:200], self.status.title)
                except Exception:
                    pass
        if self.status.level != "blue":
            self.last_level = self.status.level
        self._update_status_window()

    # ---------- 상태 창 ----------

    def show_status(self) -> None:
        if self.status_win is None or not self.status_win.winfo_exists():
            self._build_status_window()
        self._update_status_window()
        self.status_win.deiconify()
        self.status_win.lift()
        self.status_win.focus_force()

    def _build_status_window(self) -> None:
        win = tk.Toplevel(self.root, bg=PAPER)
        win.title(APP_TITLE)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", win.withdraw)   # 닫아도 수집은 계속
        self.status_win = win

        card = tk.Frame(win, bg=CARD, padx=22, pady=18)
        card.pack(fill="both", padx=14, pady=(14, 8))
        head = tk.Frame(card, bg=CARD)
        head.pack(fill="x")
        self.s_dot = tk.Canvas(head, width=22, height=22, bg=CARD, highlightthickness=0)
        self.s_dot.pack(side="left", padx=(0, 10))
        self.s_title = tk.Label(head, bg=CARD, fg=INK, font=(FONT, 16, "bold"), anchor="w")
        self.s_title.pack(side="left", fill="x")
        self.s_detail = tk.Label(card, bg=CARD, fg=SOFT, font=(FONT, 10), justify="left",
                                 wraplength=360, anchor="w")
        self.s_detail.pack(fill="x", pady=(8, 12))
        tk.Frame(card, bg=RULE, height=1).pack(fill="x", pady=(0, 10))
        rows = tk.Frame(card, bg=CARD)
        rows.pack(fill="x")
        self.s_rows = {}
        for i, label in enumerate(("마지막 수집", "다음 수집", "데이터")):
            tk.Label(rows, text=label, bg=CARD, fg=SOFT, font=(FONT, 10)).grid(row=i, column=0, sticky="w", pady=2)
            value = tk.Label(rows, bg=CARD, fg=INK, font=(FONT, 10, "bold"))
            value.grid(row=i, column=1, sticky="e", pady=2)
            self.s_rows[label] = value
        rows.columnconfigure(1, weight=1)

        buttons = tk.Frame(win, bg=PAPER)
        buttons.pack(fill="x", padx=14)
        self.s_collect = ttk.Button(buttons, text="지금 가져오기", style="Big.TButton", command=self.collect_now)
        self.s_collect.grid(row=0, column=0, sticky="ew", padx=(0, 4), pady=4)
        ttk.Button(buttons, text="장부 열기", style="Big.TButton", command=self.open_web).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=4)
        ttk.Button(buttons, text="설정", command=self.show_settings).grid(
            row=1, column=0, sticky="ew", padx=(0, 4), pady=4)
        ttk.Button(buttons, text="문제 해결 정보 복사", command=self.copy_support).grid(
            row=1, column=1, sticky="ew", padx=(4, 0), pady=4)
        buttons.columnconfigure((0, 1), weight=1, uniform="b")
        tk.Label(win, text="이 창을 닫아도 수집은 계속돼요.\n완전히 끄려면 화면 오른쪽 아래 장부 아이콘을\n오른쪽 클릭 → 끄기.",
                 bg=PAPER, fg=SOFT, font=(FONT, 9), justify="center").pack(padx=14, pady=(6, 14))
        center(win)

    def _update_status_window(self) -> None:
        if self.status_win is None or not self.status_win.winfo_exists():
            return
        s = self.status
        self.s_dot.delete("all")
        self.s_dot.create_oval(2, 2, 20, 20, fill=COLORS[s.level], outline="")
        self.s_title.config(text=s.title)
        self.s_detail.config(text="\n".join([s.detail, *s.tips]).strip())
        self.s_rows["마지막 수집"].config(text=f"{s.last_success:%m월 %d일 %H:%M}" if s.last_success else "아직 없음")
        nxt = next_run_at(self.last_attempt, self.config.collect_every_minutes, datetime.now(KST))
        self.s_rows["다음 수집"].config(text="가져오는 중" if self.running else
                                     f"{nxt:%H:%M}쯤" if self.can_collect else "쿠팡 키 입력 후")
        self.s_rows["데이터"].config(text="연습용 가짜 데이터" if self.config.mode == "mock" else "실제 쿠팡")
        self.s_collect.state(["disabled"] if self.running else ["!disabled"])

    # ---------- 버튼 동작 ----------

    def open_web(self) -> None:
        if self.config.web_url:
            webbrowser.open(self.config.web_url)
        else:
            messagebox.showinfo(APP_TITLE, "장부 주소가 아직 없어요. 설정 → 일반에서 장부 주소를 넣어 주세요.")

    def copy_support(self) -> None:
        store = Store(self.config.db_path)
        try:
            text = support_report(store, self.config, paths.log_path())
        finally:
            store.close()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()
        who = self.config.helper_name or "개발자"
        messagebox.showinfo(APP_TITLE, f"복사했어요.\n카카오톡 대화창에 붙여넣기(Ctrl+V)해서 {who}에게 보내 주세요.\n"
                                       "쿠팡 키 같은 비밀번호는 들어 있지 않아요.")

    def quit(self) -> None:
        if not messagebox.askyesno(APP_TITLE, "끄면 장부가 더 이상 업데이트되지 않아요.\n정말 끌까요?\n\n"
                                              "(다시 켜려면 바탕화면의 '쿠팡 장부 수집기'를 두 번 누르세요)"):
            return
        self.root.destroy()

    def reload_config(self) -> None:
        self.config = load_config(paths.env_path())
        self.refresh()

    def run_in_background(self, work, done) -> None:
        """오래 걸리는 일(인터넷)을 화면이 멈추지 않게 따로 돌리고, 끝나면 화면에서 done(결과)."""
        def worker():
            try:
                result = work()
            except Exception as exc:
                result = exc
            self.events.put(lambda: done(result))
        threading.Thread(target=worker, daemon=True).start()

    # ---------- 설정 창 ----------

    def show_settings(self) -> None:
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self.settings_win.lift()
            return
        SettingsWindow(self)

    def run(self) -> None:
        self.root.mainloop()


class SettingsWindow:
    def __init__(self, app: LedgerApp) -> None:
        self.app = app
        self.win = win = tk.Toplevel(app.root, bg=PAPER)
        app.settings_win = win
        win.title(f"{APP_TITLE} · 설정")
        win.resizable(False, False)
        notebook = ttk.Notebook(win)
        notebook.pack(fill="both", expand=True, padx=12, pady=12)
        self.vars: dict[str, tk.Variable] = {}
        notebook.add(self._coupang_tab(notebook), text="쿠팡 연결")
        notebook.add(self._namhae_tab(notebook), text="남해운송")
        notebook.add(self._general_tab(notebook), text="일반")
        notebook.add(self._advanced_tab(notebook), text="서버 연결")
        self.refresh_ip()
        center(win)

    # 공통 부품
    def _frame(self, parent) -> tk.Frame:
        return tk.Frame(parent, bg=CARD, padx=18, pady=14)

    def _heading(self, parent, text: str) -> None:
        tk.Label(parent, text=text, bg=CARD, fg=INK, font=(FONT, 11, "bold"), anchor="w").pack(fill="x", pady=(8, 2))

    def _note(self, parent, text: str, color: str = SOFT) -> tk.Label:
        label = tk.Label(parent, text=text, bg=CARD, fg=color, font=(FONT, 9), justify="left",
                         wraplength=440, anchor="w")
        label.pack(fill="x", pady=(0, 4))
        return label

    def _entry(self, parent, label: str, key: str, value: str, *, secret: bool = False) -> ttk.Entry:
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=3)
        tk.Label(row, text=label, bg=CARD, fg=INK, width=14, anchor="w").pack(side="left")
        var = tk.StringVar(value=value)
        self.vars[key] = var
        entry = ttk.Entry(row, textvariable=var, width=34, show="•" if secret else "")
        entry.pack(side="left", fill="x", expand=True)
        return entry

    # 1) 쿠팡 연결
    def _coupang_tab(self, notebook) -> tk.Frame:
        c = self.app.config
        f = self._frame(notebook)

        self._heading(f, "1. 이 PC의 인터넷 주소(IP)")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x")
        self.ip_label = tk.Label(row, text="확인 중…", bg=CARD, fg=INK, font=(FONT, 13, "bold"))
        self.ip_label.pack(side="left")
        ttk.Button(row, text="복사", command=self.copy_ip).pack(side="left", padx=(10, 4))
        ttk.Button(row, text="다시 확인", command=self.refresh_ip).pack(side="left")
        self._note(f, "쿠팡 WING → 판매자정보 → 추가판매정보 → OPEN API 키 발급에서 '자체개발'을 고르고,\n"
                      "IP 주소 칸에 위 주소를 붙여넣으세요.")

        self._heading(f, "2. 쿠팡에서 받은 키")
        self._entry(f, "업체코드", "COUPANG_VENDOR_ID", c.vendor_id)
        self._entry(f, "Access Key", "COUPANG_ACCESS_KEY", c.access_key)
        secret = self._entry(f, "Secret Key", "COUPANG_SECRET_KEY", c.secret_key, secret=True)
        show = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, style="Card.TCheckbutton", text="Secret Key 보이기", variable=show,
                        command=lambda: secret.config(show="" if show.get() else "•")).pack(anchor="w")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=3)
        tk.Label(row, text="키 발급일", bg=CARD, fg=INK, width=14, anchor="w").pack(side="left")
        self.vars["KEY_ISSUED_AT"] = tk.StringVar(value=c.key_issued_at.isoformat() if c.key_issued_at else "")
        ttk.Entry(row, textvariable=self.vars["KEY_ISSUED_AT"], width=14).pack(side="left")
        ttk.Button(row, text="오늘", command=lambda: self.vars["KEY_ISSUED_AT"].set(date.today().isoformat())).pack(
            side="left", padx=6)
        self.expiry_label = self._note(f, self._expiry_text())

        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(8, 2))
        ttk.Button(row, text="저장하고 연결 테스트", style="Big.TButton", command=self.save_and_test).pack(side="left")
        self.test_label = self._note(f, "")

        self._heading(f, "3. 실제 쿠팡 데이터로 바꾸기")
        self.mode_label = self._note(f, self._mode_text())
        self.switch_btn = ttk.Button(f, text="실제 쿠팡 데이터로 바꾸기", command=self.switch_to_live)
        self.switch_btn.pack(anchor="w")
        self._update_switch()
        return f

    def _expiry_text(self) -> str:
        c = self.app.config
        if not c.key_issued_at:
            return "키 발급일을 넣으면 만료 14일 전에 알려 드려요. (쿠팡 키는 180일마다 새로 받아야 해요)"
        from datetime import timedelta
        expires = c.key_issued_at + timedelta(days=KEY_LIFETIME_DAYS)
        left = (expires - date.today()).days
        return f"만료일 {expires:%Y년 %m월 %d일} (D-{left})" if left >= 0 else f"만료됐어요 ({expires:%Y-%m-%d})"

    def _mode_text(self) -> str:
        if self.app.config.mode == "mock":
            return "지금은 연습용 가짜 데이터예요. 연결 테스트가 성공하면 아래 버튼을 누를 수 있어요."
        if not self.app.config.has_coupang_keys:
            return "실제 쿠팡 모드예요. 위에 키를 넣고 [저장하고 연결 테스트]를 눌러 주세요."
        return "실제 쿠팡 데이터를 가져오고 있어요."

    def _update_switch(self) -> None:
        enabled = self.app.config.mode == "mock" and self.app.coupang_ok
        self.switch_btn.state(["!disabled"] if enabled else ["disabled"])

    def refresh_ip(self) -> None:
        self.ip_label.config(text="확인 중…")
        self.app.run_in_background(current_public_ip, lambda ip: self.ip_label.config(
            text=ip if isinstance(ip, str) and ip else "확인 실패 (인터넷 연결 확인)"))

    def copy_ip(self) -> None:
        ip = self.ip_label.cget("text")
        if ip and ip[0].isdigit():
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(ip)
            self.test_label.config(text=f"IP {ip} 를 복사했어요. WING에 붙여넣기(Ctrl+V) 하세요.", fg=SOFT)

    def _save(self, keys: list[str]) -> None:
        values = {k: str(self.vars[k].get()) for k in keys}
        if "KEY_ISSUED_AT" in values and values["KEY_ISSUED_AT"]:
            try:
                date.fromisoformat(values["KEY_ISSUED_AT"])
            except ValueError:
                raise ValueError("키 발급일은 2026-11-26 처럼 넣어 주세요.")
        update_env(paths.env_path(), values)
        self.app.reload_config()

    def save_and_test(self) -> None:
        try:
            self._save(["COUPANG_VENDOR_ID", "COUPANG_ACCESS_KEY", "COUPANG_SECRET_KEY", "KEY_ISSUED_AT"])
        except ValueError as exc:
            self.test_label.config(text=str(exc), fg=COLORS["red"])
            return
        self.expiry_label.config(text=self._expiry_text())
        self.test_label.config(text="쿠팡에 연결해 보는 중…", fg=SOFT)
        config = self.app.config

        def done(result):
            ok, message = result if isinstance(result, tuple) else (False, str(result))
            self.app.coupang_ok = ok
            self.test_label.config(text=message, fg=COLORS["green"] if ok else COLORS["red"])
            self.mode_label.config(text=self._mode_text())
            ip = self.ip_label.cget("text")
            if ok and ip and ip[0].isdigit():
                extra = {"REGISTERED_IP": ip}
                if not config.key_issued_at:
                    extra["KEY_ISSUED_AT"] = date.today().isoformat()
                    self.vars["KEY_ISSUED_AT"].set(extra["KEY_ISSUED_AT"])
                update_env(paths.env_path(), extra)
                self.app.reload_config()
                self.expiry_label.config(text=self._expiry_text())
            self._update_switch()

        self.app.run_in_background(lambda: test_coupang(config), done)

    def switch_to_live(self) -> None:
        if not messagebox.askyesno(
                APP_TITLE, "연습용 가짜 데이터를 모두 지우고 실제 쿠팡 데이터로 바꿀까요?\n"
                           "연습하며 입력한 원가·비용도 함께 지워져요. 되돌릴 수 없어요.", parent=self.win):
            return
        config = self.app.config

        def work():
            store = Store(config.db_path)
            try:
                purge_mock(store, supabase(config) if config.supabase_configured else None)
            finally:
                store.close()

        def done(result):
            if isinstance(result, Exception):
                messagebox.showerror(APP_TITLE, f"연습 데이터를 지우지 못했어요.\n({result})", parent=self.win)
                return
            update_env(paths.env_path(), {"LEDGER_MODE": "live"})
            self.app.reload_config()
            self.mode_label.config(text=self._mode_text())
            self._update_switch()
            self.app.last_attempt = None   # 바로 첫 수집
            messagebox.showinfo(APP_TITLE, "실제 쿠팡 데이터로 바꿨어요. 지금 가져오기 시작할게요.", parent=self.win)

        self.app.run_in_background(work, done)

    # 2) 남해운송
    def _namhae_tab(self, notebook) -> tk.Frame:
        config = self.app.config
        frame = self._frame(notebook)
        self._heading(frame, "남해운송 연결")
        self._note(frame, "남해운송 마이페이지의 [남해운송 API연동]에서 키를 복사하세요.")
        self._entry(frame, "로그인 아이디", "NAMHAE_MEMBER_ID", config.namhae_member_id)
        self._entry(frame, "API 키", "NAMHAE_API_KEY", config.namhae_api_key, secret=True)

        self._heading(frame, "가져올 주문번호")
        self._note(frame, "남해운송 주문번호를 한 줄에 하나씩 입력하세요. 쉼표로 구분해 붙여넣어도 돼요.")
        self.namhae_numbers = tk.Text(frame, height=4, width=40, font=(FONT, 10))
        self.namhae_numbers.pack(fill="x", pady=(0, 6))
        self.namhae_numbers.insert("1.0", "\n".join(config.namhae_order_numbers))
        self._note(frame, "조회 테스트는 첫 주문만 확인해요. 실제 쿠팡 모드에서는 등록한 주문도 정해진 간격에 가져와요.")

        row = tk.Frame(frame, bg=CARD)
        row.pack(fill="x", pady=(6, 3))
        self.namhae_buttons = []
        for label, command in (("설정 저장", self.save_namhae),
                               ("첫 주문 조회 테스트", self.test_namhae),
                               ("등록 주문 가져오기", self.sync_namhae)):
            button = ttk.Button(row, text=label, command=command)
            button.pack(side="left", padx=(0, 6))
            self.namhae_buttons.append(button)
        with closing(Store(config.db_path)) as store:
            last_result = store.get_state("last_namhae_result")
        self.namhae_feedback = self._note(frame, last_result or "")
        return frame

    def save_namhae(self) -> Config | None:
        numbers = split_order_numbers(self.namhae_numbers.get("1.0", "end"))
        values = {k: str(self.vars[k].get()) for k in ("NAMHAE_MEMBER_ID", "NAMHAE_API_KEY")}
        try:
            values["NAMHAE_ORDER_NUMBERS"] = ",".join(validate_order_number(n) for n in numbers)
            update_env(paths.env_path(), values)
        except NamhaeError as exc:
            self.namhae_feedback.config(text=str(exc), fg=COLORS["red"])
            return None
        except OSError:
            self.namhae_feedback.config(text="남해운송 설정을 저장하지 못했어요.", fg=COLORS["red"])
            return None
        self.app.reload_config()
        self.namhae_feedback.config(text="남해운송 설정을 저장했어요.", fg=COLORS["green"])
        return self.app.config

    def test_namhae(self) -> None:
        numbers = split_order_numbers(self.namhae_numbers.get("1.0", "end"))
        if not numbers:
            self._namhae_done((False, "조회할 남해운송 주문번호를 입력해 주세요."))
            return
        member_id = str(self.vars["NAMHAE_MEMBER_ID"].get()).strip()
        api_key = str(self.vars["NAMHAE_API_KEY"].get()).strip()

        def work():
            return NamhaeClient(member_id, api_key).fetch_order(numbers[0])

        self._run_namhae(work, "첫 주문을 조회하는 중…")

    def sync_namhae(self) -> None:
        config = self.save_namhae()
        if config is None:
            return

        def work():
            with RunLock(self.app.home / "ledger.lock"):
                with closing(Store(config.db_path)) as store:
                    return collect_namhae(config, store)

        self._run_namhae(work, "등록한 주문을 가져오는 중…")

    def _run_namhae(self, work, message: str) -> None:
        for button in self.namhae_buttons:
            button.state(["disabled"])
        self.namhae_feedback.config(text=message, fg=SOFT)
        self.app.run_in_background(work, self._namhae_done)

    def _namhae_done(self, result) -> None:
        if not self.win.winfo_exists():
            return
        for button in self.namhae_buttons:
            button.state(["!disabled"])
        if isinstance(result, NamhaeOrder):
            text = f"첫 주문 조회 성공 · 상품 {len(result.items)}개"
            if result.order_status:
                text += f" · {result.order_status}"
            text += f" · 배송비 {result.shipping_amount:,}원" if result.shipping_amount is not None else " · 배송비 미확정"
            ok = True
        elif isinstance(result, tuple):
            ok, text = result
        elif isinstance(result, (NamhaeError, AlreadyRunning)):
            ok, text = False, str(result)
        else:
            ok, text = False, "남해운송 주문을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요."
        self.namhae_feedback.config(text=text, fg=COLORS["green"] if ok else COLORS["red"])

    # 3) 일반
    def _general_tab(self, notebook) -> tk.Frame:
        c = self.app.config
        f = self._frame(notebook)
        self._heading(f, "켜기")
        self.autostart = tk.BooleanVar(value=autostart_enabled() if sys.platform == "win32" else True)
        ttk.Checkbutton(f, style="Card.TCheckbutton", text="PC를 켜면 자동으로 실행", variable=self.autostart).pack(anchor="w")
        ttk.Button(f, text="바탕화면에 바로가기 만들기", command=self.make_shortcut).pack(anchor="w", pady=(6, 0))

        self._heading(f, "가져오는 간격")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x")
        self.vars["COLLECT_EVERY_MINUTES"] = tk.StringVar(value=str(c.collect_every_minutes))
        ttk.Combobox(row, textvariable=self.vars["COLLECT_EVERY_MINUTES"], values=["30", "60", "120"],
                     width=6, state="readonly").pack(side="left")
        tk.Label(row, text="분마다", bg=CARD, fg=INK).pack(side="left", padx=6)

        self._heading(f, "안내에 쓸 정보")
        self._entry(f, "개발자 이름(선택)", "HELPER_NAME", c.helper_name)
        self._note(f, "문제가 생기면 '○○에게 보내 주세요'처럼 이 이름으로 안내해요. 비워 두면 '개발자'라고 나와요.")
        self._entry(f, "장부 주소", "LEDGER_WEB_URL", c.web_url)
        self._note(f, "[장부 열기]를 누르면 열리는 주소예요. 예: https://coupang-ledger.○○○.workers.dev")

        ttk.Button(f, text="저장", style="Big.TButton", command=self.save_general).pack(anchor="w", pady=(10, 0))
        self.general_label = self._note(f, "")
        return f

    def save_general(self) -> None:
        self._save(["COLLECT_EVERY_MINUTES", "HELPER_NAME", "LEDGER_WEB_URL"])
        set_autostart(self.autostart.get(), paths.launch_command() + ["--minimized"])
        self.general_label.config(text="저장했어요.", fg=COLORS["green"])

    def make_shortcut(self) -> None:
        ok = create_desktop_shortcut(paths.launch_command(), paths.app_home())
        self.general_label.config(text="바탕화면에 '쿠팡 장부 수집기'를 만들었어요." if ok else
                                  "바로가기를 만들지 못했어요.", fg=COLORS["green"] if ok else COLORS["red"])

    # 4) 서버 연결
    def _advanced_tab(self, notebook) -> tk.Frame:
        c = self.app.config
        f = self._frame(notebook)
        self._note(f, "설명서 2편을 보고 처음에 한 번만 넣으면 돼요. 잘 모르면 바꾸지 마세요.", COLORS["red"])
        self._heading(f, "장부 서버(Supabase)")
        self._entry(f, "주소", "SUPABASE_URL", c.supabase_url)
        self._entry(f, "Secret key", "SUPABASE_SECRET_KEY", c.supabase_secret_key, secret=True)
        ttk.Button(f, text="저장하고 연결 확인", command=self.save_supabase).pack(anchor="w", pady=(6, 0))
        self.supabase_label = self._note(f, "")

        self._heading(f, "쿠팡 응답 확인")
        self._note(f, "쿠팡 응답이 예상과 다르면 그 부분만 건너뛰고 진단 파일을 자동으로 남겨요. "
                      "직접 만들어 보고 싶을 때만 누르세요.")
        row = tk.Frame(f, bg=CARD)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="진단 파일 만들기", command=self.make_diagnostics).pack(side="left")
        ttk.Button(row, text="데이터 폴더 열기", command=lambda: self.open_folder(paths.app_home())).pack(
            side="left", padx=6)
        self.adv_label = self._note(f, "")
        return f

    def save_supabase(self) -> None:
        self._save(["SUPABASE_URL", "SUPABASE_SECRET_KEY"])
        if not self.app.config.supabase_configured:
            self.supabase_label.config(text="주소와 Secret key를 모두 넣어 주세요.", fg=COLORS["red"])
            return
        self.supabase_label.config(text="연결해 보는 중…", fg=SOFT)
        config = self.app.config
        self.app.run_in_background(
            lambda: test_supabase(supabase(config)),
            lambda r: self.supabase_label.config(
                text=r[1] if isinstance(r, tuple) else str(r),
                fg=COLORS["green"] if isinstance(r, tuple) and r[0] else COLORS["red"]))

    def make_diagnostics(self) -> None:
        from .coupang_client import CoupangClient
        from .diagnose import run_diagnose
        config = self.app.config
        out = paths.app_home() / "diagnostics"
        self.adv_label.config(text="쿠팡 응답 구조를 저장하는 중…", fg=SOFT)

        def work():
            client = CoupangClient(config.vendor_id, config.access_key, config.secret_key)
            return run_diagnose(client, date.today(), out)

        def done(result):
            if isinstance(result, Exception):
                self.adv_label.config(text=f"만들지 못했어요: {result}", fg=COLORS["red"])
                return
            self.adv_label.config(text="저장했어요. 구매자 정보는 지워져 있어요. 열린 폴더의 파일을 보내 주세요.",
                                  fg=COLORS["green"])
            self.open_folder(out)

        self.app.run_in_background(work, done)

    @staticmethod
    def open_folder(path) -> None:
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            print(f"폴더: {path}")


def center(win: tk.Toplevel) -> None:
    """창을 화면 가운데에 띄운다(구석에 숨어 안 보이는 일이 없게)."""
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    x = max(0, (win.winfo_screenwidth() - w) // 2)
    y = max(0, (win.winfo_screenheight() - h) // 3)
    win.geometry(f"+{x}+{y}")


def _dpi_aware() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if signal_running_instance():
        return 0
    redirect_output_to_log(paths.log_path())
    _dpi_aware()
    app = LedgerApp(minimized="--minimized" in args, use_tray="--no-tray" not in args)
    first_run = paths.is_frozen() and not paths.env_path().with_name(".installed").exists()
    if "--first-run" in args or first_run:
        # exe 처음 실행: 자동 실행 켜고 바탕화면 바로가기를 만든다(개발 PC에서 .pyw 로 켤 때는 안 함)
        set_autostart(True, paths.launch_command() + ["--minimized"])
        create_desktop_shortcut(paths.launch_command(), paths.app_home())
        paths.env_path().with_name(".installed").write_text(now_kst().isoformat(), encoding="utf-8")
    try:
        app.run()
    finally:
        if app.tray is not None:
            try:
                app.tray.stop()
            except Exception:
                pass
        sys.stdout.flush()
        os._exit(0)   # 트레이 쪽 스레드가 남아 프로세스가 안 끝나는 일을 막는다
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
