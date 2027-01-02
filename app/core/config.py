from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_NAME: str = "GANSEKOU"
    APP_ENV: str = "development"
    BACKEND_URL: str = "https://api.gansekou.com"
    DATABASE_URL: str
    SECRET_KEY: str = "change-me"
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000,https://app.gansekou.com"
    UPLOAD_DIR: str = "uploads"
    FIREBASE_CREDENTIALS_PATH: str | None = None
    FIREBASE_CREDENTIALS_JSON: str | None = None
    FIREBASE_PROJECT_ID: str | None = None
    FIREBASE_CLIENT_EMAIL: str | None = None
    FIREBASE_PRIVATE_KEY: str | None = None
    FIREBASE_STORAGE_BUCKET: str | None = None
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "deepseek-chat"
    OPENAI_BASE_URL: str = "https://api.deepseek.com"
    CAMPAY_BASE_URL: str = "https://demo.campay.net/api"
    CAMPAY_APP_ID: str | None = None
    CAMPAY_TOKEN: str | None = None
    CAMPAY_WEBHOOK_KEY: str | None = None
    R2_ACCOUNT_ID: str
    R2_BUCKET_NAME: str
    R2_ACCESS_KEY_ID: str
    R2_SECRET_ACCESS_KEY: str
    R2_ENDPOINT: str
    MONETBIL_SERVICE_KEY: str = ""
    MONETBIL_SERVICE_SECRET: str = ""
    
    MONETBIL_RETURN_URL: str = ""
    MONETBIL_NOTIFY_URL: str = ""

    WHATSAPP_BUSINESS_NUMBER: str = "237640718108"

    # ========================================================
    # GANSEKOU AI MARKETING - WHATSAPP CLOUD API
    # ========================================================

    WHATSAPP_CLOUD_API_ACCESS_TOKEN: str = ""
    WHATSAPP_CLOUD_API_PHONE_NUMBER_ID: str = ""
    WHATSAPP_CLOUD_API_WABA_ID: str = ""
    WHATSAPP_CLOUD_API_APP_SECRET: str = ""
    WHATSAPP_WEBHOOK_VERIFY_TOKEN: str = ""
    WHATSAPP_CLOUD_API_VERSION: str = "v27.0"
    MARKETING_WHATSAPP_ENABLED: bool = False

    # Meta Page messaging: Facebook Messenger et Instagram lié à la Page.
    META_PAGE_ID: str = ""
    META_PAGE_ACCESS_TOKEN: str = ""
    # Instagram professional account linked to META_PAGE_ID.
    META_INSTAGRAM_ACCOUNT_ID: str = ""
    MARKETING_MESSENGER_ENABLED: bool = False
    MARKETING_INSTAGRAM_ENABLED: bool = False
    MARKETING_INSTAGRAM_DEFAULT_IMAGE_URL: str = ""
    MARKETING_FACEBOOK_ENABLED: bool = False
    # Publication multi-réseaux (indépendant des webhooks de messagerie).
    MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED: bool = False
    MARKETING_WHATSAPP_TEMPLATE_NAME: str = ""
    MARKETING_WHATSAPP_TEMPLATE_LANGUAGE: str = "fr"
    MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE: bool = False

    # PayPal Checkout
    PAYPAL_CLIENT_ID: str = ""
    PAYPAL_CLIENT_SECRET: str = ""
    PAYPAL_BASE_URL: str = "https://api-m.sandbox.paypal.com"

    PAYPAL_CURRENCY: str = "EUR"
    PAYPAL_XAF_PER_EUR: str = "655.957"

    PAYPAL_RETURN_URL: str = (
        "https://api.gansekou.com/api/v1/payments/paypal/return"
    )

    PAYPAL_CANCEL_URL: str = (
        "https://api.gansekou.com/api/v1/payments/paypal/cancel"
    )

    # ========================================================
    # CHARIOW CHECKOUT
    # ========================================================

    CHARIOW_API_BASE_URL: str = "https://api.chariow.com/v1"
    # URL centrale de la boutique Chariow
    BOUTIQUE_URL: str = "https://pqibdnil.mychariow.shop"

    CHARIOW_API_KEY: str = ""

    CHARIOW_PULSE_SECRET: str = ""

    CHARIOW_REDIRECT_URL: str = ""

    # ========================================================
    # GANSEKOU AI MARKETING - TELEGRAM
    # ========================================================

    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BOT_USERNAME: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""

    MARKETING_ADMIN_TELEGRAM_CHAT_IDS: str = ""

    # Seul canal où les campagnes automatiques peuvent être publiées.
    MARKETING_TELEGRAM_CHANNEL: str = "@gansekou"

    # ========================================================
    # GANSEKOU AI MARKETING - INTELLIGENCE ARTIFICIELLE
    # ========================================================

    MARKETING_AI_ENABLED: bool = False
    MARKETING_AI_API_KEY: str = ""
    MARKETING_AI_MODEL: str = "deepseek-chat"
    MARKETING_AI_BASE_URL: str = "https://api.deepseek.com"
    MARKETING_DAILY_AUTOPUBLISH_ENABLED: bool = False

    # Désactivé jusqu'à la configuration du webhook
    MARKETING_TELEGRAM_ENABLED: bool = False

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql://", 1)
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
