"""アプリ共通のデータ読み込み（トップ画面の担当）。

meals.csv は起動時に1回だけ読み、st.cache_data で保持する。
各ページは `from src.data_loader import load_meals` で使う。
"""
from pathlib import Path

import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@st.cache_data
def load_meals() -> pd.DataFrame:
    """1食テーブル（外食100件＋自炊90行）を読み込んで返す。起動後は st.cache_data で使い回す。

    読み込んだあとに、次の2つを加える（2026-11-27 追加）。
      nutri_estimated 列：栄養が推定値の外食なら True（提案画面の「栄養推定」バッジに使う）。
      光熱費・買い物時間：自炊の行の cost_yen・prep_min に config の値を足す（utility_yen・shop_min 列も付く）。
    """
    meals = pd.read_csv(DATA_DIR / "meals.csv", encoding="utf-8-sig")

    # 栄養が推定値の外食（サイゼリヤ・丸亀製麺・日高屋・マクドナルドのセット、計30件）。
    # meals.csv の is_assumed 列は全行 True（準備時間が仮定値という意味）で区別に使えないため、
    # 外食の元データ gaishoku_candidates.csv の is_assumed（栄養が公式値でない）を見る
    g = pd.read_csv(DATA_DIR / "gaishoku_candidates.csv", encoding="utf-8-sig", usecols=["meal_id", "is_assumed"])
    is_est = g["is_assumed"].astype(str).str.lower().eq("true")  # 文字の "True"/"False" を真偽にする
    est_ids = set(g.loc[is_est, "meal_id"].str.lower())  # meals.csv の meal_id は小文字（g001）なのでそろえる
    meals["nutri_estimated"] = meals["meal_id"].str.lower().isin(est_ids)

    # 自炊に光熱費と買い物時間を足す（値は config。分析ページではスライダーの値で足し直す）
    from src import config
    from src.optimize import apply_cooking_overhead
    return apply_cooking_overhead(meals, config.UTILITY_YEN_PER_MEAL, config.SHOP_MIN_PER_MEAL)


@st.cache_data
def load_recipes() -> pd.DataFrame:
    """自炊レシピの材料表（recipe_id, name, ingredient, amount_g, ...）。提案画面の「材料」表示に使う。"""
    return pd.read_csv(DATA_DIR / "recipes.csv", encoding="utf-8-sig", keep_default_na=False)


@st.cache_data
def load_snacks() -> pd.DataFrame:
    """補食の候補（data/snacks.csv。src/build_snacks.py で作る）。2026-12-18 追加。

    おにぎり・ゆで卵など、3食に1品だけ足せる小さな食事。ファイルがなければ空の表を返す（補食なしで動く）。
    """
    path = DATA_DIR / "snacks.csv"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, encoding="utf-8-sig")


@st.cache_data
def load_recipe_steps() -> pd.DataFrame:
    """自炊レシピの作り方（data/recipe_steps.csv。recipe_id, step, text）。2026-12-18 追加。

    分量は1人前（倍率1.0）。ファイルがなければ空の表を返す（作り方なしで動く）。
    """
    path = DATA_DIR / "recipe_steps.csv"
    if not path.exists():
        return pd.DataFrame(columns=["recipe_id", "step", "text"])
    return pd.read_csv(path, encoding="utf-8-sig")


@st.cache_data
def load_recipe_search() -> dict:
    """クックパッド検索用のキーワード（data/recipe_search.csv）を {recipe_id: keyword} で返す。2026-12-18 追加。

    アプリの料理名のままだと検索結果が0件になる料理があるため、件数が出ることを確認した語を使う。
    """
    path = DATA_DIR / "recipe_search.csv"
    if not path.exists():
        return {}
    df = pd.read_csv(path, encoding="utf-8-sig")
    return dict(zip(df["recipe_id"], df["keyword"]))
