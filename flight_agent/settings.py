from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://agent:agent@localhost:5433/flights"
    model: str = "ollama:qwen2.5:7b"
    ollama_url: str = "http://localhost:11434"

    flights_url: str = "http://localhost:9001/mcp"
    bookings_url: str = "http://localhost:9002/mcp"
    rules_url: str = "http://localhost:9003/mcp"
    payments_url: str = "http://localhost:9004/mcp"

    private_key_path: str = "keys/private.pem"
    public_key_path: str = "keys/public.pem"

    # above these amounts, in rupees, a manager has to say yes
    refund_limit: int = 10000
    extra_fare_limit: int = 5000

    # a worker that stays silent this long is treated as dead
    lease_seconds: int = 20

    # how many chats one copy of the app works on at once; the others wait in line
    max_runs: int = 20

    # for the demo that kills the app right after money moved
    crash_after_payment: bool = False


settings = Settings()
