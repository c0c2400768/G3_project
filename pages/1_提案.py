"""一日の提案：トップで確定した条件で最適化を実行し、結果・栄養の充足度・上位5案を表示する。"""
import json
import math
import re
from urllib.parse import quote
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="一日の提案", page_icon="🍚", layout="wide")

from src import config, db, optimize as opt, ui, user_recipes as ur, preferences  # noqa: E402
from src.sources import ESTIMATED_EATOUT_NOTE, sources_markdown  # noqa: E402
from src.data_loader import load_meals, load_recipe_search, load_recipe_steps, load_recipes, load_snacks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# 栄養の列名 → 画面に出す単位
UNIT = {"kcal": "kcal", "protein_g": "g", "fat_g": "g", "carb_g": "g", "fiber_g": "g", "salt_g": "g",
        "calcium_mg": "mg", "iron_mg": "mg", "vitamin_c_mg": "mg"}
STATUS_COLOR = {"充足": "#1baf7a", "不足": "#eb6834", "超過": "#e34948"}

ui.apply_theme()
ui.larger_text()
SUBTITLE = "トップで確定した条件から、費用が最小の1日の食事を提案します。"

cond = st.session_state.get("conditions")
# トップで条件を確定していなければ、ここで止める
if not cond:
    # 例外対応：条件を入力せずにこのページを開いた場合
    ui.page_header("一日の提案", SUBTITLE)
    st.warning("条件が入力されていません。トップで条件を入力して確定してください。")
    st.page_link("home.py", label="トップへ戻る")
    st.stop()

kcal_target = config.KCAL_TABLE[cond["sex"]][cond["activity"]]
target = opt.build_nutrition_target(kcal_target, config.ENERGY_RATIO, config.KCAL_PER_G, config.KCAL_TOL)
SEX_JA = {"male": "男性", "female": "女性"}
ACT_JA = {"low": "低い", "normal": "ふつう", "high": "高い"}
# 上のバナー：今回の条件（性別・活動量・目標エネルギー・予算・準備時間）
ui.hero_stats("一日の提案", SUBTITLE, [
    ("あなた", f"{SEX_JA[cond['sex']]}・活動量{ACT_JA[cond['activity']]}", False),
    ("目標エネルギー", f"{kcal_target:,} kcal", True),
    ("予算", f"{cond['budget']:,}円", False),
    ("準備時間の上限", f"{cond['max_prep']}分", False),
])
# ---------- トップで選んだ追加の条件（2026-11-27 追加） ----------
# 古い形の条件（キーがない）でも動くよう、get の既定値で従来どおりの動きにする
mode = cond.get("meal_mode", "mix")                              # 食事の種類 mix / eatout / cook
skip_breakfast = bool(cond.get("skip_breakfast", False))         # 朝食なし
avoid_recent = bool(cond.get("avoid_recent", False))             # 直近の献立を除外
ignore_nutrition = bool(cond.get("ignore_nutrition", False))     # 栄養は目安にする（ソフト制約）
# 補食（2026-12-18 追加）：3食に1品だけ足せる小さな食事。外食のみモードでは使わない（家で用意するものなので）
use_snack = bool(cond.get("use_snack", True)) and mode != "eatout"
# 最適化に渡す栄養の条件。「目安」のときは範囲を (None, None)＝制限なしにする。
# 列名は残すので、案の栄養の合計はこれまでどおり計算・表示できる。
# 表示（栄養の充足度）には元の target を使い、基準との差をそのまま見せる
opt_target = {k: (None, None) for k in target} if ignore_nutrition else target
# 朝・昼・夜の枠の kcal の幅。「目安」のときは幅を外し、量に関係なくどの枠にも入れる
slot_tol = config.SLOT_TOL_RELAXED if ignore_nutrition else config.SLOT_TOL
# 「目安」のときに optimize_topn に渡す {栄養: (下限, 1単位あたりの円)}。
# エネルギー（1kcal）とたんぱく質（1g＝4kcal）の不足を config.SHORTFALL_YEN_PER_KCAL で円に換算する
shortfall = ({k: (target[k][0], config.SHORTFALL_YEN_PER_KCAL * u)
              for k, u in config.SHORTFALL_KCAL_PER_UNIT.items() if k in target and target[k][0] is not None}
             if ignore_nutrition else None)
# 画面上部に、今回の条件を1行で示す（例：「組み合わせ／朝食なし（昼・夜の2食で1日分）」）
_opts = [config.MEAL_MODES.get(mode, "組み合わせ")]
if skip_breakfast:
    _opts.append("朝食なし（昼・夜の2食で1日分）")
if ignore_nutrition:
    _opts.append("栄養は目安（不足は費用に換算）")
if avoid_recent:
    _opts.append(f"直近{config.RECENT_DAYS}日に選んだ料理を除外")
if use_snack:
    _opts.append("補食を1品足してよい")
st.caption("食事の条件：" + "／".join(_opts))

# ---------- 候補（自作レシピ・好き度）の読み込み ----------
# 現在のログイン状態を使用する（好みページでログインした場合にも対応）
user = st.session_state.get("user")
# 候補に含める自作レシピ（自分の分・公開分）と、好き度・直近の献立の記録を読み込む
recipe_rows = db.load_candidate_recipes(user, cond.get("use_own", False), cond.get("use_public", False)) \
    if (cond.get("use_own") or cond.get("use_public")) else []
