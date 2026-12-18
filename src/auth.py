"""ログイン／新規登録のフォーム（2026-12-18 追加。第11回ユーザー評価への対応）。

以前はトップ右上のポップオーバーにだけフォームがあり、好み登録・自作レシピのページでは
「トップへ」のリンクしかなかった（評価で「各ページにログインボタンがほしい」と指摘）。
同じフォームをどのページからも呼べるよう、ここにまとめた。

使い方
  トップ（app.py）：右上のポップオーバーの中で `auth.login_form("top")`。
  ログインが必要なページ：未ログインなら `auth.require_login("recipe", "自作レシピの登録")` を呼ぶ。
      ログイン済みならニックネームを返し、未ログインならフォームを出して st.stop() する。
ログイン状態は st.session_state["user"]（ニックネーム。未ログインは None）。
"""
from __future__ import annotations

import streamlit as st

from src import db


def login_form(prefix: str) -> None:
    """ログイン／新規登録のフォームを表示する。成功したら st.session_state["user"] を設定して再実行する。

    prefix: 入力欄の key の頭に付ける文字（同じページに2つ置いても key がぶつからないようにする）。
    データベースに接続できないときは、その旨だけを表示する。
    """
    if not db.is_available():
        st.warning("データベースに接続できないため、登録・ログインは使えません。ログインなしで提案できます。")
        reason = db.unavailable_reason()
        if reason:
            st.caption(f"原因の候補：{reason}")
        return

    mode = st.radio("方法", ["ログイン", "新規登録"], horizontal=True, label_visibility="collapsed",
                    key=f"{prefix}_auth_mode")
    nickname = st.text_input("ニックネーム（1〜20文字）", max_chars=db.NICKNAME_MAX, key=f"{prefix}_auth_nickname")
    pin = st.text_input("パスワード（数字4桁）", type="password", max_chars=4, key=f"{prefix}_auth_pin")
    pin2 = ""
    if mode == "新規登録":
        pin2 = st.text_input("パスワード（確認）", type="password", max_chars=4, key=f"{prefix}_auth_pin2")
        st.caption("忘れた場合は再設定できず、新しいニックネームでの登録になります。")
    st.caption("個人情報（本名・連絡先など）はニックネームに入れないでください。ログインしなくても提案は使えます。")
    if st.button(mode, key=f"{prefix}_auth_go", type="primary", width="stretch"):
        if mode == "新規登録" and pin != pin2:
            st.toast("パスワード（確認）が一致しません。", icon=":material/error:")
            return
        ok, msg = (db.register if mode == "新規登録" else db.login)(nickname, pin)
        if ok:
            st.session_state["user"] = db.normalize_nickname(nickname)
            st.toast(f"{st.session_state['user']}さんとしてログインしました。", icon=":material/check_circle:")
            st.rerun()
        else:
            st.toast(msg, icon=":material/error:")


def require_login(prefix: str, what: str) -> str:
    """ログイン済みならニックネームを返す。未ログインならその場にフォームを出して、ページの処理を止める。

    what: 何にログインが必要かの説明（例："自作レシピの登録"）。
    """
    user = st.session_state.get("user")
    if user:
        return user
    st.info(f"{what}にはログインが必要です。ここでログインまたは新規登録できます。", icon=":material/person:")
    with st.container(border=True):
        login_form(prefix)
    st.stop()
