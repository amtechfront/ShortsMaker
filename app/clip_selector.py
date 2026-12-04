"""
Usa a API do GLM 5.2 (via NVIDIA) pra ler a transcrição e escolher os melhores trechos
para virar shorts, retornando timestamps + justificativa.

Pra vídeos longos, a transcrição inteira num único prompt fica grande demais e a API
acaba estourando o tempo limite dela (erro 504). Pra evitar isso, a transcrição é
dividida em blocos de tempo (chunks) e cada bloco é analisado separadamente; os
resultados de todos os blocos são combinados no final.
"""
import json
import re
import time
import requests
from openai import (
    OpenAI, APIError, APIConnectionError, APITimeoutError,
    RateLimitError, AuthenticationError, PermissionDeniedError, NotFoundError,
)
from app import config
from app import settings as app_settings
from app.llm import build_rotator

# Modelo de fallback quando o modelo configurado (.env / settings) não existe
# na API da NVIDIA (erro 404). O z-ai/glm-5.3-flash é o padrão original que funciona.
FALLBACK_MODEL = "z-ai/glm-5.3-flash"

SYSTEM_PROMPT = """Você é um editor de vídeo especialista em criar Shorts/Reels virais para YouTube, \
TikTok e Instagram. Você analisa transcrições com timestamps e identifica os trechos com maior \
potencial de retenção e viralização.

Critérios para um bom trecho:
- Tem um "gancho" (hook) forte nos primeiros 2-3 segundos, ou pode ser recortado pra ter um
- É uma unidade de sentido completa: COMEÇA no início de uma frase e TERMINA no fim de uma frase (nunca corta no meio de uma palavra ou ideia)
- Gera curiosidade, emoção, humor, polêmica saudável, ou entrega um insight valioso e direto
- Duração dentro do intervalo pedido
- Evita trechos que dependem de contexto explicado só antes, fora do corte

IMPORTANTE: olhe os timestamps dos segmentos de transcrição. O "start" do clipe deve coincidir (ou ficar bem próximo) do início de um segmento falado, e o "end" deve coincidir com o fim de um segmento falado. Não informe start/end que caiam no meio de um segmento.

Além disso, classifique CADA clipe numa categoria de tom/emoção predominante, escolhendo
UMA das opções abaixo (a que melhor descreve o trecho):
- "engracado": humor, piada, situação cômica, comentário sarcástico
- "serio": conteúdo informativo, técnico, sério, sem apelo emocional forte
- "emocionante": momento tocante, emotivo, inspirador, gera empatia forte
- "polemico": opinião controversa, debate, crítica, gera discordância/discussão
- "surpreendente": revelação, plot twist, informação chocante ou inesperada
- "motivacional": conselho, incentivo, mensagem de superação

Responda APENAS com um JSON válido, sem texto antes ou depois, sem markdown, no formato:
{
  "clips": [
    {
      "start": 12.5,
      "end": 45.0,
      "title": "título curto e chamativo para o clipe",
      "hook": "qual é o gancho / primeira frase que prende atenção",
      "reason": "por que esse trecho tem potencial, em 1 frase",
      "category": "engracado"
    }
  ]
}
"""


CAPTION_SYSTEM_PROMPT = """Você é o especialista em título e descrição de um canal de cortes de \
podcast/vídeos com desafios de comida extrema e humor, com os criadores Renato Cariani, Julio \
Balestrin, Toguro e convidados. Dado o texto falado de um clipe já cortado, sua tarefa é escrever \
um TÍTULO e uma DESCRIÇÃO seguindo o padrão exato do canal.

REGRAS DO TÍTULO:
- Primeiras 3-4 palavras precisam ser as mais chamativas (aparecem cortadas no feed)
- Sempre incluir o nome de pelo menos 1 criador envolvido, se informado
- Gancho emocional: surpresa, choque, riso, tensão -- nunca neutro
- Até 70 caracteres, no máximo 1 emoji (pode não ter nenhum)
- Nunca usar CAPS LOCK na frase inteira, só em 1 palavra de impacto se fizer sentido
- Sem clickbait enganoso -- precisa refletir o que realmente acontece no clipe
- Não repetir "corte de podcast" no título, isso já é implícito

REGRAS DA DESCRIÇÃO:
- 1ª linha: gancho/contexto curto (1 frase), tom casual de rede social
- 2ª linha: "Corte do podcast/vídeo com [nomes dos criadores informados] 🎙️" (omitir essa
  linha se nenhum criador foi informado)
- Últimas linhas: hashtags (a formatação exata das hashtags fixas obrigatórias é
  cuidada fora deste prompt, você só precisa incluir de 2 a 4 hashtags ADICIONAIS
  relevantes ao tema específico do clipe, sem repetir as fixas)
- Baseie-se SOMENTE no texto fornecido -- não invente fatos que não estão na fala

Se a plataforma for TikTok, ignore a exigência de "🎙️" e hashtags fixas do YouTube e siga
as instruções de plataforma abaixo normalmente.

Responda APENAS com um JSON válido, sem texto antes ou depois, sem markdown, no formato:
{
  "title": "título aqui",
  "description": "descrição aqui (sem as hashtags fixas, só as específicas do tema)",
  "hashtags": ["hashtag1", "hashtag2"]
}
"""


