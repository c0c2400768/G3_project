"""トップ画面（ホーム）：条件入力（主役）、入力に合わせた目安、ログイン（右上のポップオーバー）、確定して提案へ。

2026-12-18：以前は app.py にあった。app.py はページ一覧を決める入口（st.navigation）になり、中身をここに移した。

確定した条件は st.session_state["conditions"] に保存し、提案ページ（pages/1_提案.py）へ移る。
ログイン状態は st.session_state["user"]（ニックネーム。未ログインは None）。
"""
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="学生の食事判断支援アプリ", page_icon="🍚", layout="wide")

from src import auth, config, db, inputs, ui  # noqa: E402  （set_page_config は最初に呼ぶ必要がある）
from src.data_loader import load_meals  # noqa: E402
from src.sources import sources_markdown  # noqa: E402

ui.apply_theme()

PROPOSAL_PAGE = "pages/1_提案.py"
SEX = {"男性": "male", "女性": "female"}
ACTIVITY = {"低い": "low", "ふつう": "normal", "高い": "high"}
SLOT_NAMES = {"morning": "朝", "lunch": "昼", "dinner": "夜"}
# 食事の種類の選択肢に付けるアイコン（Material Symbols の名前）
MODE_ICON = {"mix": "sync_alt", "eatout": "storefront", "cook": "skillet"}

st.session_state.setdefault("user", None)
prev = st.session_state.get("conditions", {})

# ---------- データ読み込み ----------
try:
    load_meals()
except Exception:
    st.error("食事データ（data/meals.csv）を読み込めませんでした。管理者に連絡してください。")
    st.stop()

db_ok = db.is_available()

# ---------- 右上：ログイン／登録（ポップオーバー） ----------
_, top_right = st.columns([4, 1])
current_user = st.session_state["user"]
# ログイン中ならニックネームとログアウト、未ログインならログイン／新規登録のフォーム（src/auth.py）
with top_right.popover(current_user or "ログイン / 登録", icon=":material/person:", width="stretch"):
    if current_user:
        st.write(f"ログイン中：**{current_user}**")
        st.caption("好き度と自作レシピを保存できます。")
        if st.button("ログアウト", key="logout", width="stretch"):
            st.session_state["user"] = None
            st.rerun()
    else:
        # 2026-12-18：フォームは src/auth.py に移した（ログインが必要な各ページでも同じものを出すため）
        auth.login_form("top")

logged_in = bool(st.session_state["user"])

# ---------- バナー（このアプリで分かること） ----------
# 2026-12-18 変更：以前は「外食のみ 1,170円／最適 763円／節約 約12,000円」という例の数字を出していたが、
# 自分の結果（節約額）に見えて紛らわしいという指摘を受け、使い方の3ステップに置き換えた
# 2026-12-18：手順を箱（カード）で出すと押せそうに見えるため、文字と矢印の流れにした
ui.hero_steps(
    "今日の1日、外食と自炊をどう組む？",
    "予算・準備時間・栄養の条件から、費用がいちばん安い朝・昼・夜の組み合わせを提案します。",
    ["下で条件を入れる", "安い順に5案を見る", "外食だけの場合と比べる"],
)

# ---------- 入力の範囲と刻み ----------
# 2026-12-18 変更（第11回ユーザー評価への対応）
#  - 増減ボタンを「−500 −100［値］+100 +500」の1行に並べ直した（以前は2行で、減らす行と増やす行で
#    大小の並びが逆になっていて使いにくいという指摘が3件）。予算は500円単位でも動かせるようにした。
#  - 予算は直接入力なら10円単位で入れられる（以前は100円単位に丸めていた。「調整の幅が制限されている」への対応）。
#  - 初期の予算を1,500円 → 2,000円にした。男性・ふつう・準備90分では、外食のみで栄養の基準を満たす最小が
#    約1,530円のため、1,500円だと最初の画面で「外食との比較」が出なかった。
BUDGET_MIN, BUDGET_MAX = 500, 5000   # 分析ページの予算の入力範囲（500〜5,000円）と合わせる
BUDGET_STEP = 10                     # 直接入力の丸め
BUDGET_DEFAULT = 2000
BUDGET_BUTTONS = (100, 500)          # 増減ボタンの幅（小・大）
PREP_MIN, PREP_MAX = min(config.PREP_GRID), max(config.PREP_GRID)
PREP_STEP = config.PREP_GRID[1] - config.PREP_GRID[0]  # 15分。分析ページの準備時間スライダー（15分刻み）と合わせる
PREP_BUTTONS = (15, 30)
SEX_ICON = {"男性": "man", "女性": "woman"}
ACT_ICON = {"低い": "event_seat", "ふつう": "directions_walk", "高い": "directions_run"}


