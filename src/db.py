"""Supabase への接続と、ニックネーム＋パスワード（数字4桁）の登録・ログイン。

担当：トップ画面（岩間）。好き度（likes）と自作レシピ（user_recipes）の保存関数は、
それぞれの担当者がこのファイルに追加する（接続は get_client() を使う）。

Secrets（.streamlit/secrets.toml または Streamlit Community Cloud の Secrets）に必要な値:
    [supabase]  url, key      ← key は service_role。サーバー側だけで使い、GitHub に上げない
    [auth]      pepper        ← パスワードのハッシュに混ぜる秘密の値（長いランダム文字列）

注意：4桁の数字は総当たりに弱い。ロック（5回失敗で10分）と salt＋pepper のハッシュで
「気軽ななりすまし」を防ぐ程度の強さで、本格的な認証ではない。個人情報は扱わない前提。
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

import streamlit as st

# supabase ライブラリがない環境でもアプリが起動するよう、読み込みに失敗しても止めない
try:
    from supabase import create_client
except ImportError:  # ライブラリ未インストールでも画面は動かす（登録なしで使える）
    create_client = None

MAX_FAILS = 5          # 連続失敗の上限
LOCK_MINUTES = 10      # ロック時間（仮案）
NICKNAME_MAX = 20
PBKDF2_ROUNDS = 200_000
_PIN_RE = re.compile(r"[0-9]{4}")  # \d は全角数字も通すので使わない

UNAVAILABLE_MSG = "データベースに接続できませんでした。「登録なし」で続けられます。"


# ---------- 接続 ----------
@st.cache_resource
def _make_client(url: str, key: str):
    """Supabase に接続するクライアントを作る（get_client が1回だけ呼ぶ）。"""
    return create_client(url, key)


def get_client():
    """Supabase クライアント。使えないときは None。"""
    if create_client is None:
        return None
    try:
        sb = st.secrets["supabase"]
        return _make_client(sb["url"], sb["key"])
    except Exception:
        return None


def _pepper() -> str | None:
    """パスワードのハッシュに混ぜる秘密の文字列（Secrets の auth.pepper）。設定がなければ None。"""
    try:
        return st.secrets["auth"]["pepper"]
    except Exception:
        return None


def is_available() -> bool:
    """登録・ログインに必要な設定（接続情報と pepper）がそろっているか。"""
    return get_client() is not None and _pepper() is not None


def unavailable_reason() -> str | None:
    """is_available() が False のときの原因を短い日本語で返す（秘密の値は含めない）。使えるなら None。"""
    if create_client is None:
        return ("supabase ライブラリを読み込めません。今動いている Python にインストールされていない可能性があります。"
                "仮想環境（.venv）を有効にして、`pip install -r requirements.txt` のあと `streamlit run app.py` を実行してください。")
    try:
        sb = st.secrets["supabase"]
        url, key = sb["url"], sb["key"]
    except Exception:
        return ("Secrets の [supabase] url / key を読み込めません。secrets.toml は、streamlit run を実行した"
                "フォルダの .streamlit/ から読まれます。G3_project フォルダで実行しているか確認してください。")
    try:
        _make_client(url, key)
    except Exception as e:  # メッセージにキーが入る可能性があるので、例外の種類だけを示す
        return f"Supabase のクライアントを作れませんでした（{type(e).__name__}）。url と key の値を確認してください。"
    if _pepper() is None:
        return "Secrets の [auth] pepper を読み込めません。"
    return None


# ---------- 入力の検証 ----------
def normalize_nickname(raw: str | None) -> str:
    """ニックネームの前後の空白を取り除く（None は空文字にする）。"""
    return (raw or "").strip()


def validate_nickname(nick: str) -> str | None:
    """ニックネームの長さを確かめる。問題があれば画面に出すメッセージ、なければ None を返す。"""
    if not 1 <= len(nick) <= NICKNAME_MAX:
        return f"ニックネームは1〜{NICKNAME_MAX}文字で入力してください。"
    return None


def validate_pin(pin: str | None) -> str | None:
    """パスワードが半角数字4桁かを確かめる。問題があれば画面に出すメッセージ、なければ None を返す。"""
    if not pin or not _PIN_RE.fullmatch(pin):
        return "パスワードは半角の数字4桁で入力してください。"
    return None


# ---------- ハッシュ ----------
def _hash_pin(pin: str, salt_hex: str, pepper: str) -> str:
    """利用者ごとの salt と Secrets の pepper を混ぜたハッシュ。平文は保存しない。"""
    return hashlib.pbkdf2_hmac(
        "sha256", pin.encode(), bytes.fromhex(salt_hex) + pepper.encode(), PBKDF2_ROUNDS
    ).hex()


def _is_duplicate(e: Exception) -> bool:
    """例外が「すでに同じ値がある」（PostgreSQL のエラーコード 23505）によるものかを判定する。"""
    text = str(e).lower()
    return getattr(e, "code", None) == "23505" or "23505" in text or "duplicate key" in text


def _parse_ts(value: str | None) -> datetime | None:
    """データベースの日時の文字列（末尾が Z の UTC）を datetime にする。空なら None。"""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------- 登録・ログイン ----------
def register(nickname: str, pin: str) -> tuple[bool, str]:
    """新規登録。重複は「確認してから追加」ではなく、追加を試みて主キー制約の失敗で判定する。"""
    nick = normalize_nickname(nickname)
    err = validate_nickname(nick) or validate_pin(pin)
    if err:
        return False, err
    if not is_available():
        return False, UNAVAILABLE_MSG
    salt = secrets.token_hex(16)
    try:
        get_client().table("nicknames").insert(
            {"nickname": nick, "salt": salt, "pass_hash": _hash_pin(pin, salt, _pepper())}
        ).execute()
    except Exception as e:
        if _is_duplicate(e):
            return False, "このニックネームは使われています。別の名前にしてください。"
        return False, UNAVAILABLE_MSG
    return True, "登録しました。"


def login(nickname: str, pin: str) -> tuple[bool, str]:
    """ログイン。連続5回失敗で10分ロック（DBに保存するので再読み込みでは解除されない）。"""
    nick = normalize_nickname(nickname)
    err = validate_nickname(nick) or validate_pin(pin)
    if err:
        return False, err
    if not is_available():
        return False, UNAVAILABLE_MSG
    wrong = "ニックネームまたはパスワードが違います。"
    try:
        table = get_client().table("nicknames")
        rows = table.select("*").eq("nickname", nick).limit(1).execute().data
        if not rows:
            return False, wrong
        row = rows[0]

        now = datetime.now(timezone.utc)
        try:
            locked_until = _parse_ts(row.get("locked_until"))
        except ValueError:  # 読み取れないときはロック扱い（安全側）
            return False, "現在ログインできません。しばらくしてからやり直してください。"
        if locked_until and locked_until > now:
            minutes = int((locked_until - now).total_seconds() // 60) + 1
            return False, f"失敗が続いたためロック中です。約{minutes}分後にやり直してください。"

        expected = _hash_pin(pin, row["salt"], _pepper())
        if hmac.compare_digest(expected, row["pass_hash"]):
            if row.get("failed_count") or row.get("locked_until"):
                table.update({"failed_count": 0, "locked_until": None}).eq("nickname", nick).execute()
            return True, "ログインしました。"

        fails = int(row.get("failed_count") or 0) + 1
        update = {"failed_count": fails}
        if fails >= MAX_FAILS:
            # 秒未満を切り捨てて保存し、返ってくる時刻の書式を安定させる
            until = (now + timedelta(minutes=LOCK_MINUTES)).replace(microsecond=0)
            update["locked_until"] = until.isoformat()
        table.update(update).eq("nickname", nick).execute()
        if fails >= MAX_FAILS:
            return False, f"{MAX_FAILS}回失敗したため{LOCK_MINUTES}分間ロックしました。"
        return False, f"{wrong}（あと{MAX_FAILS - fails}回でロック）"
    except Exception:
        return False, UNAVAILABLE_MSG


# ---------- 自作レシピ（user_recipes テーブル。担当：トップ／自作レシピ） ----------
MAX_RECIPES_PER_USER = 20  # 1人あたりの登録上限（容量対策。仮案）


def add_recipe(nickname: str, fields: dict) -> tuple[bool, str]:
    """自作レシピを登録する。fields は user_recipes の列名のdict（id・nickname・created_at は不要）。"""
    if not is_available():
        return False, UNAVAILABLE_MSG
    try:
        table = get_client().table("user_recipes")
        count = table.select("id", count="exact").eq("nickname", nickname).execute().count
        if count is not None and count >= MAX_RECIPES_PER_USER:
            return False, f"登録できるレシピは{MAX_RECIPES_PER_USER}件までです。不要なものを削除してください。"
        table.insert({**fields, "nickname": nickname}).execute()
    except Exception:
        return False, UNAVAILABLE_MSG
    return True, "登録しました。"


def list_my_recipes(nickname: str) -> list[dict] | None:
    """自分のレシピ一覧（新しい順）。接続できないときは None。"""
    if not is_available():
        return None
    try:
        res = (get_client().table("user_recipes").select("*").eq("nickname", nickname)
               .order("created_at", desc=True).execute())
        return res.data
    except Exception:
        return None


def set_recipe_public(nickname: str, recipe_id: int, is_public: bool) -> bool:
    """公開／非公開の切り替え。自分のレシピ（nickname 一致）だけが対象。"""
    if not is_available():
        return False
    try:
        get_client().table("user_recipes").update({"is_public": is_public}) \
            .eq("id", recipe_id).eq("nickname", nickname).execute()
        return True
    except Exception:
        return False


def delete_recipe(nickname: str, recipe_id: int) -> bool:
    """自分のレシピを削除する。"""
    if not is_available():
        return False
    try:
        get_client().table("user_recipes").delete().eq("id", recipe_id).eq("nickname", nickname).execute()
        return True
    except Exception:
        return False


def load_candidate_recipes(nickname: str | None, use_own: bool, use_public: bool) -> list[dict]:
    """提案・分析の候補に加えるレシピ（user_recipes の行のリスト）。

    use_own：ログイン中の自分のレシピ（公開・非公開とも）
    use_public：他の人の公開レシピ（自分の分は use_own 側で取るので除く）
    接続できないときは空リスト（候補なしで計算を続ける）。
    """
    if not is_available():
        return []
    rows: list[dict] = []
    try:
        table = get_client().table("user_recipes")
        if use_own and nickname:
            rows += table.select("*").eq("nickname", nickname).execute().data
        if use_public:
            q = table.select("*").eq("is_public", True)
            if nickname:
                q = q.neq("nickname", nickname)
            rows += q.execute().data
    except Exception:
        return []
    return rows


# ---------- 好き度（likes テーブル。書き込みは pages/2_好み登録.py、読み込みは提案ページ） ----------
def get_likes(nickname: str | None) -> dict[str, int]:
    """ログイン中の人の好き度 {recipe_id: 1〜5}。未ログイン・接続失敗・テーブル未作成のときは空。"""
    if not nickname or not is_available():
        return {}
    try:
        rows = get_client().table("likes").select("recipe_id,score").eq("nickname", nickname).execute().data
        return {r["recipe_id"]: int(r["score"]) for r in rows}
    except Exception:
        return {}


MAX_LIKES_PER_SAVE = 100  # 1回に保存できる件数の上限（誤操作・容量対策。仮案）


def save_likes(nickname: str, scores: dict[str, int]) -> tuple[bool, str]:
    """好き度を保存する（同じ recipe_id は上書き）。scores は {recipe_id: 1〜5}。"""
    if not nickname:
        return False, "ログインが必要です。"
    if not scores or len(scores) > MAX_LIKES_PER_SAVE:
        return False, "保存する好き度の件数が正しくありません。"
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for rid, score in scores.items():
        if not isinstance(rid, str) or not 1 <= len(rid) <= 50 or score not in (1, 2, 3, 4, 5):
            return False, "好き度の値が正しくありません。"
        rows.append({"nickname": nickname, "recipe_id": rid, "score": int(score), "updated_at": now})
    if not is_available():
        return False, UNAVAILABLE_MSG
    try:
        get_client().table("likes").upsert(rows, on_conflict="nickname,recipe_id").execute()
    except Exception:
        return False, UNAVAILABLE_MSG
    return True, "保存しました。"


# ---------- 献立の記録（meal_history テーブル。2026-11-27 追加） ----------
# 用途：提案ページの「この案にする」で選んだ献立を日付つきで保存し、翌日以降に
#       「昨日・一昨日に選んだ料理」を候補から外す（毎日同じ提案になる問題への対策）。
# テーブルは sql/schema_history.sql で作る。主キーは (nickname, served_date, slot)。


def today_jst():
    """日本時間の今日の日付（datetime.date）を返す。

    Community Cloud のサーバーは UTC で動くので、そのまま date.today() を使うと
    日本時間の 0〜9 時に前日の日付になる。UTC+9 時間の固定のずれで計算する
    （タイムゾーンのデータ tzdata がない環境でも動く。日本には夏時間がないので固定でよい）。
    """
    return datetime.now(timezone(timedelta(hours=9))).date()


def save_history(nickname: str, served_date, meals: list[dict]) -> tuple[bool, str]:
    """その日に選んだ献立を保存する。同じ日の記録はすべて置き換える。

    入力
      nickname: ログイン中のニックネーム（未ログインなら保存しない）。
      served_date: 献立の日付（datetime.date。ふつうは today_jst()）。
      meals: [{"slot": "lunch", "recipe_id": "R110", "name": "…"}, ...]。「朝食なし」の行は呼び出し側で除く。
    戻り値
      (成功したか, 画面に出すメッセージ)。DB に接続できない・テーブルがないときも例外は出さず False を返す。
    """
    if not nickname:
        return False, "ログインが必要です。"
    rows = []  # 保存する行
    for m in meals:
        rid, slot = str(m.get("recipe_id", "")), m.get("slot")
        # 値の検証（枠は3種類のどれか、recipe_id は1〜50文字。テーブルの check 制約と同じ）
        if slot not in ("morning", "lunch", "dinner") or not 1 <= len(rid) <= 50:
            return False, "献立の値が正しくありません。"
        rows.append({"nickname": nickname, "served_date": served_date.isoformat(), "slot": slot,
                     "recipe_id": rid, "name": str(m.get("name", ""))[:80]})  # 料理名は80文字まで
    if not is_available():
        return False, UNAVAILABLE_MSG
    try:
        t = get_client().table("meal_history")
        # 先にその日の記録を消してから入れ直す。上書き（upsert）だけだと、朝食ありの案から
        # 朝食なしの案に選び直したときに、古い朝の記録が残ってしまうため
        t.delete().eq("nickname", nickname).eq("served_date", served_date.isoformat()).execute()
        if rows:
            t.insert(rows).execute()
    except Exception:
        return False, "保存できませんでした。meal_history テーブル（sql/schema_history.sql）が作成済みか確認してください。"
    return True, "今日の献立として記録しました。"


def get_recent_recipe_ids(nickname: str | None, today, days: int) -> dict[str, str] | None:
    """直近 days 日（今日は含めない）に記録した料理を {recipe_id: 料理名} で返す。

    例：today=11/27, days=2 なら 11/25〜11/26 の記録。今日の分を含めないのは、
    今日選んだ案を出し直したときに、その料理が消えてしまわないようにするため。
    戻り値
      記録がなければ空の dict。未ログイン・接続失敗・テーブル未作成のときは None
      （呼び出し側で「除外できなかった」と表示するため、空と区別する）。
    """
    if not nickname or not is_available():
        return None
    try:
        start = (today - timedelta(days=days)).isoformat()  # 期間の初日（この日を含む）
        rows = (get_client().table("meal_history").select("recipe_id,name")
                .eq("nickname", nickname)
                .gte("served_date", start)               # start 以降
                .lt("served_date", today.isoformat())    # 今日より前（今日は含めない）
                .execute().data)
        return {r["recipe_id"]: r["name"] for r in rows}
    except Exception:
        return None