likes = db.get_likes(user) if (user and cond.get("lam", 0) > 0) else {}
# 昨日・一昨日に「この案にする」で選んだ料理 {recipe_id: 料理名}。
# 除外しない設定なら空の dict、DB から取得できなければ None（下で警告を出す）
today = db.today_jst()  # 日本時間の今日（献立の記録と、直近の期間の計算に使う）
recent = db.get_recent_recipe_ids(user, today, config.RECENT_DAYS) if (user and avoid_recent) else {}

# 同じ条件・同じ候補・同じ好き度なら、計算し直さずに前の結果を使う
cache_key = json.dumps({
    "cond": cond,
    "user": user,
    "recipes": [[r["id"], r["cost_yen"], r["prep_min"], r["kcal"], r["protein_g"], r["fat_g"],
                 r["carb_g"], r["exclude_slots"]] for r in sorted(recipe_rows, key=lambda r: r["id"])],
    "likes": sorted(likes.items()),
    "recent": sorted(recent or {}),  # 除外する料理が変われば計算し直す
}, sort_keys=True, default=str)

cached = st.session_state.get("proposal")
# 同じ条件ならキャッシュした結果を使い、違えば最適化を計算し直す
if cached and cached["key"] == cache_key:
    res = cached["res"]
else:
    bar = st.progress(0.0, text="計算を始めます… 0%")

    def _on_progress(frac: float) -> None:
        """最適化の進み具合（0〜1）を進捗バーに出す。"""
        bar.progress(frac, text=f"最適な組み合わせを探しています… {int(frac * 100)}%")

    meals = load_meals()
    if recipe_rows:
        meals = pd.concat([meals, ur.to_meal_rows(recipe_rows)], ignore_index=True)
        # 自作レシピ（自炊）にも同じ光熱費・買い物時間を足す（既存の行は二重に足されない）
        meals = opt.apply_cooking_overhead(meals, config.UTILITY_YEN_PER_MEAL, config.SHOP_MIN_PER_MEAL)
    # 外食のみ／自炊のみ の指定で候補を絞る。「外食のみとの比較」は絞る前の表から作るので残しておく
    all_meals = meals
    meals = opt.filter_meal_mode(meals, mode)
    # 直近に選んだ料理を外す（比較用の表からも外し、同じ条件で比べる）
    if recent:
        meals = meals[~meals["recipe_id"].isin(list(recent))]
        all_meals = all_meals[~all_meals["recipe_id"].isin(list(recent))]
    # 朝・昼・夜の配分。朝食なしなら 0 : 3/7 : 4/7（昼と夜で1日分）
    ratio = config.SLOT_RATIO_NO_BREAKFAST if skip_breakfast else config.SLOT_RATIO

    def _slots(df, tol=None):
        """食事の表に朝・昼・夜の候補の印を付ける。朝食なしなら、朝を「朝食なし」1件だけにする。

        提案と「外食のみとの比較」の両方で同じ作り方をするため、関数にまとめた。
        tol は枠の kcal の幅。省略時はこのページの設定（slot_tol）を使う。
        """
        sl = opt.assign_slots(df, kcal_target, ratio, slot_tol if tol is None else tol)
        return opt.add_skip_breakfast(sl) if skip_breakfast else sl

    snacks = load_snacks() if use_snack else None

    def _with_snacks(sl):
        """補食を使う設定なら、夜の候補に「夜の食事＋補食1品」を足す（外食のみとの比較には使わない）。"""
        return opt.add_snacks(sl, snacks) if snacks is not None and not snacks.empty else sl

    slot = _with_snacks(_slots(meals))
    res = opt.optimize_topn(slot, cond["budget"], cond["max_prep"], opt_target, config.AUX_NUTRIENTS,
                            likes=preferences.effective_likes(meals, likes), lam=cond.get("lam", 0),
                            on_progress=_on_progress, shortfall=shortfall)
    # 外食だけで同じ条件（予算・準備時間・栄養）を満たす最小コスト。節約額の比較に使う
    # （外食のみモードでは比べる意味がないので計算しない）
    if res["feasible"] and mode != "eatout":
        # 「目安」のときは外食のみも同じ換算で選ぶ（量の少ない外食だけで比べないため）
        base = opt.optimize_topn(_slots(opt.filter_meal_mode(all_meals, "eatout")), cond["budget"], cond["max_prep"],
                                 opt_target, config.AUX_NUTRIENTS, n=1, shortfall=shortfall)
        if not base["feasible"]:
            base = opt.optimize_topn(_slots(opt.filter_meal_mode(all_meals, "eatout")), float("inf"),
                                     cond["max_prep"], opt_target, config.AUX_NUTRIENTS, n=1, shortfall=shortfall)
        res["eatout_cost"] = float(base["plans"][0]["total_cost"]) if base["feasible"] else None
    # 解なしのとき：予算だけ／準備時間だけを、解が出る最小の値まで広げて1案ずつ探す（条件に最も近い候補）
    if not res["feasible"]:
        res["closest"] = []
        r = res["reason"] or {}
        for kind, limit in (("budget", r.get("budget")), ("prep", r.get("prep_time"))):
            if limit is None:
                continue
            b = math.ceil(limit) if kind == "budget" else cond["budget"]
            t = math.ceil(limit) if kind == "prep" else cond["max_prep"]
            alt = opt.optimize_topn(slot, b, t, opt_target, config.AUX_NUTRIENTS, likes=likes,
                                    lam=cond.get("lam", 0), n=1, shortfall=shortfall)
            if alt["feasible"]:
                res["closest"].append((kind, alt["plans"][0]))
        # 栄養が原因のとき（または予算・準備時間を広げても案がないとき）は、
        # 栄養だけを「目安」にして、予算・準備時間を守る案を1つ探す（不足分を示すため）
        if not ignore_nutrition and (r.get("nutrition") or r.get("slot_empty") or not res["closest"]):
            soft = {k: (target[k][0], config.SHORTFALL_YEN_PER_KCAL * u)
                    for k, u in config.SHORTFALL_KCAL_PER_UNIT.items() if k in target and target[k][0] is not None}
            alt = opt.optimize_topn(_with_snacks(_slots(meals, config.SLOT_TOL_RELAXED)), cond["budget"], cond["max_prep"],
                                    {k: (None, None) for k in target}, config.AUX_NUTRIENTS, likes=likes,
                                    lam=cond.get("lam", 0), n=1, shortfall=soft)
            if alt["feasible"]:
                res["closest"].append(("nutrition", alt["plans"][0]))
    bar.progress(1.0, text="完了 100%")
    bar.empty()
    st.session_state["proposal"] = {"key": cache_key, "res": res}