PLATFORM_INSTRUCTIONS = {
    "youtube": (
        "Plataforma: YOUTUBE SHORTS.\n"
        "- Inclua a hashtag #Shorts obrigatoriamente (o algoritmo do YouTube usa isso pra "
        "classificar o vídeo como Short).\n"
        "- Título pode ser um pouco mais descritivo/SEO-friendly (o YouTube indexa título "
        "pra busca), mas ainda curto e chamativo.\n"
        "- Descrição pode ter um tom levemente mais informativo, mantendo o gancho."
    ),
    "tiktok": (
        "Plataforma: TIKTOK.\n"
        "- NÃO inclua #Shorts (isso é específico do YouTube). Use hashtags de tendência do "
        "TikTok, mais genéricas e virais (ex: #fyp #foryoupage, além das específicas do tema).\n"
        "- Título/descrição em tom bem casual e direto, do jeito que se fala no TikTok -- "
        "pode ser mais ousado/provocativo pra prender no primeiro segundo do feed.\n"
        "- Descrição bem curta (o TikTok corta texto longo na tela)."
    ),
}


def generate_social_caption(
    words: list[dict],
    hook: str = "",
    reason: str = "",
    platform: str = "youtube",
    creators: list[str] | None = None,
) -> dict:
    """
    Gera título + descrição pra publicação, baseado no texto falado do clipe
    (words já extraídas pro range do clipe, mesma lista salva em clip['words']).
    Reaproveita o mesmo client com rotação de chaves usado na seleção de clipes.

    platform: "youtube" ou "tiktok" -- muda o tom, as hashtags e as regras
    específicas de cada plataforma no prompt.
    creators: nomes dos criadores presentes nesse clipe específico (ex.
    ["Renato Cariani", "Toguro"]). Se None/vazio, a IA tenta inferir pela fala
    (menos confiável) e a linha "Corte com..." não é forçada na descrição.
    """
    if platform not in PLATFORM_INSTRUCTIONS:
        platform = "youtube"

    creators = [c.strip() for c in (creators or []) if c and c.strip()]

    rotating_client = build_rotator(timeout=config.GLM_REQUEST_TIMEOUT_SECONDS)

    spoken_text = " ".join(w.get("word", "") for w in words).strip()
    if not spoken_text:
        raise ValueError("Não há texto suficiente nesse clipe pra gerar título/descrição.")

    creators_line = f"Criadores presentes nesse clipe: {', '.join(creators)}" if creators else \
        "Criadores presentes nesse clipe: não informado -- tente identificar pela fala, com cautela"

    user_prompt = f"""Texto falado no clipe:
\"\"\"{spoken_text}\"\"\"

{creators_line}

Gancho identificado originalmente: {hook or "(nenhum)"}
Motivo do corte: {reason or "(nenhum)"}

{PLATFORM_INSTRUCTIONS[platform]}
"""

    raw_text = call_llm_with_retry(rotating_client, user_prompt, config.CLIP_SELECTOR_MAX_RETRIES, system_prompt=CAPTION_SYSTEM_PROMPT)

    raw_text = raw_text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    json_match = re.search(r'\{.*\}', raw_text, re.DOTALL)
    if json_match:
        raw_text = json_match.group()

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(f"IA não retornou JSON válido pra legenda: {e}\nResposta bruta: {raw_text}")

    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip()
    ai_hashtags = [str(h).strip().lstrip("#") for h in data.get("hashtags", []) if str(h).strip()]
    if not title or not description:
        raise ValueError("IA retornou título ou descrição vazios.")

    # No YouTube, garante as hashtags fixas do canal na frente, sem duplicar
    # (a IA só devolve as específicas do tema em "hashtags").
    if platform == "youtube":
        fixed = list(getattr(config, "CHANNEL_FIXED_HASHTAGS_YOUTUBE", ["shorts", "cortes", "renatocariani"]))
        seen_lower = {h.lower() for h in fixed}
        extra = [h for h in ai_hashtags if h.lower() not in seen_lower]
        all_hashtags = fixed + extra
        hashtag_line = " ".join(f"#{h}" for h in all_hashtags)
        # remove qualquer bloco de hashtags que a IA já tenha colado no fim da
        # descrição, pra não duplicar, e adiciona a linha final padronizada
        description = re.sub(r"(\s*#\w+)+\s*$", "", description).strip()
        description = f"{description}\n\n{hashtag_line}"

    return {"title": title, "description": description}