# 値は session_state に持つ（ボタンで増減するため）。前回確定した条件があればそれを初期値にする
st.session_state.setdefault("budget_v", inputs.snap(prev.get("budget", BUDGET_DEFAULT), BUDGET_MIN, BUDGET_MAX, BUDGET_STEP))
st.session_state.setdefault("prep_v", inputs.snap(prev.get("max_prep", 90), PREP_MIN, PREP_MAX, PREP_STEP))
# 増減ボタンつきの入力は src/inputs.py の stepper（分析ページと共通）。2026-12-18 にここから移した
stepper = inputs.stepper


# ---------- 条件入力と、入力に合わせた目安 ----------
left, right = st.columns([3, 2], gap="medium")

# 左の列：性別・活動量・食事の種類・予算・準備時間などの条件カード
with left:
    with st.container(border=True, key="cond_card"):
        ui.section("あなたの条件", "sliders")
        sex_default = next((k for k, v in SEX.items() if v == prev.get("sex", "male")), "男性")
        act_default = next((k for k, v in ACTIVITY.items() if v == prev.get("activity", "normal")), "ふつう")
        ui.field_label("性別", "user")
        sex_label = st.segmented_control(
            "性別", list(SEX), default=sex_default, key="sex_sel", label_visibility="collapsed", width="stretch",
            format_func=lambda k: f":material/{SEX_ICON[k]}: {k}",
        ) or sex_default
        ui.field_label(
            "身体活動レベル", "activity",
            help="低い：座位中心／ふつう：通学・軽い運動／高い：立ち仕事や運動習慣が多い（食事摂取基準の区分）",
        )
        act_label = st.segmented_control(
            "身体活動レベル", list(ACTIVITY), default=act_default, key="act_sel", label_visibility="collapsed", width="stretch",
            format_func=lambda k: f":material/{ACT_ICON[k]}: {k}",
        ) or act_default
        # ---- 2026-11-27 追加：食事の種類・朝食なし・栄養を目安にする ----
        # 食事の種類（組み合わせ／外食のみ／自炊のみ）。前回確定した値を初期値にする
        ui.field_label("食事の種類", "utensils",
                       help="組み合わせ：外食と自炊から安い組み合わせを選ぶ／外食のみ・自炊のみ：その日の事情に合わせて限定する")
        meal_mode = st.segmented_control(
            "食事の種類", list(config.MEAL_MODES), default=prev.get("meal_mode", "mix"), key="mode_sel",
            label_visibility="collapsed", width="stretch",
            format_func=lambda k: f":material/{MODE_ICON[k]}: {config.MEAL_MODES[k]}",
        ) or "mix"  # 選択を外された（None）ときは「組み合わせ」に戻す
        # 朝食を食べない人向け。オンにすると昼・夜の2食で1日分を計算する
        skip_breakfast = st.toggle("朝食を食べない（昼・夜の2食で1日分をとる）", value=prev.get("skip_breakfast", False),
                                   key="skip_bf")
        # 2026-12-18 追加：補食（おにぎり・ゆで卵など）を1品足してよいか。必要なとき（栄養や費用で得なとき）だけ選ばれる
        use_snack = st.toggle(
            "補食を1品足してよい（手作りおにぎり・ゆで卵など）", value=prev.get("use_snack", True), key="use_snack",
            help="3食だけでは栄養が足りない・高くつくときに、補食を1品足した案も探します。"
                 "必要なときだけ選ばれます。価格は家で用意した場合（自炊）なので、外食のみのときは使いません。",
        )
        # 朝食なしなどで解が出ないときの逃げ道。栄養の不足を費用に換算して並び順に反映する（ソフト制約）
        ignore_nutrition = st.toggle(
            "栄養は目安にする（不足は費用に換算）", value=prev.get("ignore_nutrition", False), key="ignore_nut",
            help="栄養の基準を「必ず満たす条件」から外します。エネルギー・たんぱく質の不足分を"
                 f"{config.SHORTFALL_YEN_PER_KCAL}円/kcal で費用に換算して上乗せし、量が少なすぎる案が上位に来ないようにします。"
                 "朝食なしなどで案が出ないときに使います。",
        )
        budget = stepper("budget_v", "1日の予算", "wallet", BUDGET_MIN, BUDGET_MAX, BUDGET_STEP, BUDGET_BUTTONS, unit="円",
                         help=f"{BUDGET_MIN:,}〜{BUDGET_MAX:,}円。数字をクリックすると直接入力できます（10円単位）。")
        max_prep = stepper("prep_v", "1日の準備時間の上限", "clock", PREP_MIN, PREP_MAX, PREP_STEP, PREP_BUTTONS, unit="分",
                           help="自炊の買い物・調理・片付けと、外食の移動・待ち時間を合わせた1日の合計の上限")
        with st.expander("詳細設定（好み・自作レシピ）", icon=":material/settings:"):
            # 2026-12-18：以前は 0〜200 の数値のスライダーで、数値の意味が分かりにくかったため3段階にした
            _lam_prev = prev.get("lam", 0)
            _lam_default = min(config.LIKE_LEVELS, key=lambda k: abs(config.LIKE_LEVELS[k] - _lam_prev))
            lam_label = st.segmented_control(
                "好みの反映", list(config.LIKE_LEVELS), default=_lam_default, key="lam_sel",
                disabled=not logged_in, width="stretch",
                help="好み登録ページで付けた好き度を、どれくらい献立選びに反映するか（ログイン時のみ）。"
                     "「好みを重視」にすると、少し高くても好きな料理を選びます。",
            ) or _lam_default
            lam = config.LIKE_LEVELS[lam_label]
            # 2026-11-27 追加：提案ページの「この案にする」で記録した料理を、直近の日数ぶん候補から外す
            avoid_recent = st.checkbox(
                f"直近{config.RECENT_DAYS}日に選んだ料理を候補から外す", value=prev.get("avoid_recent", False),
                disabled=not logged_in,
                help="提案ページの「この案にする」で記録した料理を、昨日・一昨日の分だけ外します（ログイン時のみ）。",
            )
            use_own = st.checkbox("自分の自作レシピを候補に含める", value=prev.get("use_own", False), disabled=not logged_in)
            use_public = st.checkbox(
                "他の人が公開した自作レシピも候補に含める", value=prev.get("use_public", False), disabled=not db_ok,
                help="栄養はAIの概算を含みます。提案結果には作成者のニックネームが表示されます。",
            )
            if not logged_in:
                st.caption("好みと自分の自作レシピは、右上からログインすると使えます。")

