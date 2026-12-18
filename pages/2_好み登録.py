"""好き度の登録：料理・ジャンル・店舗の好みを★1〜5で登録する。"""
import pandas as pd
import streamlit as st

st.set_page_config(page_title="好き度の登録", page_icon="🍚", layout="wide")

from src import db, ui, preferences  # noqa: E402
from src.data_loader import load_meals  # noqa: E402

ui.apply_theme()
ui.likes_css()
ui.page_header("好き度の登録", "料理やジャンル、店舗を評価して、あなた好みの献立に近づけましょう。", icon="heart")

# ---------- このページ内でログイン ----------
user = st.session_state.get("user")
if not db.is_available():
    st.warning("データベースに接続できないため、ログイン・好き度の登録はできません。")
    st.page_link("home.py", label="トップへ")
    st.stop()

if not user:
    st.warning("好き度の登録にはログインが必要です。")
    with st.form("likes_login", clear_on_submit=True):
        nickname = st.text_input("ニックネーム（1〜20文字）", max_chars=db.NICKNAME_MAX)
        pin = st.text_input("パスワード（数字4桁）", type="password", max_chars=4)
        login_clicked = st.form_submit_button("ログイン", type="primary")
    if login_clicked:
        ok, msg = db.login(nickname, pin)
        if ok:
            user = db.normalize_nickname(nickname)
            st.session_state["user"] = user
            # 再ログイン時にはDBの最新の好き度を読む
            st.session_state.pop(f"likes_cache_{user}", None)
            st.toast("ログインしました。", icon=":material/check_circle:")
            st.rerun()
        else:
            st.error(msg)
    st.page_link("home.py", label="新規登録・トップへ")
    st.stop()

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

cost_by_id = (
    meals[meals["portion"] == 1.0].drop_duplicates("recipe_id").set_index("recipe_id")["cost_yen"]
)

CACHE = f"likes_cache_{user}"
if CACHE not in st.session_state:
    st.session_state[CACHE] = db.get_likes(user)
saved: dict[str, int] = st.session_state[CACHE]


def _star_key(item_id: str) -> str:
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
    score = saved.get(item_id)
    key = _star_key(item_id)
    with st.container(border=True):
        if item_id.startswith(("@genre:", "@store:")):
            st.markdown(f"**{name}**")
            st.caption(detail + (" / 評価済み" if score is not None else " / 未評価"))
        else:
            ui.like_card_head(name, kind, detail, done=score is not None)
        st.divider()
        # DBの値と表示を一致させる（フィルター変更・再ログインにも対応）
        st.session_state[key] = score - 1 if score is not None else None
        st.feedback("stars", key=key, on_change=on_star, args=(item_id,))
        ui.like_label(score)


def show_groups(kind: str, label: str) -> None:
    options = preferences.group_options(meals, kind)
    if not options:
        st.info(f"評価できる{label}がありません。")
        return
    ui.likes_progress(sum(key in saved for key, _, _ in options), len(options))
    st.caption(f"提案に出ていない{label}も評価できます。")
    for i in range(0, len(options), 2):
        for col, (key, name, count) in zip(st.columns(2), options[i:i + 2]):
            with col:
                show_rating(key, name, label, f"対象料理：{count}種類")


# ---------- 評価方法を切り替える ----------
tab_meal, tab_genre, tab_store = st.tabs(["料理別", "ジャンル別", "店舗別"])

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

with tab_genre:
    show_groups("genre", "ジャンル")

with tab_store:
    show_groups("store", "店舗")

st.caption("★1：好まない　★2：あまり好きではない　★3：普通　★4：好き　★5：とても好き。"
           "星を押すと保存されます。星を押し直せば変更できます。")
st.caption("料理別の評価を優先します。料理別が未評価なら、登録済みのジャンル・店舗の評価を利用します。"
           "両方を登録している場合は平均を使い、すべて未評価なら3（普通）として扱います。"
           "自作レシピは料理別の評価のみ対象です。")

st.info("評価を提案に反映するには、トップの「好みの重視度」を0より大きくして、条件を確定してください。")
b1, b2 = st.columns(2)
b1.page_link("pages/1_提案.py", label="提案ページへ戻る")
b2.page_link("home.py", label="トップへ")
