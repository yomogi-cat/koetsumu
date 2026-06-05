"""アプリ設定（環境変数の読み込みと起動時 fail-fast 検証）。

`.env`（サーバ側のみ）から設定を読み込む。必須キー（GEMINI_API_KEY /
AMIVOICE_APPKEY）が欠落していれば、明確なメッセージで即終了する。
"""

from __future__ import annotations

import sys

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 起動時に存在を必須とする環境変数（設計書 §11）。
REQUIRED_KEYS: tuple[str, ...] = ("GEMINI_API_KEY", "AMIVOICE_APPKEY")


class Settings(BaseSettings):
    """`.env` / 環境変数から読み込むアプリ設定。

    フィールド名は環境変数名に case-insensitive で対応する
    （例: `gemini_api_key` ← `GEMINI_API_KEY`）。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # === 必須 ===
    gemini_api_key: str
    amivoice_appkey: str

    # === 任意（既定値あり、設計書 §11） ===
    gemini_model: str = "gemini-2.5-flash"
    amivoice_ws_endpoint: str = ""
    amivoice_engine: str = ""
    db_path: str = "./data/interview_trainer.db"
    max_turns: int = 5
    save_recordings: bool = False
    host: str = "127.0.0.1"
    port: int = 8000

    @field_validator("amivoice_ws_endpoint", "amivoice_engine", mode="before")
    @classmethod
    def _ignore_inline_comment(cls, value: object) -> object:
        """`.env` の空値行でインラインコメント（`# ...`）が値として混入するのを無害化する。

        dotenv パーサは `KEY=  # comment` のような空値行でコメント部分を値として
        拾うことがある。`#` 始まりの値は「未設定」とみなし、既定値へフォールバックさせる。
        """
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("#"):
                return ""
        return value


def load_settings(**overrides: object) -> Settings:
    """設定を読み込む。必須キー欠落なら明確なメッセージで即終了（fail-fast）。

    `overrides` は `Settings()` にそのまま渡す（テストで `_env_file=None`
    を指定して `.env` 読み込みを無効化するなどに使う）。
    """
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        missing = sorted(
            {str(err["loc"][0]).upper() for err in exc.errors() if err.get("type") == "missing"}
        )
        if missing:
            keys = ", ".join(missing)
            print(
                f"[config] 必須の環境変数が未設定です: {keys}\n"
                f"         .env.example を .env にコピーし、値を設定してください。",
                file=sys.stderr,
            )
        else:
            print(f"[config] 設定の検証に失敗しました:\n{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