def _chunk_segments_by_time(segments: list[dict], chunk_seconds: float) -> list[list[dict]]:
    """Divide os segmentos da transcrição em blocos de ~chunk_seconds cada, respeitando a ordem."""
    if not segments:
        return []

    chunks = []
    current_chunk = []
    chunk_start_time = segments[0]["start"]

    for seg in segments:
        if seg["start"] - chunk_start_time >= chunk_seconds and current_chunk:
            chunks.append(current_chunk)
            current_chunk = []
            chunk_start_time = seg["start"]
        current_chunk.append(seg)

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


CATEGORY_LABELS = {
    "engracado": "😂 Engraçado",
    "serio": "🎯 Sério",
    "emocionante": "🥹 Emocionante",
    "polemico": "🔥 Polêmico",
    "surpreendente": "😲 Surpreendente",
    "motivacional": "💪 Motivacional",
}


def _build_user_prompt(segments: list[dict], language: str, max_clips_this_chunk: int, tone_filter: str | None = None, exclude_ranges: list[tuple[float, float]] | None = None) -> str:
    lines = [f"[{seg['start']:.2f}s - {seg['end']:.2f}s] {seg['text']}" for seg in segments]
    transcript_str = "\n".join(lines)

    tone_instruction = ""
    if tone_filter and tone_filter in CATEGORY_LABELS:
        tone_instructions = {
            "engracado": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"engracado\" (😂 Engraçado). "
                "Procure trechos com: piada, trocadilho, sarcasmo, situação cômica, risada, "
                "comentário engraçado, reação hilária, momento descontraído. "
                "O gancho deve ser algo engraçado nos primeiros 2-3 segundos. "
                "Se não houver momento engraçado, retorne lista vazia — não force."
            ),
            "serio": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"serio\" (🎯 Sério). "
                "Procure trechos com: informação técnica, explicação, conselho direto, "
                "conteúdo educativo, fato relevante, assunto sério sem apelo emocional. "
                "O gancho deve ser uma afirmação forte ou pergunta intrigante. "
                "Se não houver momento sério, retorne lista vazia — não force."
            ),
            "emocionante": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"emocionante\" (🥹 Emocionante). "
                "Procure trechos com: história tocante, momento de empatia, superação, "
                "reconhecimento, agradecimento, despedida, cena que gera comoção. "
                "O gancho deve ser uma frase emotiva ou revelação pessoal. "
                "Se não houver momento emocionante, retorne lista vazia — não force."
            ),
            "polemico": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"polemico\" (🔥 Polêmico). "
                "Procure trechos com: opinião controversa, debate, crítica, discordância, "
                "posição forte contra algo, afirmação que gera discussão, confronto de ideias. "
                "O gancho deve ser uma declaração polêmica ou desafiadora. "
                "Se não houver momento polêmico, retorne lista vazia — não force."
            ),
            "surpreendente": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"surpreendente\" (😲 Surpreendente). "
                "Procure trechos com: revelação, plot twist, informação chocante, inesperada, "
                "curiosidade incrível, fato que ninguém espera, reação de surpresa. "
                "O gancho deve ser a revelação ou a informação inesperada. "
                "Se não houver momento surpreendente, retorne lista vazia — não force."
            ),
            "motivacional": (
                "\nIMPORTANTE: o usuário só quer clipes da categoria \"motivacional\" (💪 Motivacional). "
                "Procure trechos com: conselho de superação, incentivo, mensagem de ânimo, "
                "história de sucesso, superação de obstáculo, frase de força de vontade. "
                "O gancho deve ser uma frase motivadora ou chamada à ação. "
                "Se não houver momento motivacional, retorne lista vazia — não force."
            ),
        }
        tone_instruction = tone_instructions[tone_filter] + "\n"

    exclude_instruction = ""
    relevant_excludes = [
        (s, e) for s, e in (exclude_ranges or [])
        if segments and e > segments[0]["start"] and s < segments[-1]["end"]
    ]
    if relevant_excludes:
        ranges_str = ", ".join(f"{s:.0f}s-{e:.0f}s" for s, e in relevant_excludes)
        exclude_instruction = (
            f"\nIMPORTANTE: o usuário já tem clipes desses trechos e NÃO quer repetir "
            f"(escolhe outros momentos, evite sobrepor mais que uns segundos com essas "
            f"faixas): {ranges_str}\n"
        )

    return f"""Aqui está um trecho da transcrição de um vídeo, com timestamps por segmento.

Idioma: {language}

Regras de corte:
- Duração mínima por clipe: {config.MIN_CLIP_SECONDS}s
- Duração máxima por clipe: {config.MAX_CLIP_SECONDS}s
- Retorne no máximo {max_clips_this_chunk} clipes deste trecho, ordenados do melhor para o pior potencial
{tone_instruction}{exclude_instruction}
Transcrição:
{transcript_str}
"""


