"""好き度の登録：料理・ジャンル・店舗の好みを★1〜5で登録する。"""
import pandas as pd
import streamlit as st

st.set_page_config(page_title="好き度の登録", page_icon="🍚", layout="wide")

from src import auth, config, db, ui, preferences  # noqa: E402
from src.data_loader import load_meals  # noqa: E402

ui.apply_theme()
ui.likes_css()
ui.page_header("好き度の登録", "料理やジャンル、店舗を評価して、あなた好みの献立に近づけましょう。", icon="heart")

# ---------- このページ内でログイン ----------
user = st.session_state.get("user")
# データベースに接続できなければ、好き度は保存できないので止める
if not db.is_available():
    st.warning("データベースに接続できないため、ログイン・好き度の登録はできません。")
    st.page_link("home.py", label="トップへ")
    st.stop()

# 2026-12-18：以前はこのページ独自のログインフォームで、新規登録ができなかった。
# トップ・自作レシピと同じ共通のフォーム（ログイン／新規登録を切り替えられる）にそろえた
user = auth.require_login("likes", "好き度の登録")

st.caption(f"ログイン中：{user}")

# ---------- データと評価済みの好き度 ----------
meals = load_meals()
proposed = st.session_state.get("proposed_meals") or []
proposal_user = st.session_state.get("proposed_meals_user")
# 別アカウントの提案をそのまま表示しない。旧バージョンの提案でも、
# 作成者が別ユーザーと分かる自作料理は除く。
if proposal_user is not None and proposal_user != user:
    proposed = []
elif proposal_user is None:
    proposed = [r for r in proposed if not r.get("owner") or r["owner"] == user]

# 料理ごとの費用（倍率1.0の行）。料理カードの補足に出す
cost_by_id = (
    meals[meals["portion"] == 1.0].drop_duplicates("recipe_id").set_index("recipe_id")["cost_yen"]
)

CACHE = f"likes_cache_{user}"
# 保存済みの好き度はページを開いたときに1回だけ読み、以降は session_state の値を使う
if CACHE not in st.session_state:
    st.session_state[CACHE] = db.get_likes(user)
saved: dict[str, int] = st.session_state[CACHE]


def _star_key(item_id: str) -> str:
    """星の入力欄の key（ユーザーごと・料理ごとに別にする）。"""
    return f"like_{user}_{item_id}"


def on_star(item_id: str) -> None:
    """星を押した時点でDBに保存。失敗した場合は保存済みの星に戻す。"""
    if st.session_state.get("user") != user:
        return
    key = _star_key(item_id)
    picked = st.session_state.get(key)
    cache = st.session_state[CACHE]
    if picked is None:
        if item_id in cache:
            st.session_state[key] = cache[item_id] - 1
        return
    score = int(picked) + 1
    ok, msg = db.save_likes(user, {item_id: score})
    if ok:
        cache[item_id] = score
        st.toast(f"保存しました（{ui.LIKE_LABELS[score]}）", icon=":material/check_circle:")
    else:
        st.session_state[key] = cache[item_id] - 1 if item_id in cache else None
        st.toast(msg, icon=":material/error:")


def show_rating(item_id: str, name: str, kind: str, detail: str) -> None:
    """1件ぶんの評価カード（名前・区分・星）を表示する。星を押すと on_star で保存される。

    入力: item_id（料理の recipe_id、またはジャンル・店舗のキー "@genre:…" / "@store:…"）、
          name（表示名）、kind（区分）、detail（費用や対象料理数などの補足）。
    """
    score = saved.get(item_id)
    key = _star_key(item_id)
    with st.container(border=True):
        if item_id.startswith(("@genre:", "@store:")):
            st.markdown(f"**{name}**")
            st.caption(detail + (" / 評価済み" if score is not None else " / 未評価"))
        else:
            ui.like_card_head(name, kind, detail, done=score is not None)
        # DBの値と表示を一致させる（フィルター変更・再ログインにも対応）
        st.session_state[key] = score - 1 if score is not None else None
        st.feedback("stars", key=key, on_change=on_star, args=(item_id,))
        ui.like_label(score)