# 直近の献立の除外について、何をしたかを示す
if avoid_recent:
    if recent is None:
        st.warning("献立の記録を読み込めなかったため、直近の料理は除外していません（ログインと meal_history テーブルを確認してください）。")
    elif recent:
        st.caption(f"直近{config.RECENT_DAYS}日に選んだ料理を候補から外しました：" + "、".join(sorted(set(recent.values()))))
    else:
        st.caption(f"直近{config.RECENT_DAYS}日に記録した献立はありません。案の下の「この案にする」で記録できます。")
# 自作レシピ・好み・直近の除外について、反映できたかどうかを示す
if (cond.get("use_own") or cond.get("use_public")) and not recipe_rows:
    st.info("自作レシピを候補に含める設定ですが、読み込めたレシピはありませんでした。")
if cond.get("lam", 0) > 0:
    if likes:
        # 2026-12-18：以前は計算式（評価額 ＝ 総コスト − λ×…）を出していたが、利用者には不要なので言葉で説明する
        st.caption(f"好みを反映しています（重視度：{config.LIKE_LEVEL_NAME.get(cond['lam'], cond['lam'])}）。"
                   "好き度の高い料理ほど、少し高くても選ばれやすくなります。"
                   "料理ごとの評価を優先し、未評価の料理はジャンル・店舗の評価を使います。")
    else:
        st.info("好き度が未登録のため、好みは反映されていません。")


# ---------- 解なし：緩めるべき項目を示す ----------
def _apply_fix(**changes) -> None:
    """解なしのカードのボタンの処理：条件を書き換える（画面の再実行で自動的に計算し直される）。

    トップの入力欄にも同じ値が出るよう、トップの入力欄の値（budget_v・prep_v）もそろえる。
    """
    new = dict(st.session_state["conditions"])
    new.update(changes)
    st.session_state["conditions"] = new
    if "budget" in changes:
        st.session_state["budget_v"] = changes["budget"]
    if "max_prep" in changes:
        st.session_state["prep_v"] = changes["max_prep"]


def show_reason(reason: dict) -> None:
    """解なしのとき：何を変えれば献立が出るかを、大きなカードと「その条件で計算し直す」ボタンで示す。

    2026-12-18 変更（指摘「赤と黄色の帯が並んでいて分かりにくい」への対応）：以前は赤い帯1つと黄色い帯を
    理由ごとに並べていた。1枚のカードにまとめ、直し方はボタンを押せばその条件で計算し直すようにした。
    """
    fixes = []  # (ボタンの文字, 変更する条件)
    if reason.get("budget") is not None:
        b = int(math.ceil(reason["budget"] / 10) * 10)  # トップの入力に合わせて10円単位に切り上げ
        if b <= 5000:
            fixes.append((f"予算を {b:,}円 にする（+{b - cond['budget']:,}円）", {"budget": b}))
    if reason.get("prep_time") is not None:
        g0, gs = min(config.PREP_GRID), config.PREP_GRID[1] - config.PREP_GRID[0]
        t = int(g0 + math.ceil((math.ceil(reason["prep_time"]) - g0) / gs) * gs)  # トップと同じ15分刻みに切り上げ
        if t <= max(config.PREP_GRID):
            fixes.append((f"準備時間を {t}分 にする（+{t - cond['max_prep']}分）", {"max_prep": t}))
    if (reason.get("nutrition") or reason.get("slot_empty")) and not ignore_nutrition:
        fixes.append(("栄養は目安にする（不足は費用に換算）", {"ignore_nutrition": True}))
    # 2026-12-18：以前は文章で案内するだけだった項目も、押せば計算し直せるボタンにした
    if mode != "mix":
        fixes.append((f"食事の種類を「組み合わせ」にする（今は{config.MEAL_MODES[mode]}）", {"meal_mode": "mix"}))
    if skip_breakfast:
        fixes.append(("朝食ありに戻す（3食で1日分）", {"skip_breakfast": False}))
    if recent:
        fixes.append(("直近に選んだ料理も候補に戻す", {"avoid_recent": False}))

    notes = []
    if reason.get("multiple_constraints"):
        notes.append("予算・準備時間・栄養のうち複数の条件が同時に厳しいため、1つだけ変えても出ない場合があります。")
    if skip_breakfast:
        notes.append("朝食なしでは昼・夜の2食で1日分をとるため、1食の量が多い料理が必要です。")

    lead = ("次のどれか1つを押すと、その条件で計算し直します。" if fixes
            else "トップに戻って、予算・準備時間・食事の種類などを見直してください。")
    ui.no_solution_card("この条件では、1日の献立を組めませんでした", lead, notes)
    if fixes:
        with st.container(key="nosol_actions"):
            for row in range(0, len(fixes), 2):
                cols = st.columns(2, gap="small")
                for col, (i, (label, ch)) in zip(cols, list(enumerate(fixes))[row:row + 2]):
                    col.button(label, key=f"nosol_fix_{i}", on_click=_apply_fix, kwargs=ch,
                               type="primary" if i == 0 else "secondary", width="stretch",
                               icon=":material/autorenew:")


