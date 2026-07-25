"""
gui.py - IFVG + PO3 자동매매 봇 GUI
=====================================
[고친 점 / 새로 추가한 점]
1. (신규 기능) "워치리스트 불러오기" 버튼 -> Alpaca 계좌의 워치리스트 종목을
   전부 가져와서 자동으로 매매 대상 목록에 채워줍니다. 워치리스트 이름을
   직접 입력하면 그 워치리스트를, 비워두면 첫 번째 워치리스트를 씁니다.
2. (버그 수정) 예전 코드는 시작/정지를 반복하면 로그 핸들러가 계속 새로
   붙을 위험이 있었고, 정지 로직이 `threading.Event().wait(1)`처럼 매번
   새 Event를 만들어 즉시 멈추지 못하는 비효율이 있었습니다.
   -> 핸들러는 한 번만 부착, 정지는 threading.Event 하나를 공유해서
      즉시 반응하도록 수정했습니다.
3. (버그 수정) 예전 코드는 SYMBOL 전역변수 하나만 있어서 종목을 하나만
   다룰 수 있었습니다. 이제 종목 리스트(여러 개)를 다루도록 화면을 바꿨습니다.
4. 입력값 검증(Settings.validate)을 GUI에서 실행해서, 시작 전에 문제를
   바로 알려줍니다.
5. API 키는 여전히 화면에서만 입력받고 코드에 저장하지 않습니다.
6. (신규) "나스닥 대형주 + 지수 ETF 불러오기" 버튼 -> symbol_universe.py의
   큐레이션된 대형주/ETF 후보군을 Alpaca에서 실제로 거래 가능한지 검증한 뒤
   종목 목록에 채워줍니다. 워치리스트 없이도 바로 유동성 높은 종목들로
   자동매매를 시작할 수 있습니다.
7. (신규) 상위 차트(HTF) 추세 필터 체크박스/드롭다운 -> 켜두면 1시간/4시간/
   일봉 중 고른 타임프레임의 추세와 같은 방향의 신호만 진입을 허용합니다.
8. (신규) "비트코인 불러오기" 버튼 -> BTC/USD(비트코인)만 종목 목록에
   추가합니다. 비트코인은 킬존 시간외(24시간)에도 거래 가능합니다.
9. (신규) 수량(qty)을 float로 변경 -> 암호화폐는 소수 단위 거래 가능.
10. (신규) 화면 오른쪽에 "계좌 잔고"와 "보유 포지션" 패널을 추가했습니다.
    - 계좌 잔고: 현금 / 포트폴리오 가치 / 매수여력을 USD와 참고용 CAD로 함께 표시
    - 보유 포지션 테이블: 종목, 방향(매수/매도), 수량, 평균 매수가, 현재가,
      평가손익(USD/CAD/%)을 한눈에 볼 수 있습니다.
    - 봇 실행 중에는 체크 주기와 별개로 일정 주기(15초)마다 자동 새로고침되고,
      "잔고/포지션 새로고침" 버튼으로 수동 새로고침도 가능합니다.
    - CAD 환율은 fx_rate.py에서 무료 공개 API로 가져오며(참고용), 조회에
      실패해도 봇 동작에는 영향이 없고 USD만 표시됩니다.
"""
import threading
import queue
import logging
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from typing import Optional

from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from config import Settings, BTC_SYMBOL
from alpaca_client import AlpacaClients
from trader_engine import TraderEngine
import symbol_universe
import fx_rate


