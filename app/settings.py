"""
Configurações editáveis pela interface web (aba "API"): modelo e chaves da API.

Guardadas num arquivo JSON separado (settings.json), não no .env, pra poder ser
alterado em tempo real pela interface sem precisar reiniciar o servidor.

Suporta várias chaves (até 3) pra rotação automática: se uma chave travar
(rate limit, erro de autenticação, etc), o clip_selector passa pra próxima.

Cada chave pode ter um MODELO PRÓPRIO (opcional) -- útil quando as chaves são
de contas diferentes com liberação pra modelos diferentes na mesma API (ex.
NVIDIA integrate.api.nvidia.com: uma conta liberada pro z-ai/glm-5.3-flash, outra
só pro nvidia/nemotron-3-ultra). Se a chave não tiver modelo próprio definido,
usa o "Modelo padrão" geral.
"""
import json
from app import config

SETTINGS_FILE = config.BASE_DIR / "settings.json"
MAX_API_KEYS = 3


def _read_raw() -> dict:
    if SETTINGS_FILE.exists():
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"⚠️ Erro ao ler settings.json: {e}")
    return {}


def load_settings() -> dict:
    """Devolve as configurações atuais, com fallback pros valores do .env."""
    raw = _read_raw()

    api_keys = raw.get("api_keys")
    if not api_keys:
        # Compatibilidade com formato antigo (uma chave só) ou .env
        legacy = raw.get("api_key") or config.GLM_API_KEY or ""
        api_keys = [legacy] if legacy else []

    api_key_models = raw.get("api_key_models") or []

    # Garante sempre MAX_API_KEYS posições (algumas podem ser vazias) pra
    # facilitar preencher o formulário
    api_keys = (api_keys + [""] * MAX_API_KEYS)[:MAX_API_KEYS]
    api_key_models = (api_key_models + [""] * MAX_API_KEYS)[:MAX_API_KEYS]

    return {
        "api_keys": api_keys,
        "api_key_models": api_key_models,
        "model": raw.get("model") or config.GLM_MODEL or "",
    }


def save_settings(api_keys: list[str] | None = None, model: str | None = None, api_key_models: list[str] | None = None):
    """
    Salva as novas configurações. Campos vazios/None mantêm o valor atual
    (não sobrescreve com vazio sem querer).
    """
    current = _read_raw()

    if api_keys is not None:
        # Mantém o alinhamento posicional (índice = número da chave), sem
        # remover slots vazios do meio -- senão o modelo por chave desalinha.
        padded = (api_keys + [""] * MAX_API_KEYS)[:MAX_API_KEYS]
        current["api_keys"] = padded
        current.pop("api_key", None)  # remove formato antigo se existir

    if api_key_models is not None:
        padded_models = (api_key_models + [""] * MAX_API_KEYS)[:MAX_API_KEYS]
        current["api_key_models"] = [m.strip() for m in padded_models]

    if model:
        current["model"] = model.strip()

    SETTINGS_FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_settings()


def get_api_keys() -> list[str]:
    """Devolve só as chaves preenchidas (sem os espaços vazios de padding)."""
    return [k for k in load_settings()["api_keys"] if k]


def get_api_keys_with_models() -> list[tuple[str, str]]:
    """
    Devolve pares (chave, modelo) só das chaves preenchidas -- se a chave não
    tiver modelo próprio definido, usa o modelo padrão geral. É isso que o
    clip_selector usa de verdade pra rotacionar, pra cada chave chamar com o
    modelo certo pra ela.
    """
    settings = load_settings()
    default_model = settings["model"]
    pairs = []
    for key, key_model in zip(settings["api_keys"], settings["api_key_models"]):
        if key:
            pairs.append((key, key_model or default_model))
    return pairs


def get_model() -> str:
    return load_settings()["model"]


def masked_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return key[:4] + "•" * (len(key) - 8) + key[-4:]


def masked_api_keys() -> list[str]:
    """Versão mascarada de cada slot de chave, pra mostrar na tela sem expor os valores."""
    return [masked_key(k) for k in load_settings()["api_keys"]]
