"""
Rotação de provedores e modelos de IA.

Suporta múltiplos provedores (NVIDIA, OpenAI, Groq, OpenRouter, etc.) com
rotação automática round-robin. Quando um provedor falha (rate limit, erro
de autenticação, timeout), passa imediatamente para o próximo disponível.
"""
from dataclasses import dataclass
from typing import Optional

from openai import OpenAI


@dataclass
class ProviderConfig:
    """Configuração de um provedor de IA."""
    name: str                      # nome exibido (ex: "NVIDIA", "Google")
    provider: str                  # "nvidia", "openai", "groq", "openrouter", "google", ...
    api_key: str                   # chave da API
    model: str                     # modelo a ser usado
    base_url: str                  # URL base da API (compatível OpenAI, ou Google)
    is_google: bool = False        # se é a API do Google Gemini (formato diferente)
    enabled: bool = True           # se está ativo na rotação


class ProviderRotator:
    """
    Gerencia uma lista de provedores de IA e rotaciona entre eles.

    Quando uma chamada falha com rate limit (429) ou erro de autenticação,
    passa imediatamente para o próximo provedor habilitado, sem esperar
    o backoff completo no provedor que falhou.
    """

    def __init__(self, providers: list[ProviderConfig], timeout: float = 90.0):
        if not providers:
            raise RuntimeError(
                "Nenhum provedor de IA configurado. Adicione pelo menos um "
                "em Configurações → API."
            )
        self.providers = [p for p in providers if p.enabled]
        if not self.providers:
            raise RuntimeError("Nenhum provedor habilitado.")

        # Um client OpenAI por provedor (todas as APIs são OpenAI-compatible)
        self.clients = [
            OpenAI(base_url=p.base_url, api_key=p.api_key, timeout=timeout, max_retries=0)
            for p in self.providers
        ]
        self.current_index = 0

    @property
    def current(self) -> ProviderConfig:
        return self.providers[self.current_index]

    @property
    def current_client(self) -> OpenAI:
        return self.clients[self.current_index]

    @property
    def current_model(self) -> str:
        model = self.current.model or ""
        if not model:
            model = "z-ai/glm-5.3-flash"
        return model

    @property
    def current_is_google(self) -> bool:
        return bool(self.current.is_google)

    def rotate(self) -> None:
        """Avança para o próximo provedor (round-robin)."""
        if len(self.clients) > 1:
            old = self.current_index
            self.current_index = (self.current_index + 1) % len(self.clients)
            print(
                f"🔄 Rotacionando provedor de IA: "
                f"#{old + 1} ({self.providers[old].name} / {self.providers[old].model}) "
                f"→ #{self.current_index + 1} ({self.current.name} / {self.current_model})"
            )

    def has_multiple(self) -> bool:
        return len(self.clients) > 1

    def list_summary(self) -> list[dict]:
        """Devolve resumo de todos os provedores (pra exibir no frontend)."""
        return [
            {
                "index": i,
                "name": p.name,
                "provider": p.provider,
                "model": p.model,
                "base_url": p.base_url,
                "enabled": p.enabled,
                "active": i == self.current_index,
            }
            for i, p in enumerate(self.providers)
        ]