# 右の列：入力に合わせて変わる目安（目標エネルギー・朝昼夜の配分・1日の予算）
with right:
    kcal = config.KCAL_TABLE[SEX[sex_label]][ACTIVITY[act_label]]
    ui.preview_card(
        kcal,
        # 朝・昼・夜の目安kcal。朝食なしなら朝は0で、昼・夜に配分し直した値を出す
        [(SLOT_NAMES[s] + ("（なし）" if skip_breakfast and s == "morning" else ""), round(kcal * r))
         for s, r in (config.SLOT_RATIO_NO_BREAKFAST if skip_breakfast else config.SLOT_RATIO).items()],
        # 2026-12-18：以前は予算を3等分した「1食あたりの予算」を出していたが、最適化は1日の合計で予算を見ており
        # 1食ごとの上限はないため、1日の予算として出す
        int(budget),
        "予算は朝・昼・夜の合計で見ます（1食ごとの上限はありません）。準備時間が短いほど自炊が選べず、費用が上がります。"
        "目標エネルギーは食事摂取基準（2025年版）の推定エネルギー必要量です。",
        rich=True,
        budget_label="1日の予算（" + ("2食" if skip_breakfast else "3食") + "の合計）",
    )

submitted = st.button("確定して提案する", type="primary", icon=":material/auto_awesome:", width="stretch", key="confirm")

# ---------- 確定処理 ----------
if submitted:
    user = st.session_state["user"]
    st.session_state["conditions"] = {
        "sex": SEX[sex_label],
        "activity": ACTIVITY[act_label],
        "budget": int(budget),
        "max_prep": int(max_prep),
        "lam": int(lam) if user else 0,
        "use_own": bool(use_own) if user else False,
        "use_public": bool(use_public) and db_ok,
        "nickname": user,
        # 以下は 2026-11-27 追加。提案ページ（pages/1_提案.py）で読む
        "meal_mode": meal_mode,
        "skip_breakfast": bool(skip_breakfast),
        "ignore_nutrition": bool(ignore_nutrition),
        "use_snack": bool(use_snack),  # 2026-12-18 追加：補食を1品足してよいか
        "avoid_recent": bool(avoid_recent) if user else False,  # 記録はログイン中だけなので、未ログインでは使わない
    }
    if Path(__file__).resolve().parent.joinpath(PROPOSAL_PAGE).exists():
        st.switch_page(PROPOSAL_PAGE)
    else:
        st.success("条件を保存しました。（提案ページは未作成のため、ここで止まります）")

# ---------- このアプリでできること ----------
st.markdown("")
# このアプリでできること（説明の一覧。押せるボタンではない）
ui.feature_cards([
    ("list", "上位5案を比べる", "好みも反映できる"),
    ("heart", "栄養の充足度", "基準に対する割合"),
    ("trend", "時間と食費の関係", "何分あれば安くなるか"),
])

# データの出典と仮定値（全ページ共通の文章。src/sources.py）
with st.expander("出典と仮定値"):
    st.markdown(sources_markdown())
