"""増減ボタンつきの数値入力（トップ・分析ページで共通）。2026-12-18 追加。

トップの「1日の予算」「準備時間」で使っていた入力を、分析ページでも同じ見た目・操作で使えるよう
ここにまとめた（評価・指摘「分析ページの入力欄が入力しにくい。ホームのようにしてほしい」への対応）。

    from src import inputs
    budget = inputs.stepper("budget_v", "1日の予算", "wallet", 500, 5000, 10, (100, 500), unit="円")

見た目（大きな数字・単位・ボタン）は src/ui.py の CSS（[class*="st-key-stepper_"]）で整える。
"""
from __future__ import annotations

import html

import streamlit as st

from src import ui


def _clamp(v, lo: int, hi: int) -> int:
    """値を lo〜hi の範囲に収めて、整数にする。"""
    return max(lo, min(hi, int(round(v))))


def snap(v, lo: int, hi: int, step: int) -> int:
    """範囲内に収め、lo から step 刻みの値に丸める（例：47分 → 45分）。"""
    v = _clamp(v, lo, hi)
    return _clamp(lo + round((v - lo) / step) * step, lo, hi)


def _adjust(key: str, delta: int, lo: int, hi: int, step: int) -> None:
    """増減ボタンの処理。範囲を超えず、刻みに乗るようにそろえる。"""
    st.session_state[key] = snap(st.session_state[key] + delta, lo, hi, step)


def _on_type(key: str, lo: int, hi: int, step: int) -> None:
    """直接入力された値を刻みに丸める。"""
    if st.session_state.get(key) is None:
        st.session_state[key] = lo
    st.session_state[key] = snap(st.session_state[key], lo, hi, step)


def stepper(key: str, label: str, icon: str, lo: int, hi: int, step: int,
            buttons: tuple[int, int], unit: str = "", help: str | None = None,
            default: int | None = None) -> int:
    """数直線のように「−大 −小［値］+小 +大」を1行に並べた入力。現在の値を返す。

    key: 値を持つ session_state のキー（number_input の key にもなる）。
    lo, hi, step: 範囲と、直接入力したときの丸めの刻み。
    buttons: 増減ボタンの幅 (小, 大)。例 (100, 500) なら −500 −100［値］+100 +500。
    unit: 数字の右に出す単位（例 "円"・"分"・"%"）。
    default: 初めて表示するときの値（session_state にまだ値がないときだけ使う）。
    値の欄はクリックして直接入力もできる（Enter か枠の外をクリックで確定し、step 刻みに丸める）。
    """
    if default is not None:
        st.session_state.setdefault(key, snap(default, lo, hi, step))
    ui.field_label(label, icon, help)
    small, big = buttons
    if unit:
        # 単位は CSS の ::after で数字の右に出す（この欄だけに効く）
        st.markdown(f'<style>.st-key-stepper_{key} [data-testid="stNumberInputContainer"]::after '
                    f'{{ content: "{html.escape(unit)}"; }}</style>', unsafe_allow_html=True)

    def _btn(d: int) -> None:
        """増減ボタンを1つ置く。d は増やす量（マイナスなら減らす）。"""
        kind = "dec" if d < 0 else "inc"
        st.button(f"{d:+,}".replace("-", "−"), key=f"{kind}_{key}_{abs(d)}", on_click=_adjust,
                  args=(key, d, lo, hi, step), width="stretch")

    # st.columns はスマホ幅で縦に積まれてしまうため、折り返さない横並びの入れ物にする（幅の配分は ui.py の CSS）
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"stepper_{key}"):
        _btn(-big)
        _btn(-small)
        st.number_input(label, min_value=lo, max_value=hi, step=step, format="%d", key=key,
                        label_visibility="collapsed", on_change=_on_type, args=(key, lo, hi, step))
        _btn(small)
        _btn(big)
    return int(st.session_state[key])