# ---------- 解あり：案の表示 ----------
def nutrient_name(key: str) -> str:
    """栄養の列名を、画面に出す名前と単位にする（例："protein_g" → "たんぱく質（g）"）。"""
    return f"{ur.LABELS.get(key, key)}（{UNIT.get(key, '')}）"


MEAL_INFO = load_meals().set_index("meal_id")
RECIPES = load_recipes()
STEPS = load_recipe_steps()  # 作り方（2026-12-18 追加）
SEARCH_KW = load_recipe_search()  # クックパッド検索キーワード


def clean_ingredient(name: str) -> str:
    """成分表の食品名から、分類の［ ］を省いて読みやすくする。"""
    return re.sub(r"\s*［[^］]*］\s*", " ", str(name)).strip()


def show_ingredients(sel: pd.DataFrame) -> None:
    """自炊の食事について、レシピ（材料と分量・作り方・食材費）を料理ごとの開閉欄で表示する。

    2026-12-18 改修：1つの開閉欄にまとめると中身が分かりにくかったため、見出しを付けて料理ごとに分けた。
    """
    cooked = sel[(sel["type"] == "自炊") & sel["recipe_id"].isin(RECIPES["recipe_id"])]
    if cooked.empty:
        return
    st.markdown("#### :material/menu_book: 自炊メニューのレシピ")
    st.caption("料理名を押すと、材料・作り方・食材費が開きます。")
    for _, r in cooked.iterrows():
        m = re.search(r"_x([0-9.]+)$", str(r["meal_id"]))
        portion = float(m.group(1)) if m else 1.0
        ing = RECIPES[RECIPES["recipe_id"] == r["recipe_id"]]
        info = MEAL_INFO.loc[r["meal_id"]] if r["meal_id"] in MEAL_INFO.index else None
        with st.expander(f"{ui_slot(r['slot'])}：{r['name']}（{r['cost_yen']:,.0f}円）", icon=":material/skillet:"):
            if info is not None:
                st.caption(f"食材費 約{info['base_cost_yen']:,.0f}円（{config.LOSS_LABEL}{config.LOSS_RATE:.0%}込み）"
                           f"＋光熱費 {config.UTILITY_YEN_PER_MEAL}円 ＝ {r['cost_yen']:,.0f}円")
            st.markdown("**材料**" + (f"（量×{portion:g}）" if portion != 1.0 else ""))
            st.dataframe(
                pd.DataFrame({"材料": ing["ingredient"].map(clean_ingredient),
                              "分量(g)": (pd.to_numeric(ing["amount_g"]) * portion).round(1)}),
                hide_index=True,
            )
            notes = ["調味料は省いている場合があります（作り方の「お好みで」の調味料は費用に含めていません）。"]
            if info is not None and bool(info.get("price_approx")):
                notes.append("一部の食材は、近い品目の価格で代用した概算です。")
            st.caption("".join(notes))
            # 作り方：アプリの材料・分量に合わせた手順（目安）
            steps = STEPS[STEPS["recipe_id"] == r["recipe_id"]].sort_values("step")
            if not steps.empty:
                st.markdown("**作り方**（目安）" + ("　※手順中の分量は1人前。上の材料表の分量で作ってください" if portion != 1.0 else ""))
                st.markdown("\n".join(f"{int(t.step)}. {t.text}" for t in steps.itertuples()))
            # ほかの作り方：クックパッドの検索結果ページ。注意書きはボタンのすぐ下に置く
            kw = SEARCH_KW.get(r["recipe_id"]) or re.sub(r"（×[0-9.]+）$", "", str(r["name"]))
            st.link_button(f"クックパッドでほかの作り方を探す（「{kw}」）",
                           "https://cookpad.com/jp/search/" + quote(kw), icon=":material/search:")
            st.caption("※クックパッドのレシピは、材料や費用がこのアプリの計算と異なります。")


