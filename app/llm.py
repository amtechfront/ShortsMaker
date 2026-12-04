"""
Integração com provedores de IA (LLM).

Cria ProviderRotator a partir das configurações do projeto (.env + settings.json),
mantendo compatibilidade com o sistema existente de rotação de chaves da NVIDIA.
"""
import os
from typing import Optional

from app import config
from app import settings as app_settings
from app.providers import ProviderConfig, ProviderRotator


def build_providers_from_env() -> list[ProviderConfig]:
    """
    Constrói a lista de provedores a partir das variáveis de ambiente.

    Suporta:
    - GLM_API_KEY / GLM_API_BASE / GLM_MODEL (NVIDIA padrão)
    - GLM_API_KEY_2, GLM_API_BASE_2, GLM_MODEL_2 (segunda chave)
    - GLM_API_KEY_3, GLM_API_BASE_3, GLM_MODEL_3 (terceira chave)
    - OPENAI_API_KEY, OPENAI_MODEL (OpenAI oficial)
    - GROQ_API_KEY, GROQ_MODEL (Groq)
    - OPENROUTER_API_KEY, OPENROUTER_MODEL (OpenRouter)
    """
    providers = []

    # --- NVIDIA / Google (chaves 1 a 3, compatível com settings existente) ---
    for i in range(1, 4):
        key = os.getenv(f"GLM_API_KEY_{i}") or (os.getenv("GLM_API_KEY") if i == 1 else "")
        if not key:
            continue
        base = os.getenv(f"GLM_API_BASE_{i}") or os.getenv("GLM_API_BASE", "https://integrate.api.nvidia.com/v1")
        model = os.getenv(f"GLM_MODEL_{i}") or os.getenv("GLM_MODEL", "z-ai/glm-5.3-flash")
        is_google = "googleapis" in base or "google.com" in base
        providers.append(ProviderConfig(
            name=f"Google {i}" if is_google else f"NVIDIA {i}",
            provider="google" if is_google else "nvidia",
            api_key=key,
            model=model,
            base_url=base,
            is_google=is_google,
        ))

    # --- OpenAI oficial ---
    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        providers.append(ProviderConfig(
            name="OpenAI",
            provider="openai",
            api_key=openai_key,
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            base_url="https://api.openai.com/v1",
        ))

    # --- Groq ---
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        providers.append(ProviderConfig(
            name="Groq",
            provider="groq",
            api_key=groq_key,
            model=os.getenv("GROQ_MODEL", "llama-3.1-70b-versatile"),
            base_url="https://api.groq.com/openai/v1",
        ))

    # --- OpenRouter ---
    or_key = os.getenv("OPENROUTER_API_KEY")
    if or_key:
        providers.append(ProviderConfig(
            name="OpenRouter",
            provider="openrouter",
            api_key=or_key,
            model=os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-70b"),
            base_url="https://openrouter.ai/api/v1",
        ))

    return providers


def build_providers_from_settings() -> list[ProviderConfig]:
    """
    Constrói provedores a partir do settings.json (chaves salvas pela interface web).
    Isso sobrespõe/complementa as variáveis de ambiente.
    """
    providers = []
    settings = app_settings.load_settings()

    api_keys = settings.get("api_keys", [])
    api_key_models = settings.get("api_key_models", [])
    default_model = settings.get("model", "z-ai/glm-5.3-flash")

    for i, key in enumerate(api_keys):
        if not key:
            continue
        model = (api_key_models[i] if i < len(api_key_models) else "") or default_model or "z-ai/glm-5.3-flash"
        is_google = "googleapis" in config.GLM_API_BASE or "google.com" in config.GLM_API_BASE
        providers.append(ProviderConfig(
            name=f"Google Chave {i + 1}" if is_google else f"NVIDIA Chave {i + 1}",
            provider="google" if is_google else "nvidia",
            api_key=key,
            model=model,
            base_url=config.GLM_API_BASE,
            is_google=is_google,
        ))

    return providers


def build_rotator(timeout: float = 90.0) -> ProviderRotator:
    """
    Cria o rotator de provedores.

    Prioridade: variaveis de ambiente (.env) primeiro, depois settings.json
    (interface web). Isso garante que o .env -- que eh a configuracao padrao
    do projeto -- seja respeitado, e nao sobrescrito acidentalmente por
    valores parciais ou invalidos salvos na tela de Configuracoes.
    """
    # 1. .env tem prioridade (configuracao padrao do projeto)
    providers = build_providers_from_env()

    # 2. Se nao tiver nada configurado no .env, cai pro settings.json
    if not providers:
        providers = build_providers_from_settings()

    if not providers:
        raise RuntimeError(
            "Nenhum provedor de IA configurado. "
            "Defina GLM_API_KEY no .env ou adicione chaves em Configuracoes -> API."
        )

    return ProviderRotator(providers, timeout=timeout)