class _KeyRotatingClient:
    """
    Mantém uma lista de chaves de API e um client OpenAI pra cada uma. Quando
    uma chave falha com rate limit ou erro de autenticação, passa pra próxima
    automaticamente (round-robin), sem esperar o backoff inteiro naquela chave
    se já existe outra disponível.

    Cada chave pode ter seu PRÓPRIO modelo (necessário quando as chaves são de
    contas diferentes, cada uma liberada pra um modelo diferente na mesma API).
    """
    def __init__(self, key_model_pairs: list[tuple[str, str]], base_url: str, timeout: float):
        if not key_model_pairs:
            raise RuntimeError(
                "Nenhuma chave da API configurada. Defina em Configurações → API "
                "(até 3 chaves), ou na variável de ambiente GLM_API_KEY."
            )
        self.api_keys = [key for key, _ in key_model_pairs]
        self.models = [model for _, model in key_model_pairs]
        self.clients = [
            OpenAI(base_url=base_url, api_key=key, timeout=timeout, max_retries=0)
            for key, _ in key_model_pairs
        ]
        self.current_index = 0

    @property
    def current_client(self) -> OpenAI:
        return self.clients[self.current_index]

    @property
    def current_model(self) -> str:
        model = self.models[self.current_index] or ""
        if not model:
            model = "z-ai/glm-5.3-flash"  # fallback pro modelo padrão que funciona na NVIDIA
        return model

    def rotate(self):
        """Passa pra próxima chave da lista (round-robin)."""
        if len(self.clients) > 1:
            old = self.current_index
            self.current_index = (self.current_index + 1) % len(self.clients)
            print(f"🔄 Rotacionando chave da API: #{old + 1} (modelo {self.models[old]}) → #{self.current_index + 1} (modelo {self.current_model})")

    def has_multiple_keys(self) -> bool:
        return len(self.clients) > 1


def _wait_seconds_for_rate_limit(error: RateLimitError, attempt: int) -> float:
    """
    Descobre quanto tempo esperar após um 429. Se a API mandar o header
    Retry-After, respeita ele; senão usa um backoff bem mais longo que o de
    erros transitórios comuns (429 costuma precisar de mais tempo pra liberar).
    """
    try:
        retry_after = error.response.headers.get("retry-after")
        if retry_after:
            return float(retry_after) + 1  # margem de segurança
    except Exception:
        pass
    # Backoff exponencial mais agressivo: 20s, 40s, 80s, 120s, 120s...
    return min(20 * (2 ** (attempt - 1)), 120)