def est_label(r: pd.Series) -> str:
    """献立カードに付ける推定バッジの文字を返す（2026-11-27 追加）。

    入力: 案の1食（selected の1行）。
    戻り値: 自作レシピで栄養をAIで概算したもの → "AI概算"、
            栄養が推定値の外食（MEAL_INFO の nutri_estimated）→ "栄養推定"、それ以外 → ""（バッジなし）。
    """
    if pd.notna(r.get("owner")):  # owner（作成者）がある＝自作レシピ
        return "AI概算" if (pd.notna(r.get("ai_estimated")) and bool(r["ai_estimated"])) else ""
    mid = r["meal_id"]
    # 「朝食なし」の行など、meals.csv にない meal_id はバッジなし
    if mid in MEAL_INFO.index and bool(MEAL_INFO.loc[mid, "nutri_estimated"]):
        return "栄養推定"
    return ""


def ui_slot(slot: str) -> str:
    """枠の名前（morning / lunch / dinner / snack）を画面の表記（朝・昼・夜・補食）にする。"""
    return "補食" if slot == "snack" else ur.SLOT_LABELS.get(slot, slot)


def show_savings(plan: dict) -> None:
    """外食だけで組んだ場合との差額を、1日・1週間・1か月で示す。"""
    if mode == "eatout":
        return  # 外食のみモードでは、外食のみと比べる意味がないので表示しない
    eo = res.get("eatout_cost")
    if eo is None:
        st.info("外食だけでは、同じ条件（予算・準備時間・栄養）を満たす組み合わせがありません。")
        return
    diff = eo - plan["total_cost"]
    word = "安い" if diff >= 0 else "高い"
    ui.section("外食だけの場合との比較", "wallet")
    if eo > cond["budget"]:
        st.info(f"外食のみの最低費用は1日{eo:,.0f}円です。予算を{eo-cond['budget']:,.0f}円超えるため、比較用の参考額です。")
    # 2026-12-18：以前は「1週間（7日）3,449円 ↑安い」と出ており、週の食費に見えた。節約額（または増える額）と明記する
    gain = "節約できる額" if diff >= 0 else "高くなる額"
    tone = "good" if diff >= 0 else "bad"
    ui.stat_cards([
        ("外食だけの場合（1日）", f"{eo:,.0f}円", f"この案は {plan['total_cost']:,.0f}円"),
        (f"1日あたり{gain}", f"{abs(diff):,.0f}円", "外食だけの場合との差", tone),
        (f"1週間で{gain}", f"{abs(diff) * 7:,.0f}円", "毎日この案にした場合", tone),
        (f"1か月で{gain}", f"{abs(diff) * 30:,.0f}円", "30日続けた場合", tone),
    ])
    # 比べる相手の説明。「目安」のときは外食のみも栄養を条件にせず、同じ換算で選んでいる
    cond_txt = ("同じ準備時間で、栄養の不足を同じ換算で評価して組んだ外食のみ" if ignore_nutrition
                else "同じ準備時間・栄養の条件で組んだ最小コストの外食のみ")
    st.caption(
        f"この案は外食のみより1日 {abs(diff):,.0f}円{word}です。自炊の費用は{config.LOSS_LABEL}{config.LOSS_RATE:.0%}と光熱費{config.UTILITY_YEN_PER_MEAL}円/食、"
        f"準備時間は買い物{config.SHOP_MIN_PER_MEAL}分/食を含み（いずれも仮定）、"
        f"比べる相手は{cond_txt}です。毎日同じ案を続けた場合の目安です。"
    )


def save_today(plan: dict) -> None:
    """「この案にする」ボタンの処理。この案を今日の献立として Supabase に記録する（2026-11-27 追加）。

    「朝食なし」の行は料理ではないので記録しない。結果はトースト（右下の小さな通知）で知らせる。
    ボタンの on_click から呼ばれる（画面の再実行の前に動く）。
    """
    meals = [{"slot": r["slot"], "recipe_id": r["recipe_id"], "name": r["name"]}
             for _, r in plan["selected"].iterrows() if r["type"] != opt.SKIP_TYPE]
    ok, msg = db.save_history(user, today, meals)
    st.toast(msg, icon=":material/check_circle:" if ok else ":material/error:")
    if ok:
        # 2026-12-18：トーストは数秒で消えて「押せたか」分からないため、記録した案を覚えてボタンの表示を変える
        st.session_state["recorded_plan"] = (str(today), user, _plan_key(plan))


def _plan_key(plan: dict) -> tuple:
    """案を見分けるための値（朝・昼・夜の recipe_id）。"""
    return tuple(plan["selected"]["recipe_id"].astype(str))


def off_nutrients(totals: dict) -> list[str]:
    """基準から外れている栄養を「エネルギー（下限の77%）」の形で返す（2026-12-18 追加）。

    nutrition_adequacy の判定が「不足」なら下限に対する割合、「超過」なら上限に対する割合を付ける。
    """
    aux_reference = config.AUX_REFERENCE_BY_SEX.get(cond["sex"], config.AUX_REFERENCE)
    ad = opt.nutrition_adequacy(totals, target, aux_reference)
    out = []
    for _, a in ad[ad["status"] == "不足"].iterrows():
        out.append(f"{ur.LABELS.get(a['nutrient'], a['nutrient'])}（下限の{a['total'] / a['lower'] * 100:.0f}%）")
    for _, a in ad[ad["status"] == "超過"].iterrows():
        out.append(f"{ur.LABELS.get(a['nutrient'], a['nutrient'])}（上限の{a['total'] / a['upper'] * 100:.0f}%で超過）")
    return out