class QueueLogHandler(logging.Handler):
    """로그를 GUI 텍스트창으로 보내기 위한 핸들러"""
    def __init__(self, log_queue: queue.Queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        self.log_queue.put(self.format(record))


class TraderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("IFVG + PO3 자동매매 봇 (Alpaca Paper Trading)")
        self.root.geometry("1180x680")

        self.running = False
        self.worker_thread = None
        self.stop_event = threading.Event()
        self.log_queue = queue.Queue()
        self.clients: Optional[AlpacaClients] = None
        self.log = logging.getLogger("ifvg_po3")
        self.log.setLevel(logging.INFO)

        self._build_widgets()
        self._attach_log_handler()  # 딱 한 번만 부착
        self.root.after(200, self._drain_log_queue)
        self.root.after(1000, self._auto_refresh_account_panel)  # 잔고/포지션 자동 새로고침 시작
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------
    # 화면 구성
    # ---------------------------------------------------
    def _build_widgets(self):
        pad = {"padx": 8, "pady": 4}

        # 전체를 좌(설정+로그) / 우(잔고+포지션) 두 영역으로 나눕니다.
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)

        left = ttk.Frame(outer)
        left.pack(side="left", fill="both", expand=True)

        right = ttk.Frame(outer, width=380)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)  # 오른쪽 패널 폭 고정

        self._build_left_panel(left, pad)
        self._build_right_panel(right, pad)

    def _build_left_panel(self, parent, pad):
        r = 0  # 행 번호 카운터

        frm = ttk.Frame(parent)
        frm.pack(fill="x", **pad)

        ttk.Label(frm, text="API Key").grid(row=r, column=0, sticky="w")
        self.api_key_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.api_key_var, width=45, show="*").grid(row=r, column=1, sticky="w", columnspan=2)
        r += 1

        ttk.Label(frm, text="Secret Key").grid(row=r, column=0, sticky="w")
        self.secret_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.secret_var, width=45, show="*").grid(row=r, column=1, sticky="w", columnspan=2)
        r += 1

        ttk.Label(frm, text="종목 소스").grid(row=r, column=0, sticky="w")
        src_frm = ttk.Frame(frm)
        src_frm.grid(row=r, column=1, sticky="w", columnspan=2)
        ttk.Button(src_frm, text="나스닥 대형주 + 지수 ETF 불러오기", command=self.load_default_universe).pack(side="left", padx=(0, 4))
        ttk.Button(src_frm, text="워치리스트 불러오기", command=self.load_watchlist).pack(side="left", padx=(0, 4))
        ttk.Button(src_frm, text="비트코인 불러오기", command=self.load_bitcoin).pack(side="left")
        r += 1

        ttk.Label(frm, text="워치리스트 이름 (비워두면 첫 번째 사용)").grid(row=r, column=0, sticky="w")
        self.watchlist_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.watchlist_var, width=25).grid(row=r, column=1, sticky="w")
        r += 1

        ttk.Label(frm, text="종목 목록 (쉼표로 구분, 직접 수정 가능)").grid(row=r, column=0, sticky="nw")
        self.symbols_text = tk.Text(frm, width=45, height=4)
        self.symbols_text.grid(row=r, column=1, sticky="w", columnspan=2)
        r += 1

        ttk.Label(frm, text="최소 손익비 (RR)").grid(row=r, column=0, sticky="w")
        self.rr_var = tk.StringVar(value="1.5")
        ttk.Entry(frm, textvariable=self.rr_var, width=15).grid(row=r, column=1, sticky="w")
        r += 1

        ttk.Label(frm, text="1회 진입 수량 (소수 가능)").grid(row=r, column=0, sticky="w")
        self.qty_var = tk.StringVar(value="1")
        ttk.Entry(frm, textvariable=self.qty_var, width=15).grid(row=r, column=1, sticky="w")
        r += 1

        ttk.Label(frm, text="동시 보유 최대 종목 수").grid(row=r, column=0, sticky="w")
        self.max_pos_var = tk.StringVar(value="5")
        ttk.Entry(frm, textvariable=self.max_pos_var, width=15).grid(row=r, column=1, sticky="w")
        r += 1

        ttk.Label(frm, text="체크 주기(초)").grid(row=r, column=0, sticky="w")
        self.interval_var = tk.StringVar(value="60")
        ttk.Entry(frm, textvariable=self.interval_var, width=15).grid(row=r, column=1, sticky="w")
        r += 1

        self.htf_filter_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frm, text="상위 차트(HTF) 추세와 같은 방향일 때만 진입",
            variable=self.htf_filter_var,
        ).grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1

        ttk.Label(frm, text="상위 차트(HTF) 기준").grid(row=r, column=0, sticky="w")
        self.htf_choice_var = tk.StringVar(value="1시간봉")
        ttk.Combobox(
            frm, textvariable=self.htf_choice_var, width=13, state="readonly",
            values=["1시간봉", "4시간봉", "일봉(Day)"],
        ).grid(row=r, column=1, sticky="w")
        r += 1

        btn_frm = ttk.Frame(parent)
        btn_frm.pack(fill="x", **pad)

        self.start_btn = ttk.Button(btn_frm, text="▶ 시작", command=self.start)
        self.start_btn.pack(side="left", padx=4)

        self.stop_btn = ttk.Button(btn_frm, text="■ 정지", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)

        self.status_var = tk.StringVar(value="상태: 대기 중")
        ttk.Label(parent, textvariable=self.status_var, foreground="blue").pack(anchor="w", padx=8)

        ttk.Label(parent, text="실행 로그").pack(anchor="w", padx=8, pady=(8, 0))
        self.log_box = scrolledtext.ScrolledText(parent, height=22, state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True, padx=8, pady=4)

    # ---------------------------------------------------
    # 오른쪽 패널: 계좌 잔고 + 보유 포지션 테이블
    # ---------------------------------------------------
    def _build_right_panel(self, parent, pad):
        # ----- 계좌 잔고 -----
        balance_box = ttk.LabelFrame(parent, text="계좌 잔고")
        balance_box.pack(fill="x", padx=8, pady=(8, 4))

        self.balance_labels = {}
        rows = [
            ("cash", "현금"),
            ("portfolio_value", "포트폴리오 가치"),
            ("buying_power", "매수여력"),
            ("day_pl", "당일 손익"),
        ]
        for i, (key, label) in enumerate(rows):
            ttk.Label(balance_box, text=label, width=12).grid(row=i, column=0, sticky="w", padx=4, pady=2)
            var = tk.StringVar(value="-")
            ttk.Label(balance_box, textvariable=var, foreground="#1a1a1a").grid(row=i, column=1, sticky="w", padx=4, pady=2)
            self.balance_labels[key] = var

        self.fx_status_var = tk.StringVar(value="환율: 조회 전")
        ttk.Label(balance_box, textvariable=self.fx_status_var, foreground="gray").grid(
            row=len(rows), column=0, columnspan=2, sticky="w", padx=4, pady=(4, 2)
        )

        ttk.Button(balance_box, text="잔고/포지션 새로고침", command=self._manual_refresh_account_panel).grid(
            row=len(rows) + 1, column=0, columnspan=2, sticky="we", padx=4, pady=(2, 6)
        )

        # ----- 보유 포지션 테이블 -----
        pos_box = ttk.LabelFrame(parent, text="보유 포지션")
        pos_box.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        columns = ("symbol", "side", "qty", "avg_entry", "current", "pl_usd", "pl_cad", "pl_pct")
        headers = {
            "symbol": "종목", "side": "방향", "qty": "수량",
            "avg_entry": "매수가", "current": "현재가",
            "pl_usd": "손익(USD)", "pl_cad": "손익(CAD)", "pl_pct": "손익(%)",
        }
        widths = {
            "symbol": 62, "side": 40, "qty": 55, "avg_entry": 65,
            "current": 65, "pl_usd": 65, "pl_cad": 65, "pl_pct": 55,
        }

        self.positions_tree = ttk.Treeview(pos_box, columns=columns, show="headings", height=14)
        for col in columns:
            self.positions_tree.heading(col, text=headers[col])
            self.positions_tree.column(col, width=widths[col], anchor="e" if col != "symbol" and col != "side" else "center")

        vsb = ttk.Scrollbar(pos_box, orient="vertical", command=self.positions_tree.yview)
        self.positions_tree.configure(yscrollcommand=vsb.set)
        self.positions_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # 손익 색상 표시용 태그
        self.positions_tree.tag_configure("profit", foreground="#0a7d2c")
        self.positions_tree.tag_configure("loss", foreground="#c0392b")

    # ---------------------------------------------------
    # 잔고 / 보유 포지션 새로고침
    # ---------------------------------------------------
    def _get_preview_clients(self) -> Optional[AlpacaClients]:
        """
        봇이 실행 중이면 실행 중인 클라이언트를 그대로 쓰고,
        실행 전이라면 화면에 입력된 키로 임시 클라이언트를 만들어 미리보기로 씁니다.
        키가 없으면 None을 반환합니다.
        """
        if self.clients is not None:
            return self.clients

        api_key = self.api_key_var.get().strip()
        secret = self.secret_var.get().strip()
        if not api_key or not secret:
            return None
        try:
            return AlpacaClients(api_key, secret)
        except Exception:
            return None

    def _auto_refresh_account_panel(self):
        """봇 실행 여부와 무관하게, 키만 있으면 주기적으로 잔고/포지션을 새로고침합니다."""
        self._refresh_account_panel(show_errors=False)
        # 15초마다 자동 새로고침 (매매 체크 주기와는 별개)
        self.root.after(15000, self._auto_refresh_account_panel)

    def _manual_refresh_account_panel(self):
        self._refresh_account_panel(show_errors=True)

    def _refresh_account_panel(self, show_errors: bool):
        clients = self._get_preview_clients()
        if clients is None:
            if show_errors:
                messagebox.showwarning("입력 필요", "API Key와 Secret Key를 먼저 입력해주세요.")
            return

        rate = fx_rate.get_usd_to_cad_rate()
        if rate:
            self.fx_status_var.set(f"환율: 1 USD ≈ {rate:.4f} CAD (참고용)")
        else:
            self.fx_status_var.set("환율: 조회 실패 - USD만 표시")

        try:
            summary = clients.get_account_summary()
        except Exception as e:
            if show_errors:
                messagebox.showerror("조회 실패", f"계좌 정보를 가져오지 못했습니다.\n{e}")
            summary = None

        if summary is None:
            for var in self.balance_labels.values():
                var.set("-")
        else:
            self.balance_labels["cash"].set(self._fmt_money(summary["cash"], rate))
            self.balance_labels["portfolio_value"].set(self._fmt_money(summary["portfolio_value"], rate))
            self.balance_labels["buying_power"].set(self._fmt_money(summary["buying_power"], rate))
            self.balance_labels["day_pl"].set(
                f"{self._fmt_money(summary['day_pl'], rate)}  ({summary['day_pl_pct']:+.2f}%)"
            )

        try:
            positions = clients.get_positions_detailed()
        except Exception as e:
            positions = []
            if show_errors:
                messagebox.showerror("조회 실패", f"보유 포지션을 가져오지 못했습니다.\n{e}")

        self._populate_positions_tree(positions, rate)

    def _populate_positions_tree(self, positions: list, rate: Optional[float]):
        self.positions_tree.delete(*self.positions_tree.get_children())
        for p in positions:
            qty = p["qty"]
            qty_str = f"{qty:.4f}" if (p["is_crypto"] or qty != int(qty)) else f"{int(qty)}"

            avg_entry = p["avg_entry_price"]
            current = p["current_price"]
            pl_usd = p["unrealized_pl"]
            pl_pct = p["unrealized_plpc"]
            pl_cad = pl_usd * rate if (pl_usd is not None and rate) else None

            tag = ""
            if pl_usd is not None:
                tag = "profit" if pl_usd >= 0 else "loss"

            self.positions_tree.insert("", "end", tags=(tag,), values=(
                p["symbol"],
                p["side"],
                qty_str,
                f"${avg_entry:,.2f}" if avg_entry is not None else "-",
                f"${current:,.2f}" if current is not None else "-",
                f"${pl_usd:,.2f}" if pl_usd is not None else "-",
                f"${pl_cad:,.2f}" if pl_cad is not None else "-",
                f"{pl_pct:+.2f}%" if pl_pct is not None else "-",
            ))

    @staticmethod
    def _fmt_money(usd_value: float, rate: Optional[float]) -> str:
        if rate:
            return f"${usd_value:,.2f} USD  (≈ ${usd_value * rate:,.2f} CAD)"
        return f"${usd_value:,.2f} USD"

    def _attach_log_handler(self):
        handler = QueueLogHandler(self.log_queue)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        self.log.addHandler(handler)

    def _drain_log_queue(self):
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.root.after(200, self._drain_log_queue)

    def _get_symbols(self):
        raw = self.symbols_text.get("1.0", "end").strip()
        if not raw:
            return []
        return [s.strip().upper() for s in raw.replace("\n", ",").split(",") if s.strip()]

    def _set_symbols(self, symbols):
        self.symbols_text.delete("1.0", "end")
        self.symbols_text.insert("1.0", ", ".join(symbols))

    # ---------------------------------------------------
    # 나스닥 대형주 + 지수 ETF 불러오기
    # ---------------------------------------------------
    def load_default_universe(self):
        api_key = self.api_key_var.get().strip()
        secret = self.secret_var.get().strip()
        if not api_key or not secret:
            messagebox.showwarning("입력 필요", "API Key와 Secret Key를 먼저 입력해주세요.")
            return

        try:
            clients = AlpacaClients(api_key, secret)
            candidates = symbol_universe.get_default_universe()
            valid_symbols = clients.validate_tradable_symbols(candidates)
            skipped = sorted(set(candidates) - set(valid_symbols))
            if not valid_symbols:
                messagebox.showerror("조회 실패", "Alpaca에서 거래 가능한 종목을 하나도 확인하지 못했습니다.")
                return
            self._set_symbols(valid_symbols)
            self.log.info(
                "나스닥 대형주+ETF %d개 종목을 불러왔습니다 (거래불가/조회제외 %d개: %s)",
                len(valid_symbols), len(skipped), ", ".join(skipped) if skipped else "없음",
            )
        except Exception as e:
            messagebox.showerror("연결 실패", f"Alpaca 연결/종목 검증에 실패했습니다.\n{e}")

    def _htf_timeframe_from_choice(self) -> TimeFrame:
        choice = self.htf_choice_var.get()
        if choice == "4시간봉":
            return TimeFrame(4, TimeFrameUnit.Hour)
        if choice == "일봉(Day)":
            return TimeFrame.Day
        return TimeFrame(1, TimeFrameUnit.Hour)  # 기본: 1시간봉

    # ---------------------------------------------------
    # 워치리스트 불러오기
    # ---------------------------------------------------
    def load_watchlist(self):
        api_key = self.api_key_var.get().strip()
        secret = self.secret_var.get().strip()
        if not api_key or not secret:
            messagebox.showwarning("입력 필요", "API Key와 Secret Key를 먼저 입력해주세요.")
            return

        try:
            clients = AlpacaClients(api_key, secret)
            name = self.watchlist_var.get().strip() or None
            symbols = clients.get_watchlist_symbols(name)
            if not symbols:
                available = clients.list_watchlist_names()
                if available:
                    messagebox.showinfo(
                        "워치리스트 비어있음",
                        f"워치리스트에 종목이 없습니다.\n계좌에 있는 워치리스트: {', '.join(available)}",
                    )
                else:
                    messagebox.showinfo("워치리스트 없음", "Alpaca 계좌에 등록된 워치리스트가 없습니다.\nAlpaca 웹/앱에서 먼저 워치리스트를 만들어주세요.")
                return
            self._set_symbols(symbols)
            self.log.info("워치리스트에서 %d개 종목을 불러왔습니다: %s", len(symbols), ", ".join(symbols))
        except ValueError as e:
            messagebox.showerror("워치리스트 오류", str(e))
        except Exception as e:
            messagebox.showerror("연결 실패", f"Alpaca 연결/워치리스트 조회에 실패했습니다.\n{e}")

    # ---------------------------------------------------
    # 비트코인 불러오기 (암호화폐 전용)
    # ---------------------------------------------------
    def load_bitcoin(self):
        """
        비트코인(BTC/USD)만 종목 목록에 추가합니다.
        비트코인은 킬존 시간외(24시간)에도 거래 가능하며,
        Alpaca의 암호화폐 시장에서 거래됩니다.
        """
        current = self._get_symbols()
        if BTC_SYMBOL in current:
            messagebox.showinfo("비트코인", f"{BTC_SYMBOL}이미 종목 목록에 있습니다.")
            return
        # 기존 종목을 유지하면서 비트코인 추가
        new_symbols = current + [BTC_SYMBOL] if current else [BTC_SYMBOL]
        self._set_symbols(new_symbols)
        self.log.info("비트코인(%s)을 종목 목록에 추가했습니다. (킬존 시간외 24시간 거래 가능)", BTC_SYMBOL)

    # ---------------------------------------------------
    # 시작 / 정지
    # ---------------------------------------------------
    def start(self):
        if self.running:
            return

        api_key = self.api_key_var.get().strip()
        secret = self.secret_var.get().strip()

        settings = Settings(api_key=api_key, api_secret=secret)
        settings.symbols = self._get_symbols()

        try:
            settings.rr_min = float(self.rr_var.get())
            settings.qty = float(self.qty_var.get())  # float로 변경: 암호화폐 소수 단위 지원
            settings.max_concurrent_positions = int(self.max_pos_var.get())
            settings.check_interval_sec = int(self.interval_var.get())
        except ValueError:
            messagebox.showwarning("입력 오류", "손익비/수량/최대종목수/체크주기는 숫자로 입력해주세요.")
            return

        settings.use_htf_filter = self.htf_filter_var.get()
        settings.htf_timeframe = self._htf_timeframe_from_choice()

        error = settings.validate()
        if error:
            messagebox.showwarning("입력 확인", error)
            return

        try:
            self.clients = AlpacaClients(api_key, secret)
            account = self.clients.get_account()
            self.log.info("계좌 연결 성공. 상태: %s / 가상 현금 잔고: $%s", account.status, account.cash)
        except Exception as e:
            messagebox.showerror("연결 실패", f"Alpaca 연결에 실패했습니다.\n키를 다시 확인해주세요.\n\n{e}")
            return

        self.engine = TraderEngine(self.clients, settings)
        self.settings = settings

        self.running = True
        self.stop_event.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.status_var.set(f"상태: 실행 중 ({len(settings.symbols)}개 종목)")

        self.worker_thread = threading.Thread(target=self._run_loop, daemon=True)
        self.worker_thread.start()

    def _run_loop(self):
        self.log.info("=== 봇 시작 (종목 %d개: %s) ===", len(self.settings.symbols), ", ".join(self.settings.symbols))
        while not self.stop_event.is_set():
            try:
                self.engine.run_once()
            except Exception as e:
                self.log.error("에러 발생: %s", e, exc_info=True)
            # 체크 주기 동안 1초 단위로 정지 신호를 확인 (정지 버튼에 즉시 반응)
            self.stop_event.wait(self.settings.check_interval_sec)
        self.log.info("=== 봇 정지됨 ===")
        self.running = False

    def stop(self):
        self.stop_event.set()
        self.running = False
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.status_var.set("상태: 정지 중... (다음 체크 주기에 멈춥니다)")

    def _on_close(self):
        self.stop_event.set()
        self.running = False
        self.root.destroy()


def main():
    root = tk.Tk()
    TraderGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()