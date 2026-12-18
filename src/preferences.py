"""料理・ジャンル・店舗の好き度を、既存の recipe_id 単位の評価に変換する。

現行の meals.csv には genre/store 列がないため、ジャンルを料理ID、
店舗を料理名の先頭から判定する。新しい料理IDを追加したら分類表も更新する。
グループの評価は既存 likes テーブルに予約キーで保存する。
"""

# (保存用の識別子, 画面表示名, 料理IDの一覧)
GENRES = (
    ("bread", "パン・洋風朝食", "R101 R102 R103 R104 R105 R106 R107 R108"),
    ("rice_bowl", "丼もの", "R109 R117 R121 g001 g002 g003 g004 g005 g007 g011 g012 g013 g015 g016 g023 g024 g025 g033 g034 g035 g041 g042"),
    ("japanese", "和食・定食", "R113 R120 R123 R124 R125 g008 g009 g010 g014 g017 g018 g020 g021 g027 g028 g029 g030 g031 g071 g072 g073 g074 g076 g077 g078 g079 g080"),
    ("western", "洋食・パスタ", "R110 R116 R119 R122 R126 R129 g032 g069 g075 g081 g082 g083 g084 g085 g086 g087 g088 g089 g090"),
    ("curry", "カレー", "R114 g006 g019 g022 g026 g036 g061 g062 g063 g064 g065 g066 g067 g068 g070"),
    ("udon_soba", "うどん・そば", "R111 R118 R127 g037 g038 g039 g040 g053 g054 g055 g056 g057 g058 g059 g060"),
    ("chinese", "中華・ラーメン", "R115 R130 g091 g092 g093 g094 g095 g096 g097 g098 g099 g100"),
    ("burger", "ハンバーガー・マフィン", "g043 g044 g045 g046 g047 g048 g049 g050 g051 g052"),
    ("other", "焼きそば・お好み焼き", "R112 R128"),
)

# (保存用の識別子, 画面表示名＝料理名の先頭)
STORES = (
    ("sukiya", "すき家"),
    ("yoshinoya", "吉野家"),
    ("matsuya", "松屋"),
    ("nakau", "なか卯"),
    ("mcdonalds", "マクドナルド"),
    ("marugame", "丸亀製麺"),
    ("coco", "CoCo壱番屋"),
    ("yayoiken", "やよい軒"),
    ("saizeriya", "サイゼリヤ"),
    ("hidakaya", "日高屋"),
)

# 自炊レシピの recipe_id → ジャンル
GENRE_BY_ID = {
    rid: slug for slug, _, ids in GENRES for rid in ids.split()
}


def genre_key(recipe_id: str) -> str | None:
    """料理の recipe_id から、ジャンルの好き度のキー（"@genre:…"）を返す。ジャンルがなければ None。"""
    slug = GENRE_BY_ID.get(str(recipe_id))
    return f"@genre:{slug}" if slug else None


def store_key(name: str, meal_type: str) -> str | None:
    """外食の料理名から、店舗の好き度のキー（"@store:…"）を返す。外食でない・店舗が分からなければ None。"""
    if meal_type != "外食":
        return None
    for slug, label in STORES:
        if str(name).startswith(label + " "):
            return f"@store:{slug}"
    return None


def group_options(meals, kind: str) -> list[tuple[str, str, int]]:
    """現在のデータにある分類だけを返す。量違いの料理は1件と数える。"""
    rows = meals.drop_duplicates("recipe_id")
    if kind == "genre":
        keys = [genre_key(r["recipe_id"]) for _, r in rows.iterrows()]
        labels = [(f"@genre:{slug}", label) for slug, label, _ in GENRES]
    elif kind == "store":
        keys = [store_key(r["name"], r["type"]) for _, r in rows.iterrows()]
        labels = [(f"@store:{slug}", label) for slug, label in STORES]
    else:
        raise ValueError("unknown group kind")
    return [(key, label, keys.count(key)) for key, label in labels if key in keys]


def effective_likes(meals, saved: dict[str, int]) -> dict[str, float]:
    """料理個別の評価を優先。なければ評価済みのジャンル・店舗の平均を使う。

    未評価なら辞書に入れず、既存の最適化側で3（普通）として扱う。
    自作レシピは個別評価のみ。朝食なしは評価しない。
    """
    result = {}
    for _, row in meals.drop_duplicates("recipe_id").iterrows():
        rid = str(row["recipe_id"])
        if rid == "NO_BREAKFAST":
            continue
        individual = saved.get(rid)
        if individual in (1, 2, 3, 4, 5):
            result[rid] = float(individual)
            continue
        keys = (genre_key(rid), store_key(row["name"], row["type"]))
        scores = [saved[k] for k in keys if k is not None and saved.get(k) in (1, 2, 3, 4, 5)]
        if scores:
            result[rid] = sum(scores) / len(scores)
    return result
