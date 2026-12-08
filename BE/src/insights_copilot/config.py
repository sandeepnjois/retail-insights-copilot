"""All runtime settings, read once from the environment / repo-root .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BE_ROOT = Path(__file__).resolve().parents[2]      # .../BE
REPO_ROOT = BE_ROOT.parent                         # the repo root
load_dotenv(REPO_ROOT / ".env")


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    # Postgres (admin = schema owner; agent_ro = least-privilege role used for LLM-generated SQL, RLS applies)
    pg_host: str = os.getenv("POSTGRES_HOST", "localhost")
    pg_port: int = _int("POSTGRES_PORT", 5433)
    pg_db: str = os.getenv("POSTGRES_DB", "insights_copilot")
    pg_user: str = os.getenv("POSTGRES_USER", "copilot_admin")
    pg_password: str = os.getenv("POSTGRES_PASSWORD", "")
    pg_agent_user: str = os.getenv("POSTGRES_AGENT_USER", "copilot_agent_ro")
    pg_agent_password: str = os.getenv("POSTGRES_AGENT_PASSWORD", "")

    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6380/0")

    # LLM gateway (OpenAI-compatible; same setup as the ai_engineering project)
    llm_api_key: str = os.getenv("LLM_GATEWAY_API_KEY", "")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.llmgateway.io/v1")
    llm_model: str = os.getenv("LLM_MODEL_ID", "openai/gpt-4.1")
    # Follow-up question suggestions (a short, cheap call after each answer); defaults to the chat model
    suggest_model: str = os.getenv("SUGGEST_MODEL_ID", "") or os.getenv("LLM_MODEL_ID", "openai/gpt-4.1")
    # Models a user may pick for a chat turn (composer drop-down): a YAML catalog (id, label, group, price), relative
    # to BE/ unless absolute; LLM_MODEL_ID is always offered and is the default. scripts/sync_chat_models.py builds it.
    chat_models_file: str = os.getenv("CHAT_MODELS_FILE", "config/chat_models.yaml")
    embedding_model: str = os.getenv("EMBEDDING_MODEL_ID", "openai/text-embedding-3-small")
    embedding_dims: int = _int("EMBEDDING_DIMS", 1536)
    stt_model: str = os.getenv("STT_MODEL_ID", "grok-stt-1-0")          # speech -> text
    tts_model: str = os.getenv("TTS_MODEL_ID", "gemini-3.8-flash-lite-tts")   # text -> speech
    tts_voice: str = os.getenv("TTS_VOICE", "Leda")
    tts_instructions: str = os.getenv("TTS_INSTRUCTIONS", "Speak in a warm, business friendly tone")
    # Read-aloud voices a user may pick in Settings (TTS_VOICE stays the default)
    tts_voices: str = os.getenv("TTS_VOICES", "Leda,Kore,Aoede,Zephyr,Puck,Charon,Fenrir,Orus")
    # mp3 | wav. Empty = per model: Gemini speech models only return wav / pcm, others mp3 (smaller)
    tts_format: str = os.getenv("TTS_FORMAT", "")

    # Voice mode (the gateway's OpenAI-compatible realtime WebSocket): the model transcribes what the user says,
    # which is sent to the chat as their message, and reads the chat's answers aloud. One fixed voice.
    voice_agent_model: str = os.getenv("VOICE_AGENT_MODEL", "grok-voice-3-0")       # empty = live voice off
    voice_agent_voice: str = os.getenv("VOICE_AGENT_VOICE", "Liora")
    voice_agent_voices: str = os.getenv("VOICE_AGENT_VOICES", "Liora,Ara,Altair,Atlas,Aurora,Carina,Castor,Celeste,Cosmo")    # pickable in Settings
    voice_agent_usd_per_minute: float = float(os.getenv("VOICE_AGENT_USD_PER_MINUTE", "0.08"))   # connected time
    voice_agent_max_minutes: int = _int("VOICE_AGENT_MAX_MINUTES", 15)

    @property
    def realtime_url(self) -> str:
        return self.llm_base_url.rstrip("/").replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/realtime"

    @property
    def tts_audio_format(self) -> str:
        return self.tts_format or ("wav" if self.tts_model.startswith("gemini") else "mp3")

    # Service-to-service trust (API -> A2A agents -> MCP servers)
    internal_token: str = os.getenv("INTERNAL_SERVICE_TOKEN", "")

    # Service ports
    api_port: int = _int("API_PORT", 8010)
    mcp_tenant_port: int = _int("MCP_TENANT_DATA_PORT", 8101)
    mcp_knowledge_port: int = _int("MCP_KNOWLEDGE_PORT", 8102)
    a2a_data_port: int = _int("A2A_DATA_ANALYST_PORT", 9101)
    a2a_knowledge_port: int = _int("A2A_KNOWLEDGE_ADVISOR_PORT", 9102)
    a2a_viz_port: int = _int("A2A_VIZ_DESIGNER_PORT", 9103)

    # Conversation continuity
    chat_context_messages: int = _int("CHAT_CONTEXT_MESSAGES", 5)
    chat_context_ttl_seconds: int = _int("CHAT_CONTEXT_TTL_SECONDS", 5 * 3600)

    # Observability: MLflow tracing (one trace per chat turn across API, A2A agents and MCP servers).
    # MLFLOW_TRACKING_URI= (empty) turns tracing off. The UI URL is the browser-facing address, if different.
    mlflow_tracking_uri: str = os.getenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5050")
    mlflow_experiment: str = os.getenv("MLFLOW_EXPERIMENT", "insights-copilot")
    mlflow_ui_url: str = os.getenv("MLFLOW_UI_URL", "")

    # Prompts: generic templates in the MLflow Prompt Registry (prompts/registry.py), resolved by alias.
    # PROMPT_ALIAS=latest serves every saved version immediately; `production` needs an explicit promotion.
    prompt_namespace: str = os.getenv("PROMPT_NAMESPACE", "copilot")
    prompt_alias: str = os.getenv("PROMPT_ALIAS", "production")
    prompt_cache_seconds: int = _int("PROMPT_CACHE_SECONDS", 60)

    # Use-case pack: everything domain-specific (profile, tenant data + DDL, KPIs, knowledge documents, personas,
    # driver trees, eval set) lives in usecases/<USECASE>/ (or USECASE_DIR). The platform code reads it through
    # usecase.py and never names a domain itself. See usecases/README.md.
    usecase: str = os.getenv("USECASE", "")        # empty: the only pack in usecases/
    usecase_dir_override: str = os.getenv("USECASE_DIR", "")
    # Session context: user + persona + use-case prompt variables, built at sign-in and kept in Redis
    session_context_ttl_seconds: int = _int("SESSION_CONTEXT_TTL_SECONDS", 8 * 3600)

    # Sign-in (accounts/). SIGNUP_CODE empty = self sign-up closed (admins can still add users).
    signup_code: str = os.getenv("SIGNUP_CODE", "")
    auth_session_days: int = _int("AUTH_SESSION_DAYS", 7)
    # Sign in with Google (accounts/google.py): both empty = off. Offered on the local UI and https://<SHARE_HOSTS>.
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    share_hosts: str = os.getenv("SHARE_HOSTS", "") or os.getenv("SHARE_HOST", "")

    # Daily credits (accounts/credits.py): every LLM call is priced from LLM_PRICING and charged to the user.
    # Default 5 credits/day at $0.05 each = $0.25/day. Prices are USD per 1M tokens "input/output".
    credits_per_day: float = float(os.getenv("CREDITS_PER_DAY", "5"))
    usd_per_credit: float = float(os.getenv("USD_PER_CREDIT", "0.05"))
    llm_pricing: str = os.getenv("LLM_PRICING", "openai/gpt-4.1-mini=0.40/1.60,openai/gpt-4.1=2.00/8.00,"
                                                "openai/gpt-4.1-nano=0.10/0.40,openai/gpt-4o-mini=0.15/0.60")
    llm_price_default: str = os.getenv("LLM_PRICE_DEFAULT", "2.00/8.00")    # unknown model: priced high, not free

    # Guardrails
    sql_row_limit: int = _int("SQL_ROW_LIMIT", 500)
    sql_timeout_ms: int = _int("SQL_TIMEOUT_MS", 10000)
    # Verified queries: matches below this cosine similarity are not offered to the Data Analyst
    verified_min_similarity: float = float(os.getenv("VERIFIED_QUERY_MIN_SIMILARITY", "0.6"))
    verified_matches: int = _int("VERIFIED_QUERY_MATCHES", 3)
    # Semantic answer cache (first questions of chats). A hit also needs identical distinguishing terms.
    answer_cache_enabled: bool = os.getenv("ANSWER_CACHE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
    answer_cache_ttl_hours: int = _int("ANSWER_CACHE_TTL_HOURS", 24)
    answer_cache_min_similarity: float = float(os.getenv("ANSWER_CACHE_MIN_SIMILARITY", "0.9"))

    # User uploads: S3-compatible object store (RustFS locally; MinIO / AWS S3 work unchanged)
    s3_endpoint: str = os.getenv("S3_ENDPOINT", "http://127.0.0.1:9000")
    s3_access_key: str = os.getenv("S3_ACCESS_KEY", "copilot-local-access")
    s3_secret_key: str = os.getenv("S3_SECRET_KEY", "copilot-local-secret-change-me")
    s3_region: str = os.getenv("S3_REGION", "us-east-1")
    s3_bucket: str = os.getenv("S3_UPLOADS_BUCKET", "insights-copilot-uploads")
    upload_max_mb: int = _int("UPLOAD_MAX_MB", 25)
    uploads_per_conversation: int = _int("UPLOADS_PER_CONVERSATION", 10)
    mcp_docs_port: int = _int("MCP_USER_DOCS_PORT", 8103)
    a2a_doc_port: int = _int("A2A_DOC_ANALYST_PORT", 9104)

    # Generated outputs (documents, decks, spreadsheets, images): Report Builder agent + outputs MCP server.
    # Files go to the same object store as uploads, under tenants/{t}/users/{u}/outputs/.
    mcp_outputs_port: int = _int("MCP_OUTPUTS_PORT", 8104)
    a2a_report_port: int = _int("A2A_REPORT_BUILDER_PORT", 9105)
    # Image generation (OpenAI-compatible /images/generations on the same gateway). Empty = images off.
    image_model: str = os.getenv("IMAGE_MODEL_ID", "z-image-turbo")
    image_price_usd: float = float(os.getenv("IMAGE_PRICE_USD", "0.04"))   # charged when the gateway reports no cost
    images_per_turn: int = _int("IMAGES_PER_TURN", 3)
    output_max_slides: int = _int("OUTPUT_MAX_SLIDES", 20)

    # Predictive models (forecasts, what-if scenarios): hosted outside the copilot, registered on the admin screen
    # (app.models) and run by the Scenario Analyst agent through the models MCP server.
    mcp_models_port: int = _int("MCP_MODELS_PORT", 8105)
    a2a_scenario_port: int = _int("A2A_SCENARIO_ANALYST_PORT", 9106)
    # A use-case pack's reference model host (usecases/<name>/model_host), started with the backend for local use;
    # 0 = don't start it
    model_host_port: int = _int("MODEL_HOST_PORT", 8201)

    # KPI driver trees (diagnosis blueprints): registered in app.driver_trees, walked by the Diagnostic Analyst agent
    # through the diagnostics MCP server for why-questions.
    mcp_diagnostics_port: int = _int("MCP_DIAGNOSTICS_PORT", 8106)
    a2a_diagnostic_port: int = _int("A2A_DIAGNOSTIC_ANALYST_PORT", 9107)

    # Alerts (alerts/): governed rules people set in chat, checked by the alert scheduler (alerts/worker.py, its own
    # process; its port only serves /health) and delivered in-app, by email and to chat-channel webhooks.
    alerts_enabled: bool = os.getenv("ALERTS_ENABLED", "true").lower() in ("1", "true", "yes", "on")
    alerts_port: int = _int("ALERTS_SCHEDULER_PORT", 8107)
    alerts_tick_seconds: int = _int("ALERTS_TICK_SECONDS", 60)          # how often the scheduler looks for due work
    alerts_run_hour: int = _int("ALERTS_RUN_HOUR", 7)                   # local hour (owner's timezone) of scheduled checks
    alerts_weekly_day: int = _int("ALERTS_WEEKLY_DAY", 0)               # weekly checks: 0 = Monday ... 6 = Sunday
    alerts_per_user: int = _int("ALERTS_PER_USER", 25)                  # rules one workspace may have
    alerts_diagnose: bool = os.getenv("ALERTS_DIAGNOSE", "true").lower() in ("1", "true", "yes", "on")
    # Links in emails and chat messages point here (the web app)
    app_url: str = os.getenv("APP_URL", "http://localhost:5173")
    # Email (SMTP). Empty SMTP_HOST = no email channel. Local: the compose `mail` service (Mailpit) on :1025.
    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = _int("SMTP_PORT", 587)
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_starttls: bool = os.getenv("SMTP_STARTTLS", "true").lower() in ("1", "true", "yes", "on")
    smtp_from: str = os.getenv("SMTP_FROM", "")
    # Chat-channel webhooks people may post alerts to (https only; `*.` = any subdomain). Teams hosts get an
    # Adaptive Card, the rest a {"text": ...} message (Slack, Google Chat and most others accept it).
    alert_webhook_hosts: str = os.getenv("ALERT_WEBHOOK_HOSTS", "hooks.slack.com,chat.googleapis.com,"
                                         "*.webhook.office.com,*.logic.azure.com,*.environment.api.powerplatform.com")

    @property
    def email_enabled(self) -> bool:
        """Whether alert emails can be sent (SMTP_HOST and SMTP_FROM are set)."""
        return bool(self.smtp_host and self.smtp_from)

    @property
    def usecase_dir(self) -> Path:
        """The active use-case pack folder."""
        if self.usecase_dir_override:
            p = Path(self.usecase_dir_override)
            return p if p.is_absolute() else REPO_ROOT / p
        if self.usecase:
            return REPO_ROOT / "usecases" / self.usecase
        packs = sorted(p.parent for p in (REPO_ROOT / "usecases").glob("*/usecase.yaml"))
        if len(packs) != 1:
            raise RuntimeError(f"Set USECASE to one of: {', '.join(p.name for p in packs) or '(no packs in usecases/)'}")
        return packs[0]

    @property
    def mcp_tenant_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_tenant_port}/mcp"

    @property
    def mcp_knowledge_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_knowledge_port}/mcp"

    @property
    def mcp_docs_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_docs_port}/mcp"

    @property
    def mcp_outputs_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_outputs_port}/mcp"

    @property
    def mcp_models_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_models_port}/mcp"

    @property
    def mcp_diagnostics_url(self) -> str:
        return f"http://127.0.0.1:{self.mcp_diagnostics_port}/mcp"

    @property
    def a2a_agent_urls(self) -> dict[str, str]:
        return {"data_analyst": f"http://127.0.0.1:{self.a2a_data_port}",
                "knowledge_advisor": f"http://127.0.0.1:{self.a2a_knowledge_port}",
                "document_analyst": f"http://127.0.0.1:{self.a2a_doc_port}",
                "viz_designer": f"http://127.0.0.1:{self.a2a_viz_port}",
                "report_builder": f"http://127.0.0.1:{self.a2a_report_port}",
                "scenario_analyst": f"http://127.0.0.1:{self.a2a_scenario_port}",
                "diagnostic_analyst": f"http://127.0.0.1:{self.a2a_diagnostic_port}"}

    def pg_conninfo(self, role: str = "admin", app: str = "insights-copilot") -> str:
        from psycopg.conninfo import make_conninfo

        user, pw = ((self.pg_user, self.pg_password) if role == "admin"
                    else (self.pg_agent_user, self.pg_agent_password))
        return make_conninfo(host=self.pg_host, port=self.pg_port, dbname=self.pg_db,
                             user=user, password=pw, application_name=app)


@lru_cache
def settings() -> Settings:
    return Settings()