def show_groups(kind: str, label: str) -> None:
    """ジャンル別・店舗別の評価カードを2列で並べる。kind は "genre" か "store"、label は表示名。"""
    options = preferences.group_options(meals, kind)
    if not options:
        st.info(f"評価できる{label}がありません。")
        return
    # 2026-12-18：全部を評価する必要はないので、進捗バー（0/9など）はやめ、評価済みの件数だけ示す
    done = sum(key in saved for key, _, _ in options)
    st.caption(f"好きな・苦手な{label}だけ評価すれば十分です（評価済み {done} 件）。提案に出ていない{label}も評価できます。")
    for i in range(0, len(options), 2):
        for col, (key, name, count) in zip(st.columns(2), options[i:i + 2]):
            with col:
                show_rating(key, name, label, f"対象料理：{count}種類")


# ---------- 評価方法を切り替える ----------
tab_meal, tab_genre, tab_store = st.tabs(["料理別", "ジャンル別", "店舗別"])

# 料理別：提案に出た料理を評価する（絞り込み：すべて／未評価／評価済み）
with tab_meal:
    if not proposed:
        st.info("評価する料理がありません。料理別の評価は提案を出してから登録できます。")
        st.page_link("pages/1_提案.py", label="提案ページへ")
    else:
        rows = pd.DataFrame(proposed).drop_duplicates("recipe_id")
        rows["cost"] = rows["recipe_id"].map(cost_by_id)
        meal_list = [r for _, r in rows.iterrows()]
        ui.likes_progress(sum(str(r["recipe_id"]) in saved for r in meal_list), len(meal_list))

        head_l, head_r = st.columns([3, 2], vertical_alignment="center")
        head_l.markdown('<div class="lk-title">料理一覧</div>', unsafe_allow_html=True)
        view = head_r.pills("絞り込み", ["すべて", "未評価", "評価済み"],
                            default="すべて", key="likes_view",
                            label_visibility="collapsed") or "すべて"
        if view == "未評価":
            shown = [r for r in meal_list if str(r["recipe_id"]) not in saved]
        elif view == "評価済み":
            shown = [r for r in meal_list if str(r["recipe_id"]) in saved]
        else:
            shown = meal_list

        if not shown:
            st.info("未評価の食事はありません。" if view == "未評価" else "評価済みの食事はまだありません。")

        for i in range(0, len(shown), 2):
            for col, meal in zip(st.columns(2), shown[i:i + 2]):
                rid = str(meal["recipe_id"])
                owner = meal.get("owner")
                who = f" / {owner}さんの自作" if isinstance(owner, str) and owner else ""
                cost = "自作レシピ" if pd.isna(meal["cost"]) else f"{meal['cost']:,.0f}円"
                with col:
                    show_rating(rid, meal["name"], str(meal["type"]), cost + who)

# ジャンル別：提案に出ていない料理にも効く評価
with tab_genre:
    show_groups("genre", "ジャンル")

# 店舗別：外食のチェーンごとの評価
with tab_store:
    show_groups("store", "店舗")

# 星の意味と、好き度の使われ方の説明
st.caption("★1：好まない　★2：あまり好きではない　★3：普通　★4：好き　★5：とても好き。"
           "星を押すと保存されます。星を押し直せば変更できます。")
st.caption("料理別の評価を優先します。料理別が未評価なら、登録済みのジャンル・店舗の評価を利用します。"
           "両方を登録している場合は平均を使い、すべて未評価なら3（普通）として扱います。"
           "自作レシピは料理別の評価のみ対象です。")

# 2026-12-18：以前は好みを反映していても常に出ていたため、反映していないときだけ案内する
_lam = (st.session_state.get("conditions") or {}).get("lam", 0)
# 好みが提案に反映されているかどうかで、案内を変える
if _lam > 0:
    st.caption(f"いまの提案には好みが反映されています（{config.LIKE_LEVEL_NAME.get(_lam, _lam)}）。"
               "評価を変えたら、提案ページを開き直すと反映されます。")
else:
    st.info("評価を提案に反映するには、トップの「詳細設定」で「好みの反映」を「少し好みを反映」か「好みを重視」にして、"
            "条件を確定してください。", icon=":material/info:")
# ページ間の移動
with st.container(horizontal=True, gap="medium"):
    st.page_link("pages/1_提案.py", label="提案ページへ戻る", icon=":material/arrow_back:")
    st.page_link("home.py", label="トップへ", icon=":material/home:")
