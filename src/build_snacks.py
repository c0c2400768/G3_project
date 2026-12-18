"""build_snacks：補食の候補（data/snack_recipes.csv）から、価格と栄養を計算した data/snacks.csv を作る。

2026-12-18 追加（第11回ユーザー評価「予算が低いと案が出ない」「カロリーが足りなくても安い案を」への対応）。
補食は、朝・昼・夜の3食に「1品だけ足せる」おにぎり・ゆで卵などの小さな食事。最適化で必要なときだけ選ばれる。
価格はスーパーの食材で家で用意した場合（コンビニで買う場合より安い）。そのため種類は「自炊」とする。

使い方（src/ から実行する。build_meals.py と同じ）:
    python build_snacks.py
計算は build_meals.py と同じ（小売物価統計の最新月の価格 × 使用量、成分表の栄養 × 可食部）。
費用は自炊と同じく、使い切れない食材の割合（config.LOSS_RATE）の分だけ多めに計算する。光熱費・買い物時間は足さない。
"""
import pandas as pd

import config
from build_meals import AUX, CORE, DATA, build_cooking_meals, load_food_table

# python build_snacks.py で実行したとき：snack_recipes.csv から snacks.csv を作る
if __name__ == "__main__":
    rec = pd.read_csv(DATA / "snack_recipes.csv", keep_default_na=False, dtype={"exclude_slots": str, "note": str})
    rec["is_assumed"] = rec["is_assumed"].astype(str).str.lower().eq("true")
    for c in ["amount_g", "cook_min", "cleanup_min"]:
        rec[c] = pd.to_numeric(rec[c])
    ing_map = pd.read_csv(DATA / "ingredient_price_map.csv", dtype=str, keep_default_na=False)
    ing_map["item_id"] = ing_map["item_id"].replace("", pd.NA)
    prices = pd.read_csv(DATA / "prices.csv", dtype={"item_id": str})
    month = sorted(prices["month"].unique())[-1]
    s = build_cooking_meals(rec, ing_map, prices, load_food_table(), month, [1.0],
                            config.PORTION_PREP_COEF, config.LOSS_RATE)
    s["meal_id"] = s["recipe_id"]
    s["type"] = "自炊"   # 家で用意する前提の価格（スーパーの食材価格）なので、種類は自炊として扱う
    s = s[["meal_id", "recipe_id", "name", "type", "base_cost_yen", "cost_yen", "prep_min", *CORE, *AUX, "price_approx"]]
    s.to_csv(DATA / "snacks.csv", index=False, encoding="utf-8")
    print(f"価格の月: {month}")
    print(s[["name", "cost_yen", "prep_min", "kcal", "protein_g"]].round(1).to_string(index=False))
