"""アプリの入口（ページ一覧）。2026-12-18 変更。

ページの一覧・表示名・アイコンをここで決め、選ばれたページを実行する（st.navigation）。
Community Cloud の起動ファイルは、これまでどおりこの app.py。トップ画面の中身は home.py に移した。

変えた理由（第11回ユーザー評価「サイドバーのアイコンを押すと画面がちらつく」への対応）：
以前は pages/ フォルダから自動でページを作っていたため、サイドバーのアイコンや「ホーム」の名前を
CSS で上書きしていた。この CSS はページを移るたびに消えて読み込み直されるので、その一瞬だけ
サイドバーが素の表示（「app」・アイコンなし）に戻り、ちらついて見えていた。
表示名とアイコンを st.navigation の標準機能で付け、サイドバーの CSS はやめた。

ページへのリンク（st.page_link / st.switch_page）は、ここに書いたファイルの名前で指定する。
トップへのリンクは "home.py"（"app.py" ではない）。
"""
import streamlit as st

st.set_page_config(page_title="学生の食事判断支援アプリ", page_icon="🍚", layout="wide")

# ページの一覧（表示名・アイコン）。default=True のページ（ホーム）が最初に開く
pg = st.navigation([
    st.Page("home.py", title="ホーム", icon=":material/home:", default=True),
    st.Page("pages/1_提案.py", title="提案", icon=":material/restaurant:"),
    st.Page("pages/2_好み登録.py", title="好み登録", icon=":material/favorite:"),
    st.Page("pages/3_分析.py", title="分析", icon=":material/bar_chart:"),
    st.Page("pages/4_自作レシピ.py", title="自作レシピ", icon=":material/menu_book:"),
])
pg.run()
