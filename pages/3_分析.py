"""条件を動かして、外食と自炊の費用、準備時間と食費の関係を比較する分析ページ。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="条件別の分析 | 食事判断支援", page_icon="📊", layout="wide")

from src import config, inputs, ui  # noqa: E402
from src.data_loader import load_meals  # noqa: E402
from src.sources import sources_markdown  # noqa: E402
from src import optimize as opt  # noqa: E402
from src.optimize import apply_cooking_overhead, assign_slots, optimize  # noqa: E402

ui.apply_theme()
ui.page_header("条件別の分析", f"準備時間や{config.LOSS_LABEL}を変え、外食のみの場合と費用・組み合わせを比較します。")

# 栄養の列名 → (画面の名前, 単位)
LABELS = {
    "kcal": ("エネルギー", "kcal"),
    "protein_g": ("たんぱく質", "g"),
    "fat_g": ("脂質", "g"),
    "carb_g": ("炭水化物", "g"),
    "fiber_g": ("食物繊維", "g"),
    "salt_g": ("食塩相当量", "g"),
    "calcium_mg": ("カルシウム", "mg"),
    "iron_mg": ("鉄", "mg"),
    "vitamin_c_mg": ("ビタミンC", "mg"),
}


def load_analysis_functions():
    """既存の感度分析 Notebook から関数定義セルだけを読み込む。"""
    path = Path(__file__).resolve().parents[1] / "src" / "sensitivity.ipynb"
    with path.open(encoding="utf-8") as f:
        notebook = json.load(f)
    # Use the application's maintained optimizer module. Notebook helpers also
    # expect names such as json, EPS and optimize in their execution namespace.
    ns = {
        "np": __import__("numpy"), "pd": pd, "go": go, "json": json,
        "config": config, "optimize": optimize, "EPS": 1e-9,
        "EATOUT": "外食", "COOK": "自炊",
    }
    for cell in notebook["cells"]:
        src = "".join(cell.get("source", []))
        if cell["cell_type"] == "code" and any(
            marker in src for marker in (
                "def apply_loss", "def breakeven_curve", "def nutrition_cost_gap",
                "def build_nutrition_target", "def _empty_fig",
            )
        ):
            exec(compile(src, str(path), "exec"), ns)
    # 比較用の外食だけ予算制限を外す。提案・曲線の本体には入力予算を適用する。
    original = ns["eatout_baseline"]

    def reference(meals_slot, budget_yen, nutrition_target, aux_nutrients=(), max_prep_min=float("inf")):
        """比較用の外食のみ：予算の制限だけを外して eatout_baseline を呼ぶ（王さんの方針。準備時間と栄養の条件は守る）。"""
        return original(meals_slot, float("inf"), nutrition_target, aux_nutrients, max_prep_min)

    ns["eatout_baseline"] = reference
    return ns


@st.cache_resource
def analysis_functions():
    """感度分析の関数（sensitivity.ipynb から読み込んだもの）を、アプリの起動中は使い回す。"""
    return load_analysis_functions()


conditions = st.session_state.get("conditions", {})
sex = conditions.get("sex", "male")
activity = conditions.get("activity", "normal")
energy = config.KCAL_TABLE.get(sex, config.KCAL_TABLE["male"]).get(activity, 2600)
budget_default = int(conditions.get("budget", 2000))  # 2026-12-18：トップの初期値（2,000円）に合わせた
prep_default = int(conditions.get("max_prep", 90))
saved_params = st.session_state.get("analysis_params", {})
budget_default = int(saved_params.get("budget", budget_default))
prep_default = int(saved_params.get("prep", prep_default))
_g0, _gs = min(config.PREP_GRID), config.PREP_GRID[1] - config.PREP_GRID[0]
prep_default = _g0 + round((prep_default - _g0) / _gs) * _gs  # 15分刻みに丸める
loss_default = int(round(saved_params.get("loss", config.LOSS_RATE) * 100))
# 光熱費・買い物時間のスライダーの初期値（前回の分析条件があればそれ、なければ config の基準値）
utility_default = int(saved_params.get("utility", config.UTILITY_YEN_PER_MEAL))
shop_default = int(saved_params.get("shop", config.SHOP_MIN_PER_MEAL))

# 2026-12-18 変更（指摘「入力欄が入力しにくい。ホームのように見やすく入力しやすくすべき」への対応）：
# 数値欄とスライダーをやめ、トップと同じ「−大 −小［値］+小 +大」の入力（src/inputs.py）にした。
# 増減ボタンを使うため st.form はやめ、「確認して分析する」を押したときだけ計算する。
with st.container(border=True, key="analysis_card"):
    ui.section("分析条件", "sliders")
    col_l, col_r = st.columns(2, gap="large")
    with col_l:
        st.markdown("**あなたの条件**")
        budget_input = inputs.stepper("an_budget", "1日の予算", "wallet", 500, 5000, 10, (100, 500), unit="円",
                                      default=budget_default)
        prep_input = inputs.stepper("an_prep", "1日の準備時間の上限", "clock", min(config.PREP_GRID),
                                    max(config.PREP_GRID), 15, (15, 30), unit="分", default=prep_default)
    with col_r:
        st.markdown("**自炊の前提（仮定値。動かして結果の変わり方を確かめる）**")
        loss_input = inputs.stepper("an_loss", config.LOSS_LABEL, "pot", 0, 40, 5, (5, 10), unit="%",
                                    help=config.LOSS_HELP, default=loss_default) / 100
        # 2026-11-27 追加：自炊の光熱費（円/食）と買い物時間（分/食）。発表で受けた質問への対応で、仮定値を動かして確かめる
        utility_input = inputs.stepper(
            "an_utility", "自炊の光熱費（1食あたり）", "flame", min(config.UTILITY_GRID), max(config.UTILITY_GRID), 5,
            (5, 10), unit="円", help=f"ガス・電気・水道代。基準は{config.UTILITY_YEN_PER_MEAL}円（計算による目安）",
            default=utility_default)
        shop_input = inputs.stepper(
            "an_shop", "自炊の買い物時間（1食あたり）", "clock", min(config.SHOP_GRID), max(config.SHOP_GRID), 1,
            (1, 5), unit="分", help=f"準備時間に足します。基準は{config.SHOP_MIN_PER_MEAL}分（仮定）",
            default=shop_default)
    st.caption(f"目標エネルギー {energy:,} kcal/日 · 朝昼夕の配分 {config.SLOT_RATIO['morning']:.0%}/{config.SLOT_RATIO['lunch']:.0%}/{config.SLOT_RATIO['dinner']:.0%}。性別・活動量はトップページの条件を引き継いでいます。"
               "食事の種類・朝食なし・栄養を目安にする設定はこのページには反映せず、朝・昼・夜の3食を外食と自炊の組み合わせから、栄養の基準ありで分析します。")
    submitted = st.button("確認して分析する", type="primary", width="stretch", key="confirm",
                          icon=":material/analytics:")

# いま画面に入力されている条件（「確認して分析する」を押すまで、結果には反映しない）
current_params = {
    "budget": int(budget_input), "prep": int(prep_input), "loss": float(loss_input),
    "utility": int(utility_input), "shop": int(shop_input),
}
# 2026-12-18：以前は初めて開くと結果が空で、ボタンを押すまで何も出なかった。初回は今の入力（トップの条件）で計算する
first_visit = not saved_params
if submitted or first_visit:
    saved_params = current_params
    st.session_state["analysis_params"] = saved_params
if first_visit:
    st.caption("トップの条件で計算した結果です。上の条件を変えたら「確認して分析する」を押してください。")
elif current_params != saved_params:
    st.info("条件が変わっています。「確認して分析する」を押すと、下の結果に反映されます。", icon=":material/info:")

budget = int(saved_params["budget"])
prep = int(saved_params["prep"])
loss = float(saved_params["loss"])
# 古い分析条件（光熱費・買い物時間のキーがない）でも動くよう、なければ基準値を使う
utility = int(saved_params.get("utility", config.UTILITY_YEN_PER_MEAL))
shop = int(saved_params.get("shop", config.SHOP_MIN_PER_MEAL))
# 結果の計算に使った条件を示す
st.caption(f"表示中の分析条件：予算 {budget:,} 円／日 · 準備時間 {prep} 分／日 · {config.LOSS_LABEL} {loss:.0%}"
           f" · 自炊の光熱費 {utility} 円／食 · 買い物時間 {shop} 分／食")

try:
    meals = load_meals()
    required = {
        "meal_id", "name", "type", "cost_yen", "prep_min",
        *config.CONSTRAINT_NUTRIENTS,
    }
    missing = sorted(required - set(meals.columns))
    if missing:
        st.error("分析に必要な列が食事データにありません: " + ", ".join(missing))
        st.stop()
    funcs = analysis_functions()
    # スライダーの光熱費・買い物時間で足し直す（load_meals で足した基準値は引いてから足すので二重にならない）
    meals = apply_cooking_overhead(meals, utility, shop)
    meals = funcs["apply_loss"](meals, loss)
    slotted = assign_slots(meals, energy, config.SLOT_RATIO, config.SLOT_TOL)
    nutrition = funcs["build_nutrition_target"](energy, config.ENERGY_RATIO, config.KCAL_PER_G, config.KCAL_TOL)
except FileNotFoundError:
    st.error("食事データまたは分析定義が見つかりません。data/meals.csv と src/sensitivity.ipynb を確認してください。")
    st.stop()
except Exception as exc:
    st.error(f"分析の準備に失敗しました: {exc}")
    st.stop()

try:
    best = optimize(slotted, int(budget), int(prep), nutrition, config.AUX_NUTRIENTS)
    # 外食のみにも同じ準備時間の上限をかける（提案ページと同じ比べ方）
    baseline = funcs["eatout_baseline"](slotted, int(budget), nutrition, config.AUX_NUTRIENTS, max_prep_min=int(prep))
    savings = funcs["savings"](best, baseline)
    # 2026-12-18 追加（第11回ユーザー評価への対応）：外食のみでは栄養の基準を満たせないと、以前は
    # 「比較できません」になり、アプリの売りの「外食と自炊のどちらが得か」が見えなかった。
    # そのときは、外食のみを「栄養は目安」（不足を費用に換算）で組み直して比べる。
    eatout_meals = opt.filter_meal_mode(meals, "eatout")
    fb = dict(strict_tol=config.SLOT_TOL, relaxed_tol=config.SLOT_TOL_RELAXED,
              yen_per_kcal=config.SHORTFALL_YEN_PER_KCAL, kcal_per_unit=config.SHORTFALL_KCAL_PER_UNIT)
    eo_relaxed = None  # 目安で組んだ外食のみ（準備時間の上限あり）。基準を満たせる場合は None のまま
    if best["feasible"] and not baseline["feasible"]:
        # 王さんの方針（比較用の外食のみは予算を外す）に合わせ、ここでも予算は外す（float("inf")）
        eo_relaxed = opt.eatout_comparison(
            lambda tol: assign_slots(eatout_meals, energy, config.SLOT_RATIO, tol),
            float("inf"), int(prep), nutrition, config.AUX_NUTRIENTS, **fb)
        if eo_relaxed is not None:
            per_day = eo_relaxed["cost"] - best["total_cost"]
            savings = {"feasible": True, "eatout_cost": eo_relaxed["cost"], "best_cost": best["total_cost"],
                       "per_day": per_day, "per_week": per_day * 7, "per_month": per_day * 30}
except Exception as exc:
    st.error(f"条件の計算に失敗しました: {exc}")
    st.stop()

st.subheader("この条件での比較")
# 外食のみの最低費用（予算を超える場合は参考額であることを示す）
if baseline["feasible"]:
    cost = baseline["total_cost"]
    if cost > budget:
        st.info(f"外食のみの最低費用は1日{cost:,.0f}円です。予算を{cost-budget:,.0f}円超えるため、比較用の参考額として表示します。")
    else:
        st.caption(f"外食のみの最低費用は1日{cost:,.0f}円です。")
# この条件での最適な組み合わせ（費用・準備時間・栄養・外食との差）
if best["feasible"]:
    # 2026-12-18：st.metric の変化量欄は矢印付きで「目標に届かないのに上向きの緑矢印」に見えたため、ui.stat_cards にした
    _kcal = best["totals"].get("kcal", float("nan"))
    if savings["feasible"]:
        _d = savings["per_day"]
        _save = (f"外食だけより{'安い' if _d >= 0 else '高い'}（1日）", f"{abs(_d):,.0f}円",
                 f"1か月で約{abs(savings['per_month']):,.0f}円", "good" if _d >= 0 else "bad")
    else:
        _save = ("外食だけの場合との差", "比較できません", "")
    ui.stat_cards([
        ("1日の最小コスト", f"{best['total_cost']:,.0f}円", ""),
        ("準備時間", f"{best['selected']['prep_min'].sum():,.0f}分", f"上限 {prep}分"),
        ("食事の合計", f"{_kcal:,.0f} kcal", f"目標 {energy:,} kcal の {_kcal / energy:.0%}"),
        _save,
    ])
    if eo_relaxed is not None:
        # 予算を外しても外食だけでは栄養の基準を満たせないとき（王さんの「予算を外した外食のみ」でも解なし）
        st.info(
            f"この準備時間では、予算を外しても外食だけでは栄養の基準を満たせません。差額は、栄養を目安にして組んだ外食のみ"
            f"（{eo_relaxed['cost']:,.0f}円、{eo_relaxed['kcal']:,.0f} kcal＝目標の{eo_relaxed['kcal'] / energy:.0%}）と比べた値です。"
            "自炊を組み合わせた案は、栄養の基準を満たしたうえでこの費用です。",
            icon=":material/info:")
    elif not baseline["feasible"]:
        st.info("予算を外しても、準備時間・栄養の条件を満たす外食のみの組み合わせがないため、節約額は比較できません。")
    selected = best["selected"].copy()
    selected["cost_yen"] = selected["cost_yen"].round(0).astype(int)
    selected["prep_min"] = selected["prep_min"].round(0).astype(int)
    selected["食事枠"] = selected["slot"].map({"morning": "朝", "lunch": "昼", "dinner": "夜"})
    selected = selected.rename(columns={"name": "メニュー", "type": "区分", "cost_yen": "費用（円）", "prep_min": "準備時間（分）"})
    show_cols = [c for c in ["食事枠", "区分", "メニュー", "費用（円）", "準備時間（分）"] if c in selected.columns]
    st.dataframe(selected[show_cols], hide_index=True, width="stretch")
    aux_reference = config.AUX_REFERENCE_BY_SEX.get(sex, config.AUX_REFERENCE)
    adequacy = funcs["nutrition_adequacy"](best["totals"], nutrition, aux_reference)
    adequacy["項目"] = adequacy["nutrient"].map(lambda x: LABELS.get(x, (x, ""))[0])
    adequacy["単位"] = adequacy["nutrient"].map(lambda x: LABELS.get(x, (x, ""))[1])
    adequacy["合計"] = adequacy.apply(lambda r: "—" if pd.isna(r["total"]) else f"{r['total']:,.1f} {r['単位']}", axis=1)
    adequacy["基準との比較"] = adequacy.apply(lambda r: "基準未設定" if r["status"] == "基準未設定" else ("—" if pd.isna(r["ratio_pct"]) else f"{r['ratio_pct']:.0f}%"), axis=1)
    adequacy["判定"] = adequacy["status"]
    with st.expander("栄養の充足度", expanded=False):
        st.dataframe(adequacy[["項目", "role", "合計", "基準との比較", "判定"]].rename(columns={"role": "位置づけ"}), hide_index=True, width="stretch")
        if sex == "female":
            st.caption("女性の鉄の推奨量は月経の有無で異なるため、このページでは判定していません。")
else:
    st.warning("この条件では、予算・準備時間・栄養の制約をすべて満たす組み合わせがありません。下のグラフで準備時間を広げた場合を確認できます。")
    # 2026-12-18 追加：栄養を目安にした場合の一番近い案を示す（評価「条件に一番近い組み合わせを出してほしい」）
    try:
        near = opt.optimize_with_fallback(
            lambda tol: assign_slots(meals, energy, config.SLOT_RATIO, tol), int(budget), int(prep), nutrition,
            config.AUX_NUTRIENTS, strict_tol=config.SLOT_TOL, relaxed_tol=config.SLOT_TOL_RELAXED,
            yen_per_kcal=config.SHORTFALL_YEN_PER_KCAL, kcal_per_unit=config.SHORTFALL_KCAL_PER_UNIT,
            force_relaxed=True, n=1)
    except Exception:
        near = {"feasible": False}
    if near["feasible"]:
        pl = near["plans"][0]
        st.info(f"栄養を目安にすると（不足を費用に換算）、一番近い案は 1日 {pl['total_cost']:,.0f}円・"
                f"{pl['totals']['kcal']:,.0f} kcal（目標の{pl['totals']['kcal'] / energy:.0%}）です："
                + "／".join(pl["selected"]["name"].astype(str)) + "。提案ページでも同じように一番近い案を表示します。",
                icon=":material/info:")
    reason = best.get("reason") or {}
    empty = reason.get("slot_empty", [])
    if empty:
        st.caption("候補がない食事枠: " + "、".join({"morning": "朝", "lunch": "昼", "dinner": "夜"}.get(x, x) for x in empty))
    else:
        clues = []
        if reason.get("budget") is not None and reason["budget"] > budget:
            clues.append(f"他の条件を保つ場合、予算を約{reason['budget']:,.0f}円以上にすると候補が見つかる可能性があります")
        if reason.get("prep_time") is not None and reason["prep_time"] > prep:
            clues.append(f"他の条件を保つ場合、準備時間を約{reason['prep_time']:,.0f}分以上にすると候補が見つかる可能性があります")
        if reason.get("nutrition"):
            clues.append("予算と時間に合う候補はありますが、栄養条件も同時に満たす組み合わせがありません")
        if reason.get("multiple_constraints"):
            clues.append("複数の条件が同時に影響している可能性があります")
        for clue in clues:
            st.caption("• " + clue)

def breakeven_advice(curve: pd.DataFrame, cross: int | None, current_prep: int, eatout_relaxed: bool = False) -> list[str]:
    """準備時間と食費の関係（breakeven_curve）の結果から、利用者向けの「読み方」の文を作る（2026-12-18 追加）。

    入力: curve（breakeven_curve の結果）、cross（外食のみより安くなり始める上限。なければ None）、
          current_prep（今の分析条件の準備時間の上限）、
          eatout_relaxed（破線の外食のみが「栄養は目安」で組んだものなら True。栄養が足りない外食と比べていることを明記する）。
    戻り値: 箇条書きにする文のリスト（Markdown）。
    """
    ok = curve[curve["feasible"]].sort_values("max_prep_min")
    if ok.empty:
        return ["この予算では、どの準備時間でも栄養の基準を満たす1日を組めません。予算を上げて確認してください。"]
    lines = []
    base = ok["eatout_cost"].iloc[0]
    min_cost = ok["total_cost"].min()
    enough = int(ok.loc[ok["total_cost"] <= min_cost + 0.5, "max_prep_min"].iloc[0])  # 最小費用に届く最短の上限
    # 1) 費用を最も下げるには何分あればよいか
    txt = f"**1日{enough}分**の準備時間を取れれば、費用は最も低い **{min_cost:,.0f}円** まで下がります"
    if pd.notna(base) and base > min_cost:
        who = "栄養が不足する外食のみ" if eatout_relaxed else "外食のみ"
        txt += f"（{who}より1日 {base - min_cost:,.0f}円、1か月で約 {(base - min_cost) * 30:,.0f}円 安い）"
    lines.append(txt + "。それ以上時間を増やしても、費用は変わりません。")
    # 2) 今の条件からあと何分で、いくら下がるか
    cur = ok[ok["max_prep_min"] <= current_prep]
    if not cur.empty:
        cur_cost = cur["total_cost"].iloc[-1]
        better = ok[(ok["max_prep_min"] > current_prep) & (ok["total_cost"] < cur_cost - 0.5)]
        if not better.empty:
            nxt = better.iloc[0]
            lines.append(f"今の上限（{current_prep}分）では1日 {cur_cost:,.0f}円です。"
                         f"あと **{int(nxt['max_prep_min']) - current_prep}分** 増やすと、"
                         f"1日 {cur_cost - nxt['total_cost']:,.0f}円 安くなります。")
        else:
            lines.append(f"今の上限（{current_prep}分）で、すでに最も安い組み合わせになっています。")
    else:
        lines.append(f"今の上限（{current_prep}分）では条件を満たす1日を組めません。"
                     f"少なくとも **{int(ok['max_prep_min'].iloc[0])}分** 必要です。")
    # 3) 外食で済ませてよい日の目安
    if eatout_relaxed:
        lines.append("外食だけでは栄養の基準を満たせないため、栄養をとるには自炊を組み合わせる必要があります。")
    elif cross is not None and pd.notna(base):
        lines.append(f"準備時間が **{cross}分未満** しか取れない日は、自炊を入れても外食のみより安くならないので、"
                     "外食で済ませても損はしません。")
    elif pd.notna(base):
        lines.append("この範囲では、どの準備時間でも外食のみより安くなりません。")
    return lines


st.divider()
# 2026-12-18 変更：以前の見出しは「損益分岐」だったが、利益が出る話ではなく分かりにくいという指摘を受け、
# 「準備時間を増やすと食費がどこまで下がるか」という問いの形にした（図・数値の中身は同じ）
st.subheader("準備時間を増やすと、1日の食費はどこまで下がる？")
st.caption("青い線は、1日に使える準備時間（横軸）ごとに組める、いちばん安い1日の食費（縦軸）です。"
           "灰色の破線は外食だけで済ませた場合の食費です。青い線が破線より下にある時間なら、自炊を入れた方が安くなります（緑の範囲）。")
try:
    curve = funcs["breakeven_curve"](slotted, int(budget), config.PREP_GRID, nutrition)
    # 2026-12-18 追加：外食のみで栄養の基準を満たせないと破線が出なかったため、そのときは
    # 「栄養は目安」で組んだ外食のみ（準備時間は制約なし）の費用を破線にする
    eatout_line_relaxed = None
    if curve["eatout_cost"].isna().all():
        eatout_line_relaxed = opt.eatout_comparison(
            lambda tol: assign_slots(eatout_meals, energy, config.SLOT_RATIO, tol),
            float("inf"), 10 ** 6, nutrition, config.AUX_NUTRIENTS, **fb)  # 予算・準備時間とも制限なし
        if eatout_line_relaxed is not None:
            curve["eatout_cost"] = eatout_line_relaxed["cost"]
    switches = funcs["switch_points"](curve)
    break_even_fig = funcs["plot_breakeven"](curve, switches)
    if eatout_line_relaxed is not None:
        break_even_fig.for_each_trace(
            lambda t: t.update(name="外食のみ（栄養は目安・準備時間は制約なし）")
            if t.name == "外食のみ（準備時間は制約なし）" else None)
    # 凡例・軸の言葉を分かりやすく言い換える（Notebook の関数は変えずに、ここで置き換える）
    _names = {"最適な組み合わせの最小コスト": "その時間で組める、いちばん安い食費",
              "外食のみ（準備時間は制約なし）": "外食だけの場合",
              "外食のみ（栄養は目安・準備時間は制約なし）": "外食だけの場合（栄養が不足する）",
              "外食のみより安くなり始める上限": "外食より安くなる時間",
              "組み合わせが入れ替わる上限": "献立が変わる時間"}
    break_even_fig.for_each_trace(lambda t: t.update(name=_names.get(t.name, t.name)))
    _front = [t for t in break_even_fig.data if t.name == "外食より安くなる時間"]
    if _front:
        _front[0].marker.size = 18
        break_even_fig.data = tuple(t for t in break_even_fig.data if t.name != "外食より安くなる時間") + tuple(_front)
    break_even_fig.update_layout(xaxis_title="1日に使える準備時間（分）", yaxis_title="1日の食費（円）")
    if switches["crossover_prep"] is not None:
        # 外食より安くなる範囲を緑で塗る
        break_even_fig.add_vrect(x0=switches["crossover_prep"], x1=max(config.PREP_GRID),
                                 fillcolor="#1baf7a", opacity=0.10, line_width=0,
                                 annotation_text="外食より安い範囲", annotation_position="bottom left")  # 上は破線と重なるので下に出す
    break_even_fig.update_xaxes(showgrid=True, gridcolor="#e6e5e1", zeroline=True, zerolinecolor="#b9b7b1")
    break_even_fig.update_yaxes(showgrid=True, gridcolor="#e6e5e1", zeroline=True, zerolinecolor="#b9b7b1")
    st.plotly_chart(break_even_fig, width="stretch")
    ref = curve["eatout_cost"].iloc[0]
    if pd.notna(ref) and ref > budget:
        st.caption(f"破線は準備時間の制限なしでの外食最低額 {ref:,.0f}円／日（予算を{ref-budget:,.0f}円超過）です。")
    a, b = st.columns(2)
    first = switches["first_feasible_prep"]
    cross = switches["crossover_prep"]
    a.metric("献立を組める最短の準備時間", f"{first} 分" if first is not None else "範囲内では組めない")
    b.metric("外食より安くなる準備時間", f"{cross} 分以上" if cross is not None else "範囲内では安くならない")
    if eatout_line_relaxed is not None:
        st.caption(f"外食だけでは栄養の基準を満たせないため、破線は栄養を目安にして組んだ外食のみ"
                   f"（{eatout_line_relaxed['kcal']:,.0f} kcal＝目標の{eatout_line_relaxed['kcal'] / energy:.0%}）の費用です。")
    # 行動提案（王さん）。破線が「栄養は目安」の外食のときは、栄養が不足する外食との比較であることを添える
    eo_word = "栄養が不足する外食のみ" if eatout_line_relaxed is not None else "外食のみ"
    if cross is not None:
        row = curve.loc[curve["max_prep_min"] == cross].iloc[0]
        ok_rows = curve[curve["feasible"]]
        min_cost = ok_rows["total_cost"].min()
        min_prep = int(ok_rows.loc[ok_rows["total_cost"] <= min_cost + 0.5, "max_prep_min"].iloc[0])
        msg = (f"1日{cross}分の準備時間を確保して、自炊を取り入れてみましょう。"
               f"食費は1日約{row['total_cost']:,.0f}円で、{eo_word}より約{ref-row['total_cost']:,.0f}円節約できます。")
        if min_prep > cross:
            msg += (f"さらに{min_prep}分まで取れれば、1日約{min_cost:,.0f}円"
                    f"（{eo_word}より約{ref-min_cost:,.0f}円、1か月で約{(ref-min_cost)*30:,.0f}円安い）まで下がります。")
        st.success(msg)
    elif first is None:
        st.info("この範囲では条件を満たせません。1日の予算を増やして再計算してみましょう。")
    elif pd.isna(ref):
        st.info(f"栄養条件を満たす外食のみの案がありません。まずは準備時間を1日{first}分に設定して、予算内の献立を確認しましょう。")
    else:
        st.info(f"この範囲では自炊を取り入れても外食より安くなりません。準備時間を優先するなら1日{first}分の枠で献立を確認しましょう。")
    # 2026-12-18（岩間）：さらに詳しい読み方（最も安くなる時間・今の条件からあと何分か）は、折りたたんで表示する
    with st.expander("グラフの詳しい読み方"):
        for line in breakeven_advice(curve, cross, prep, eatout_relaxed=eatout_line_relaxed is not None):
            st.markdown("- " + line)
except Exception as exc:
    st.warning(f"準備時間と食費の関係を表示できませんでした: {exc}")

st.subheader(f"準備時間 × {config.LOSS_LABEL}")
try:
    grid = funcs["loss_prep_grid"](slotted, int(budget), config.PREP_GRID, config.LOSS_GRID, nutrition,
                                   same_prep_limit=True)
    if grid["saving_per_day"].notna().any():
        heatmap_value = "saving_per_day"
        # 2026-12-18：何を読み取ればよいかを、計算結果から1文で示す
        _worst = grid[grid["loss_rate"] == grid["loss_rate"].max()]
        _ok = _worst[_worst["saving_per_day"] > 0].sort_values("max_prep_min")
        _best = grid.loc[grid["saving_per_day"].idxmax()]
        _msg = (f"食材を使い切れない割合が多いほど、節約額は小さくなります。"
                f"最も節約できるのは割合{_best['loss_rate']:.0%}・準備時間{int(_best['max_prep_min'])}分のとき（1日約{_best['saving_per_day']:,.0f}円）です。")
        if not _ok.empty:
            _msg += (f"割合が{_worst['loss_rate'].iloc[0]:.0%}と多くても、準備時間が{int(_ok['max_prep_min'].iloc[0])}分以上あれば"
                     f"外食だけより安くなります。")
        st.markdown(f"**{_msg}**")
        st.caption("色は、外食のみ（同じ準備時間の上限で組んだもの）と比べた1日あたりの差額です。濃いほど節約できます。"
                   "灰色は条件を満たす案がないセルです。カーソルを合わせると金額と自炊の食数を確認できます。")
    else:
        # With no feasible eatout-only baseline, savings cannot be defined.
        # Show the best feasible daily cost so the cooked plans remain useful.
        heatmap_value = "total_cost"
        st.caption("外食のみの基準案がないため、色は1日の最小費用を示します。灰色は条件を満たす案がないセルです。カーソルを合わせると費用と自炊の食数を確認できます。")
    heatmap_fig = funcs["plot_heatmap"](grid, value=heatmap_value)
    # Keep the values in hover details; remove labels that overlap in narrow cells.
    for trace in heatmap_fig.data:
        if trace.type == "heatmap":
            trace.text = None
            trace.texttemplate = None
            trace.xgap = 1
            trace.ygap = 1
            if heatmap_value == "total_cost":
                trace.colorbar.title.text = "1日の最小費用（円）"
            # 2026-12-18：「ロス率」の言い換え（ホバーの文。Notebook の関数は変えずに、ここで置き換える）
            if trace.hovertext is not None:
                trace.hovertext = [[str(h).replace("ロス率", config.LOSS_LABEL) for h in row] for row in trace.hovertext]
    heatmap_fig.update_layout(height=460, margin=dict(l=70, r=35, t=30, b=65))
    heatmap_fig.update_xaxes(automargin=True)
    heatmap_fig.update_yaxes(automargin=True, title_text=config.LOSS_LABEL)
    st.plotly_chart(heatmap_fig, width="stretch")
except Exception as exc:
    st.warning(f"条件別の比較表を表示できませんでした: {exc}")

# 分析の前提（比べ方・仮定値）
with st.expander("分析の前提とデータ"):
    st.markdown(
        "- 最適化は朝・昼・夜の各1食を選び、予算・準備時間・栄養条件を満たす中で費用を最小化します。\n"
        "- 「外食のみとの差」とヒートマップは、外食のみにも同じ準備時間の上限をかけて比べます（提案ページと同じ）。"
        "「準備時間を増やすと…」のグラフの破線だけは、準備時間の上限をかけない外食のみの費用です。\n"
        "- 自炊の費用には光熱費、準備時間には買い物時間を含みます（上のスライダーで変更可）。\n"
        "- 補助栄養項目は厚生労働省「日本人の食事摂取基準（2025年版）」の18〜29歳の値です。女性の鉄は月経の有無で推奨量が異なるため判定しません。\n"
        f"- {config.LOSS_LABEL}（{config.LOSS_HELP}）、準備時間の刻み、栄養許容幅には仮定値が含まれます。\n"
        "- 外食30件の栄養は推定値です（サイゼリヤ・丸亀製麺・日高屋・マクドナルドのセット）。"
    )
# データの出典と仮定値
with st.expander("出典と仮定値"):
    st.markdown(sources_markdown())