def show_why(plan: dict, n: int) -> None:
    """この案を出した理由を、並べ方と条件の余裕から2〜3行で示す（2026-12-18 追加）。

    入力: 案（optimize_topn の plans の1つ）と、何番目の案か（0 始まり）。
    """
    first = plans[0]
    diff = plan["total_cost"] - first["total_cost"]
    vs1 = f"案1より{abs(diff):,.0f}円{'高い' if diff >= 0 else '安い'}"
    if ignore_nutrition:
        rank = ("費用に栄養の不足の換算額を足した評価が、最も小さい案です。" if n == 0 else
                f"案1の次に評価（費用＋不足の換算額）がよい案です（{vs1}）。上の案とは献立が2食以上違います。")
    elif cond.get("lam", 0) > 0 and likes:  # 好き度が未登録なら好みは効かないので、安い順の説明にする
        rank = ("費用と好き度をあわせて、最もおすすめの案です（好きな料理ほど選ばれやすくしています）。" if n == 0 else
                f"費用と好き度をあわせて、案1の次におすすめの案です（{vs1}）。上の案とは献立が2食以上違います。")
        ls = plan.get("like_sum", 0)
        rank += (f"好きな料理が多い献立です（好き度が普通より合計 {ls:+.0f}）。" if ls > 0 else
                 "好き度は普通（未評価を含む）の料理が中心です。" if ls == 0 else
                 f"好き度が普通より低めの料理を含みます（合計 {ls:+.0f}）。")
    else:
        rank = ("予算・準備時間・栄養の条件をすべて満たす組み合わせの中で、最も安い案です。" if n == 0 else
                f"上の案とは献立が2食以上違う中で、最も安い案です（{vs1}）。")
    room = (f"予算まで残り **{cond['budget'] - plan['total_cost']:,.0f}円**、"
            f"準備時間は上限まで残り **{cond['max_prep'] - plan['totals']['prep_min']:.0f}分** です。")
    ui.section("この案を出した理由", "check")
    st.markdown(f"- {rank}\n- {room}")