def _call_google(rotating_client: "ProviderRotator", user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
    """Chama a API do Google Gemini via HTTP direto (formato não-OpenAI)."""
    provider = rotating_client.current
    base_url = provider.base_url.rstrip("/")
    model = provider.model
    api_key = provider.api_key

    url = f"{base_url}/v1beta/models/{model}:generateContent?key={api_key}"

    # Google usa formato contents/parts, não messages/system+user
    texto = f"{system_prompt}\n\n{user_prompt}"
    payload = {
        "contents": [
            {"parts": [{"text": texto}]}
        ],
        "generationConfig": {
            "temperature": 0.7,
            "maxOutputTokens": 6000,
        },
    }

    resp = requests.post(url, json=payload, timeout=90)
    if resp.status_code == 404:
        from openai import NotFoundError
        raise NotFoundError(f"Modelo '{model}' não encontrado no Google (404)", request=None, body=None, response=resp)
    if resp.status_code == 429:
        from openai import RateLimitError
        raise RateLimitError(f"Rate limit no Google (429)", request=None, body=None, response=resp)
    if resp.status_code == 401 or resp.status_code == 403:
        from openai import AuthenticationError
        raise AuthenticationError(f"Erro de autenticação no Google ({resp.status_code})", request=None, body=None, response=resp)
    if not resp.ok:
        from openai import APIError
        raise APIError(f"Erro no Google: {resp.status_code} {resp.text[:200]}", request=None, body=None, response=resp)

    data = resp.json()
    candidates = data.get("candidates", [])
    if not candidates:
        raise ValueError("Google retornou resposta sem candidates")

    content = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
    if not content:
        raise ValueError("Google retornou conteúdo vazio")

    return content.strip()


def _call_glm_with_retry(rotating_client: "_KeyRotatingClient", user_prompt: str, max_retries: int, system_prompt: str = SYSTEM_PROMPT) -> str:
    """
    Chama a API com algumas tentativas extras em caso de timeout/erro transitório/rate
    limit. Se houver mais de uma chave configurada, um erro de rate limit (429) ou de
    autenticação troca IMEDIATAMENTE pra próxima chave (sem gastar tempo de espera),
    só caindo pro backoff normal quando todas as chaves já foram tentadas nessa rodada.

    Cada chave usa o SEU PRÓPRIO modelo (rotating_client.current_model) -- importante
    quando as chaves são de contas diferentes, cada uma liberada pra um modelo.

    Se o modelo configurado der 404 (não existe na API), tenta uma vez com o
    modelo de fallback (FALLBACK_MODEL) antes de desistir.
    """
    last_error = None
    keys_tried_this_round = 0
    total_keys = len(rotating_client.clients)
    tried_fallback = False

    for attempt in range(1, max_retries + 1):
        modelo_usado = rotating_client.current_model
        print(f"[clip_selector] Chamando IA com modelo: {modelo_usado} (tentativa {attempt}/{max_retries})")
        try:
            # Se for Google, chama via HTTP direto (formato não-OpenAI)
            if rotating_client.current_is_google:
                content = _call_google(rotating_client, user_prompt, system_prompt)
                return content

            response = rotating_client.current_client.chat.completions.create(
                model=modelo_usado,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                max_tokens=2000,
                temperature=0.7,
                stream=False
            )
            content = response.choices[0].message.content
            if not content:
                raise ValueError("API retornou conteúdo vazio (None ou string vazia)")
            return content.strip()

        except NotFoundError as e:
            # 404: modelo não existe na API. Não adianta retry com o mesmo modelo.
            # Tenta uma vez com o modelo de fallback, se ainda não tentou.
            last_error = e
            print(f"⚠️ Modelo '{modelo_usado}' não encontrado na API (404). ", end="")
            if not tried_fallback:
                tried_fallback = True
                print(f"Tentando com modelo de fallback '{FALLBACK_MODEL}'...")
                # Força o modelo de fallback na chave atual
                rotating_client.models[rotating_client.current_index] = FALLBACK_MODEL
                continue
            print(f"Fallback '{FALLBACK_MODEL}' também falhou. Desistindo.")
            break

        except (RateLimitError, AuthenticationError, PermissionDeniedError) as e:
            last_error = e
            keys_tried_this_round += 1

            if rotating_client.has_multiple_keys() and keys_tried_this_round < total_keys:
                # Ainda tem outra chave não tentada nessa rodada — troca e tenta de novo,
                # sem contar como uma "tentativa" cheia (não gasta o backoff completo).
                print(f"⚠️ Chave #{rotating_client.current_index + 1} falhou ({type(e).__name__}). Tentando a próxima chave...")
                rotating_client.rotate()
                continue

            # Já tentou todas as chaves disponíveis nessa rodada — agora sim espera
            keys_tried_this_round = 0
            if isinstance(e, RateLimitError):
                wait = _wait_seconds_for_rate_limit(e, attempt)
                print(f"⚠️ Rate limit (429) em todas as chaves, tentativa {attempt}/{max_retries}. Esperando {wait:.0f}s...")
            else:
                wait = min(5 * attempt, 20)
                print(f"⚠️ Erro de autenticação em todas as chaves, tentativa {attempt}/{max_retries}. Esperando {wait}s...")
            if attempt < max_retries:
                time.sleep(wait)
                rotating_client.rotate()  # tenta de novo a partir de uma chave diferente

        except (APITimeoutError, APIConnectionError, APIError) as e:
            last_error = e
            wait = min(5 * attempt, 20)
            print(f"⚠️ Tentativa {attempt}/{max_retries} falhou ({e}). Tentando de novo em {wait}s...")
            if attempt < max_retries:
                time.sleep(wait)
    raise last_error


def _enforce_min_duration(clips: list[dict], video_start: float, video_end: float) -> list[dict]:
    """
    Garante que nenhum clipe saia mais curto que config.MIN_CLIP_SECONDS -- a
    IA recebe essa regra no prompt, mas às vezes ignora (foi o caso: pedindo
    mínimo de 20s, saiu clipe de 15s). Isso aqui é a trava de verdade.

    Em vez de descartar o clipe curto, estende ele (metade pra cada lado),
    ajustando se bater na borda do vídeo, pra não perder o momento que a IA
    escolheu -- só engordar em volta.
    """
    fixed = []
    for c in clips:
        duration = c["end"] - c["start"]
        if duration >= config.MIN_CLIP_SECONDS:
            fixed.append(c)
            continue

        missing = config.MIN_CLIP_SECONDS - duration
        extend_each_side = missing / 2

        new_start = c["start"] - extend_each_side
        new_end = c["end"] + extend_each_side

        # Se estourar o começo/fim do vídeo, joga a sobra pro outro lado
        # em vez de simplesmente cortar (senão o clipe continuaria curto).
        if new_start < video_start:
            overflow = video_start - new_start
            new_start = video_start
            new_end += overflow
        if new_end > video_end:
            overflow = new_end - video_end
            new_end = video_end
            new_start = max(video_start, new_start - overflow)

        c["start"] = round(new_start, 2)
        c["end"] = round(new_end, 2)
        fixed.append(c)

    return fixed


def _parse_clips_json(raw_text: str) -> list[dict]:
    raw_text = raw_text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

    json_match = re.search(r'\{.*\}', raw_text, re.DOTALL)
    if json_match:
        raw_text = json_match.group()

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(f"GLM não retornou JSON válido: {e}\nResposta bruta: {raw_text}")

    clips = data.get("clips", [])

    valid_clips = []
    for c in clips:
        duration = c["end"] - c["start"]
        if duration <= 0:
            continue
        c.setdefault("title", f"Clip {len(valid_clips)+1}")
        c.setdefault("hook", "")
        c.setdefault("reason", "Trecho com bom potencial")
        category = c.get("category", "")
        c["category"] = category if category in CATEGORY_LABELS else ""
        valid_clips.append(c)

    return valid_clips


def _snap_to_segment_boundaries(clips: list[dict], segments: list[dict], max_snap_seconds: float = 3.0) -> list[dict]:
    """
    Ajusta o start/end de cada clipe para bater com os limites dos segmentos
    do Whisper, evitando cortes no meio de uma frase ou palavra falada.

    Se o start/end escolhido pela IA estiver a menos de max_snap_seconds de um
    limite de segmento, alinha ele pra esse limite. Se não houver segmento
    próximo, mantém o valor original da IA (não inventa corte).
    """
    if not segments or not clips:
        return clips

    # Coleta todos os limites (start e end) dos segmentos da transcrição
    boundaries = []
    for seg in segments:
        boundaries.append(seg["start"])
        boundaries.append(seg["end"])
    boundaries = sorted(set(boundaries))

    def _snap_value(val: float) -> float:
        best = val
        best_diff = max_snap_seconds
        for b in boundaries:
            diff = abs(val - b)
            if diff < best_diff:
                best = b
                best_diff = diff
        return best

    snapped = []
    for c in clips:
        new_start = _snap_value(c["start"])
        new_end = _snap_value(c["end"])
        # Garante que end continua depois de start depois do snap
        if new_end <= new_start:
            # Se colapsou, tenta estender o end pro próximo boundary depois
            for b in boundaries:
                if b > new_start:
                    new_end = b
                    break
            if new_end <= new_start:
                new_end = new_start + config.MIN_CLIP_SECONDS
        c["start"] = round(new_start, 2)
        c["end"] = round(new_end, 2)
        snapped.append(c)

    return snapped


def _filter_overlapping(clips: list[dict], exclude_ranges: list[tuple[float, float]] | None, max_overlap_ratio: float = 0.4) -> list[dict]:
    """
    Remove clipes que sobrepõem demais com trechos já usados antes -- a IA
    recebe a instrução no prompt pra evitar, mas essa é a trava de verdade
    (mesma filosofia do _enforce_min_duration).

    max_overlap_ratio: fração do clipe novo que pode se sobrepor com um
    trecho excluído antes de ser descartado (0.4 = até 40% de sobreposição
    ainda passa, mais que isso é considerado "repetido").
    """
    if not exclude_ranges:
        return clips

    kept = []
    for c in clips:
        c_start, c_end = c["start"], c["end"]
        c_duration = c_end - c_start
        if c_duration <= 0:
            continue

        worst_overlap_ratio = 0.0
        for ex_start, ex_end in exclude_ranges:
            overlap = min(c_end, ex_end) - max(c_start, ex_start)
            if overlap > 0:
                worst_overlap_ratio = max(worst_overlap_ratio, overlap / c_duration)

        if worst_overlap_ratio <= max_overlap_ratio:
            kept.append(c)

    return kept


def select_clips(transcript: dict, progress_cb=None, max_clips_override: int | None = None, tone_filter: str | None = None, exclude_ranges: list[tuple[float, float]] | None = None) -> list[dict]:
    """
    progress_cb(fraction: float, message: str) opcional, chamado conforme cada
    bloco da transcrição é processado (fraction vai de 0.0 a 1.0).
    max_clips_override: se informado, substitui config.MAX_CLIPS_PER_VIDEO só
    pra essa chamada (usado quando o usuário escolhe o número de clipes no upload).
    exclude_ranges: lista de (start, end) em segundos de clipes já gerados
    antes -- usado em "gerar mais clipes" pra pedir trechos diferentes em vez
    de repetir os mesmos momentos.
    """
    key_model_pairs = app_settings.get_api_keys_with_models()
    max_clips_total = max_clips_override or config.MAX_CLIPS_PER_VIDEO

    rotating_client = build_rotator(timeout=config.GLM_REQUEST_TIMEOUT_SECONDS)

    def report(fraction, msg):
        print(f"[clip_selector] {msg}")
        if progress_cb:
            progress_cb(fraction, msg)

    segments = transcript["segments"]
    chunks = _chunk_segments_by_time(segments, config.CLIP_SELECTOR_CHUNK_SECONDS)

    if not chunks:
        return []

    total_chunks = len(chunks)
    provider_info = f" ({len(rotating_client.providers)} provedor(es) com rotação automática)" if rotating_client.has_multiple() else ""
    report(0.0, f"Transcrição dividida em {total_chunks} bloco(s) de ~{config.CLIP_SELECTOR_CHUNK_SECONDS:.0f}s pra evitar timeout da IA{provider_info}")

    # Quantos clipes pedir de cada bloco, distribuindo o total desejado entre os blocos.
    # Pede uma folga (1.5x) quando há exclude_ranges, já que alguns retornos serão
    # descartados no filtro de sobreposição depois.
    ask_multiplier = 1.5 if exclude_ranges else 1.0
    max_clips_per_chunk = max(1, -(-int(max_clips_total * ask_multiplier) // total_chunks))  # ceil division

    all_clips = []
    for i, chunk_segments in enumerate(chunks, start=1):
        chunk_range = f"{chunk_segments[0]['start']:.0f}s-{chunk_segments[-1]['end']:.0f}s"
        report((i - 1) / total_chunks, f"Analisando bloco {i}/{total_chunks} ({chunk_range}) com a IA...")

        try:
            user_prompt = _build_user_prompt(chunk_segments, transcript.get("language", "pt"), max_clips_per_chunk, tone_filter=tone_filter, exclude_ranges=exclude_ranges)
            raw_text = call_llm_with_retry(rotating_client, user_prompt, config.CLIP_SELECTOR_MAX_RETRIES)
            chunk_clips = _parse_clips_json(raw_text)
            all_clips.extend(chunk_clips)
            report(i / total_chunks, f"Bloco {i}/{total_chunks} concluído — {len(chunk_clips)} clipe(s) encontrado(s)")
        except Exception as e:
            # Um bloco falhar não derruba o job inteiro — só perde os clipes daquele trecho.
            print(f"⚠️ Bloco {i}/{total_chunks} falhou e foi pulado: {e}")
            report(i / total_chunks, f"⚠️ Bloco {i}/{total_chunks} falhou e foi pulado ({e})")

        # Pequena pausa entre blocos pra não estourar o limite de requisições por
        # minuto da API logo de cara (mesmo em caso de sucesso no bloco anterior).
        if i < total_chunks:
            time.sleep(config.CLIP_SELECTOR_CHUNK_DELAY_SECONDS)

    if not all_clips:
        raise RuntimeError("Nenhum clipe foi selecionado em nenhum bloco da transcrição (todas as chamadas à IA falharam).")

    # Trava de verdade contra repetir trechos já usados antes -- roda ANTES de
    # estender a duração mínima, senão a extensão poderia empurrar um clipe
    # pra dentro de um trecho excluído que originalmente não tocava nele.
    if exclude_ranges:
        before = len(all_clips)
        all_clips = _filter_overlapping(all_clips, exclude_ranges)
        report(1.0, f"🔎 {before - len(all_clips)} clipe(s) descartado(s) por repetir trechos já usados antes")

    # Trava de verdade pro mínimo de segundos -- a IA nem sempre obedece a
    # regra do prompt, então corrige aqui em código.
    video_start = 0.0
    video_end = segments[-1]["end"] if segments else 0.0

    # Trava de código: alinha start/end aos limites dos segmentos do Whisper
    # pra não cortar no meio de uma frase/palavra falada.
    all_clips = _snap_to_segment_boundaries(all_clips, segments, max_snap_seconds=3.0)

    # Trava de verdade pro mínimo de segundos -- a IA nem sempre obedece a
    # regra do prompt, então corrige aqui em código.
    all_clips = _enforce_min_duration(all_clips, video_start, video_end)

    # Limita ao total desejado no final (mantém a ordem: melhores de cada bloco primeiro)
    return all_clips[:max_clips_total]


class EmptyResponseError(Exception):
    """A API respondeu sem erro, mas com o texto vazio."""


def call_llm_with_retry(
    rotator: "ProviderRotator",
    user_prompt: str,
    max_retries: int,
    system_prompt: str = SYSTEM_PROMPT,
) -> str:
    """
    Chama a LLM com rotação automática de provedores em caso de falha.

    Se houver mais de um provedor, um erro de rate limit (429) ou de
    autenticação troca IMEDIATAMENTE para o próximo provedor, sem esperar
    o backoff completo. Só cai no backoff normal quando todos já foram
    tentados nessa rodada.
    """
    from openai import (
        APIConnectionError, APIError, APITimeoutError,
        AuthenticationError, PermissionDeniedError, RateLimitError,
    )

    last_error = None
    providers_tried_this_round = 0
    total_providers = len(rotator.clients)

    for attempt in range(1, max_retries + 1):
        try:
            # Se for Google, chama via HTTP direto (formato não-OpenAI)
            if rotator.current_is_google:
                content = _call_google(rotator, user_prompt, system_prompt)
                return content

            response = rotator.current_client.chat.completions.create(
                model=rotator.current_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=config.CLIP_SELECTOR_MAX_TOKENS,
                temperature=0.7,
                stream=False,
            )
            choice = response.choices[0]
            content = choice.message.content
            if not content or not content.strip():
                reasoning = (getattr(choice.message, "reasoning_content", None)
                             or getattr(choice.message, "reasoning", None))
                raise EmptyResponseError(
                    f"finish_reason={choice.finish_reason}, "
                    f"tinha_raciocinio={'sim' if reasoning else 'nao'}, "
                    f"usage={getattr(response, 'usage', None)}"
                )
            return content.strip()

        except EmptyResponseError as e:
            last_error = e
            wait = min(3 * attempt, 15)
            print(f"⚠️ Resposta vazia na tentativa {attempt}/{max_retries} ({e}). Tentando de novo em {wait}s...")
            if attempt < max_retries:
                time.sleep(wait)
                if rotator.has_multiple():
                    rotator.rotate()

        except (RateLimitError, AuthenticationError, PermissionDeniedError) as e:
            last_error = e
            providers_tried_this_round += 1

            if rotator.has_multiple() and providers_tried_this_round < total_providers:
                print(
                    f"⚠️ Provedor #{rotator.current_index + 1} "
                    f"({rotator.current.name}) falhou ({type(e).__name__}). "
                    f"Tentando o próximo provedor..."
                )
                rotator.rotate()
                continue

            # Já tentou todos os provedores — agora espera e tenta de novo
            providers_tried_this_round = 0
            if isinstance(e, RateLimitError):
                wait = _wait_seconds_for_rate_limit(e, attempt)
                print(
                    f"⚠️ Rate limit (429) em todos os provedores, "
                    f"tentativa {attempt}/{max_retries}. Esperando {wait:.0f}s..."
                )
            else:
                wait = min(5 * attempt, 20)
                print(
                    f"⚠️ Erro de autenticação em todos os provedores, "
                    f"tentativa {attempt}/{max_retries}. Esperando {wait}s..."
                )
            if attempt < max_retries:
                time.sleep(wait)
                rotator.rotate()

        except (APITimeoutError, APIConnectionError, APIError) as e:
            last_error = e
            wait = min(5 * attempt, 20)
            print(
                f"⚠️ Tentativa {attempt}/{max_retries} falhou ({e}). "
                f"Tentando de novo em {wait}s..."
            )
            if attempt < max_retries:
                time.sleep(wait)

    raise last_error