def show_plan(plan: dict, n: int, compare: bool = True) -> None:
    """1案ぶんを表示する：理由・合計・献立カード・記録ボタン・外食との比較・材料・栄養の充足度。

    入力: plan（optimize_topn の plans の1つ）、n（何番目の案か。ボタンの key に使う）、
          compare（False なら理由と外食との比較を出さない。「条件に最も近い候補」の表示に使う）。
    """
    # 補食を足した案は、夜の行から補食を分けて表示する（合計は同じ。2026-12-18 追加）
    sel = opt.split_snack(plan["selected"])
    totals = plan["totals"]

    if compare:
        show_why(plan, n)

    c1, c2, c3 = st.columns(3)
    c1.metric("総コスト", f"{plan['total_cost']:,.0f}円")
    c2.metric("総準備時間", f"{totals['prep_min']:.0f}分")
    c3.metric("総エネルギー", f"{totals['kcal']:,.0f} kcal", help=f"目標 {kcal_target:,} kcal")

    # 「栄養は目安」のときは、この案が栄養の基準からどれだけ外れているかを先に示す
    if ignore_nutrition:
        pct = totals["kcal"] / kcal_target * 100   # エネルギーの目標に対する割合（%）
        sf = plan.get("shortfall_yen", 0.0)        # 不足を円に換算した額（optimize_topn が計算）
        if sf > 0:
            st.warning(f"栄養を目安として選んだ案です。エネルギーは目標の **{pct:.0f}%**（{totals['kcal']:,.0f} / "
                       f"{kcal_target:,} kcal）で、エネルギー・たんぱく質の不足を費用に換算すると約 **{sf:,.0f}円** 分です"
                       f"（{config.SHORTFALL_YEN_PER_KCAL}円/kcal。並び順にだけ使い、総コストには含めません）。"
                       "下の「栄養の充足度」で不足を確認してください。")
        else:
            st.info(f"栄養を目安として選びましたが、この案はエネルギー・たんぱく質の下限を満たしています（目標の{pct:.0f}%）。")

    ui.section("この案の献立", "utensils")
    labels = [est_label(r) for _, r in sel.iterrows()]  # 3食それぞれの推定バッジ
    ui.meal_cards([
        {"slot": ui_slot(r["slot"]), "type": r["type"], "name": r["name"],
         "cost": r["cost_yen"], "prep": r["prep_min"], "kcal": r["kcal"], "est": lab,
         "skip": r["type"] == opt.SKIP_TYPE}
        for (_, r), lab in zip(sel.iterrows(), labels)
    ])
    snack_rows = sel[sel["slot"] == "snack"]
    if not snack_rows.empty:
        st.caption(f"栄養や費用の面で得になるため、補食（{'・'.join(snack_rows['name'])}）を1品足しています。"
                   "補食の価格は、スーパーの食材で家で用意した場合です（コンビニで買うと高くなります）。"
                   "夜に限らず、好きな時間に食べてかまいません。")
    if "栄養推定" in labels:
        st.caption(f"「栄養推定」の外食は、公式の栄養値がそろっていないため推定値を使っています：{ESTIMATED_EATOUT_NOTE}。")
    if "AI概算" in labels:
        st.caption("「AI概算」の自作レシピは、栄養をAI（Gemini）で概算した値です。実際の値と異なることがあります。")
    # ログイン中だけ、この案を今日の献立として記録できる（直近の献立の除外に使う）
    if user:
        recorded = st.session_state.get("recorded_plan") == (str(today), user, _plan_key(plan))
        if recorded:
            st.button("今日の献立として記録済み", key=f"choose_{n}", icon=":material/check_circle:", disabled=True)
        else:
            st.button("この案にする（今日の献立として記録）", key=f"choose_{n}", icon=":material/event_available:",
                      on_click=save_today, args=(plan,), type="primary",
                      help=f"記録した料理は、トップで「直近の料理を除外」を選ぶと、翌日から{config.RECENT_DAYS}日間候補から外れます。")
    elif compare:
        # 9) 未ログインでボタンがない理由を示す
        st.caption(f"ログインすると、この案を今日の献立として記録できます（翌日から{config.RECENT_DAYS}日間、同じ料理を候補から外せます）。"
                   "右上の「ログイン / 登録」はトップにあります。")
    if compare:
        show_savings(plan)
    show_ingredients(sel)

    # 自作レシピが含まれる場合：作成者と、栄養がAIの概算であることを示す
    if "owner" in sel.columns:
        for _, r in sel.iterrows():
            if pd.notna(r.get("owner")):
                who = "あなたの" if r["owner"] == user else f"{r['owner']}さんの"
                ai = pd.notna(r.get("ai_estimated")) and bool(r["ai_estimated"])
                st.caption(f"「{r['name']}」は{who}自作レシピです。" + ("栄養はAIの概算を含みます。" if ai else ""))

    # 栄養の充足度
    aux_reference = config.AUX_REFERENCE_BY_SEX.get(cond["sex"], config.AUX_REFERENCE)
    ad = opt.nutrition_adequacy(totals, target, aux_reference)
    shown = ad[ad["ratio_pct"].notna()]

    def _bar_text(row) -> str:
        """棒の右の文字。上限だけの基準（食塩）は「上限の◯%（OK）」、それ以外は「◯%（充足）」。"""
        upper_only = pd.isna(row["lower"]) and pd.notna(row["upper"])
        if upper_only:
            return f"上限の{row['ratio_pct']:.0f}%（{'OK' if row['status'] == '充足' else row['status']}）"
        return f"{row['ratio_pct']:.0f}%（{row['status']}）"

    fig = go.Figure(go.Bar(
        x=shown["ratio_pct"], y=[nutrient_name(k) for k in shown["nutrient"]], orientation="h",
        marker_color=[STATUS_COLOR.get(s, "#9aa0a6") for s in shown["status"]],
        text=[_bar_text(r) for _, r in shown.iterrows()], textposition="outside",
        hoverinfo="skip",
    ))
    # 100% の線。以前は add_vline で引いていたが画面で見えなかったため、棒より手前に太めの破線で描く
    fig.add_shape(type="line", x0=100, x1=100, y0=0, y1=1, yref="paper", layer="above",
                  line=dict(color="#8a8f98", width=2, dash="dash"))
    fig.add_annotation(x=100, y=1, yref="paper", text="基準（100%）", showarrow=False, yanchor="bottom",
                       font=dict(size=13, color="#8a8f98"))
    fig.update_traces(marker_line_width=0, textfont_size=17)
    fig.update_layout(template="simple_white", height=80 + 60 * len(shown), showlegend=False, bargap=0.35,
                      font=dict(size=16), xaxis_title="基準に対する割合（%）", margin=dict(l=10, r=130, t=30, b=50),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    # 右端の「○%（充足）」が切れないよう、横軸を最大値より広めにとる
    fig.update_xaxes(tickfont_size=15, title_font_size=16, range=[0, max(shown["ratio_pct"].max(), 100) * 1.3])
    fig.update_yaxes(tickfont_size=16)
    fig.update_yaxes(autorange="reversed")
    ui.section("栄養の充足度", "heart")
    st.plotly_chart(fig)
    st.caption("100%（破線）は基準の下限です。食塩のように上限だけが決まっている栄養は、上限に対する割合で、100%以下ならOKです。")
    if cond["sex"] == "female":
        st.caption("女性の鉄の推奨量は月経の有無で異なるため、このページでは判定していません。")

    detail = pd.DataFrame({
        "栄養": [nutrient_name(k) for k in ad["nutrient"]],
        "合計": ad["total"].map(lambda v: "—" if pd.isna(v) else f"{v:,.1f}"),
        "下限": ad["lower"].map(lambda v: "—" if pd.isna(v) else f"{v:,.1f}"),
        "上限": ad["upper"].map(lambda v: "—" if pd.isna(v) else f"{v:,.1f}"),
        "判定": ad["status"],
    })
    with st.expander("栄養の詳細"):
        st.dataframe(detail, hide_index=True)
        st.caption("補助の栄養は食事摂取基準（2025年版・18〜29歳）で判定します（女性の鉄は判定しません）。自作レシピに未入力の項目があると「データなし」です。")


# 解なし：理由と直し方のボタン（show_reason）、条件を1つ広げたときの参考の案を出して止める
if not res["feasible"]:
    # 解なしのときは、前回の提案を好み登録ページに残さない（北村さんの変更を、高居さんの新しい解なしの処理へ移した）
    st.session_state.pop("proposed_meals", None)
    st.session_state.pop("proposed_meals_user", None)
    show_reason(res["reason"])
    closest = res.get("closest", [])
    if closest:
        ui.section("参考：条件を1つだけ広げたときの案", "utensils")
        st.caption("上のボタンを押す前に、どんな献立になるかを確認できます。")
        for n_c, (kind, plan) in enumerate(closest):
            if kind == "budget":
                over = plan["total_cost"] - cond["budget"]
                st.warning(f"予算を **{over:,.0f}円** オーバーする案です（予算 {cond['budget']:,}円 → "
                           f"この案 {plan['total_cost']:,.0f}円）。準備時間・栄養の条件は満たしています。")
            elif kind == "prep":
                over = plan["totals"]["prep_min"] - cond["max_prep"]
                st.warning(f"準備時間を **{over:.0f}分** オーバーする案です（上限 {cond['max_prep']}分 → "
                           f"この案 {plan['totals']['prep_min']:.0f}分）。予算・栄養の条件は満たしています。")
            else:  # nutrition：栄養を目安にした案。不足分を示す
                pct = plan["totals"]["kcal"] / kcal_target * 100
                sf = plan.get("shortfall_yen", 0.0)
                off = off_nutrients(plan["totals"])
                st.warning(f"栄養の基準を満たさない案です。予算・準備時間の条件は満たしています。"
                           f"エネルギーは目標の **{pct:.0f}%**（{plan['totals']['kcal']:,.0f} / {kcal_target:,} kcal）で、"
                           f"エネルギー・たんぱく質の不足を費用に換算すると約 **{sf:,.0f}円** 分です"
                           f"（{config.SHORTFALL_YEN_PER_KCAL}円/kcal）。"
                           + (f"基準から外れている栄養：{'、'.join(off)}。" if off else "")
                           + "下の「栄養の充足度」で確認できます。")
            show_plan(plan, 100 + n_c, compare=False)
            st.divider()
    st.page_link("home.py", label="条件を変更する")
    st.stop()

plans = res["plans"]
# 結果の見出し。「目安」のときは並び順が費用順ではない（不足の換算額を含む）ので、見出しで明示する
if ignore_nutrition:
    ui.result_banner("費用と栄養の不足を合わせて最もよい案", f"{plans[0]['total_cost']:,.0f}", "円 / 日",
                     f"費用に栄養の不足の換算額（{config.SHORTFALL_YEN_PER_KCAL}円/kcal）を足した評価の順に "
                     f"{len(plans)} 案出しました。金額は実際の費用で、順番は不足を含めた評価です。")
elif cond.get("lam", 0) == 0:
    ui.result_banner("最安の組み合わせ", f"{plans[0]['total_cost']:,.0f}", "円 / 日",
                     f"条件を満たす案を安い順に {len(plans)} 案出しました。タブで切り替えて比べられます。")
else:
    ui.result_banner("好みを反映した1位の案", f"{plans[0]['total_cost']:,.0f}", "円 / 日",
                     f"条件を満たす組み合わせを、好みを反映した順に {len(plans)} 案出しました。")
def tab_label(n: int, p: dict) -> str:
    """タブの見出し。例：「案1（763円）」。栄養の不足があれば「案1（678円・不足78円分）」。

    「目安」のときに金額が逆順に見える（不足を含めた評価で並べているため）理由が分かるようにする。
    """
    sf = p.get("shortfall_yen", 0.0)
    return f"案{n + 1}（{p['total_cost']:,.0f}円" + (f"・不足{sf:,.0f}円分）" if sf > 0.5 else "）")


tabs = st.tabs([tab_label(n, p) for n, p in enumerate(plans)])
# 案ごとにタブを分けて表示する
for n_tab, (tab, plan) in enumerate(zip(tabs, plans)):
    with tab:
        show_plan(plan, n_tab)
st.caption("似た案（3食のうち2食以上が同じもの）は省いて並べています。")

# データの出典と仮定値
with st.expander("出典と仮定値"):
    st.markdown(sources_markdown())

# 好み登録ページ用に、今回提案された食事（recipe_id 単位）を保存する
seen, proposed = set(), []
# 提案に出た料理を重複なく集める（好み登録ページの「料理別」に出す）
for plan in plans:
    for _, r in plan["selected"].iterrows():
        # 「朝食なし」は料理ではないので、好き度の登録対象から外す
        if r["type"] != opt.SKIP_TYPE and r["recipe_id"] not in seen:
            seen.add(r["recipe_id"])
            proposed.append({"recipe_id": r["recipe_id"], "name": r["name"], "type": r["type"],
                             "owner": r.get("owner") if pd.notna(r.get("owner")) else None})
st.session_state["proposed_meals"] = proposed
st.session_state["proposed_meals_user"] = user

# ---------- 画面遷移 ----------
# 2026-12-18：2つのボタンの位置がばらばらだったため、同じ幅で横に並べる
b1, b2 = st.columns(2, gap="small")
# 好み登録ページへ移る（ファイル名に「好み」を含むページを探す）
if b1.button("好き度を登録する", icon=":material/favorite:", width="stretch"):
    like_pages = sorted((ROOT / "pages").glob("*好み*.py"))
    if like_pages:
        st.switch_page(f"pages/{like_pages[0].name}")
    else:
        st.info("好き度の登録ページは、まだ作成されていません。")
# トップに戻って条件を変える
if b2.button("条件を変更する", icon=":material/tune:", width="stretch"):
    st.switch_page("home.py")
