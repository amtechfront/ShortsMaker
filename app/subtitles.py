"""
Gera legendas no formato .ass (Advanced SubStation Alpha), que permite
estilização rica — é o formato que o FFmpeg (via libass) queima bem no vídeo.

Estilo: uma "janela" pequena de 3-5 palavras por vez, centralizada,
efeito de destaque na palavra atual (estilo karaokê/CapCut).
"""
from app import config
from app.styles import get_style, SubtitleStyle
import re
import unicodedata


def words_for_range(transcript: dict, start: float, end: float) -> list[dict]:
    """Extrai as palavras (com timestamps) de uma transcrição que caem dentro de [start, end]."""
    words = []
    for seg in transcript["segments"]:
        for w in seg.get("words", []):
            if w["start"] >= start and w["end"] <= end:
                words.append(w)
    return words


ASS_HEADER = """[Script Info]
Title: Shorts Subtitles
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,{outline},{shadow},{alignment},{margin_l},{margin_r},{margin_v},1
Style: Highlight,{font},{size},&H0000D7FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,{outline},{shadow},{alignment},{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

WORDS_PER_GROUP = 4

# Pausa (em segundos) entre uma palavra e a próxima que indica provável troca
# de quem está falando (heurística — o Whisper não identifica locutores de
# verdade, só timestamps). Pausas menores que isso são tratadas como a mesma
# pessoa continuando a falar.
SPEAKER_PAUSE_THRESHOLD = 0.6

# Esquema de cores por "locutor" detectado (alterna entre os dois a cada pausa).
# Cores no formato ASS/BGR (&HBBGGRR&).
SPEAKER_COLOR_SCHEMES = [
    {"base": "&H00FFFFFF", "highlight": "&H0000D7FF"},  # locutor A: branco / dourado
    {"base": "&H00FFFF66", "highlight": "&H00FF66FF"},  # locutor B: ciano claro / rosa
]

# Palavras-chave (sem acento, minúsculas) que disparam um emoji ao lado da
# palavra na legenda. Fácil de expandir depois.
EMOJI_KEYWORDS = {
    # dinheiro
    "dinheiro": "💰", "grana": "💰", "reais": "💰", "gratis": "🆓",
    # impacto / choque
    "incrivel": "🤯", "impressionante": "🤯", "absurdo": "🤯", "loucura": "🤯",
    "chocante": "😱", "medo": "😱", "susto": "😱",
    # atenção / aviso
    "cuidado": "⚠️", "atencao": "⚠️", "perigo": "⚠️", "alerta": "⚠️",
    # certo / errado
    "erro": "❌", "errado": "❌", "nunca": "🚫", "jamais": "🚫",
    "certo": "✅", "correto": "✅", "certeza": "✅",
    # emoção
    "amor": "❤️", "coracao": "❤️", "odeio": "💔",
    "risada": "😂", "engracado": "😂", "kkkk": "😂",
    # ideia / dica
    "segredo": "🤫", "dica": "💡", "ideia": "💡", "truque": "💡",
    # velocidade / tempo
    "rapido": "⚡", "rapida": "⚡", "tempo": "⏱️", "demora": "⏱️",
    # destaque
    "top": "🔝", "melhor": "🏆", "campeao": "🏆", "recorde": "🏆",
    "fogo": "🔥", "explosao": "💥", "bomba": "💥",
    # pergunta
    "pergunta": "❓", "duvida": "❓", "sabia": "❓",
}


def _normalize_word(word: str) -> str:
    """minúsculas, sem acento, só letras/números — pra comparar com EMOJI_KEYWORDS"""
    w = word.lower()
    w = "".join(c for c in unicodedata.normalize("NFKD", w) if not unicodedata.combining(c))
    w = re.sub(r"[^a-z0-9]", "", w)
    return w


def _emoji_for_word(word: str) -> str:
    return EMOJI_KEYWORDS.get(_normalize_word(word), "")


def _fmt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _group_words(words: list[dict], group_size: int = WORDS_PER_GROUP) -> list[list[dict]]:
    """
    Agrupa palavras em blocos pequenos pra exibir na tela, quebrando o grupo tanto
    pelo tamanho máximo quanto quando detecta uma pausa longa (provável troca de
    quem está falando) — assim uma linha nunca mistura visualmente duas falas.
    """
    groups = []
    current = []
    for i, w in enumerate(words):
        if current:
            gap = w["start"] - current[-1]["end"]
            if gap >= SPEAKER_PAUSE_THRESHOLD or len(current) >= group_size:
                groups.append(current)
                current = []
        current.append(w)
    if current:
        groups.append(current)
    return groups


def _assign_speaker_slots(words: list[dict]) -> list[int]:
    """
    Percorre as palavras em ordem e devolve, pra cada uma, um índice de "locutor"
    (0 ou 1), alternando toda vez que detecta uma pausa longa entre uma palavra e
    a anterior. É uma heurística por pausa, não uma diarização de verdade.
    """
    slots = []
    current_slot = 0
    prev_end = None
    for w in words:
        if prev_end is not None and (w["start"] - prev_end) >= SPEAKER_PAUSE_THRESHOLD:
            current_slot = 1 - current_slot
        slots.append(current_slot)
        prev_end = w["end"]
    return slots


def generate_ass(words_in_clip: list[dict], clip_start_offset: float, margin_v: int | None = None, style: SubtitleStyle | None = None) -> str:
    """
    words_in_clip: lista de palavras (word, start, end) já em tempo absoluto do vídeo original.
    clip_start_offset: tempo de início do clipe no vídeo original, pra recalcular tempo relativo.
    margin_v: distância da legenda até a base do vídeo, em pixels (quanto maior, mais
      pra cima fica). Se não informado, usa config.SUBTITLE_MARGIN_V.
    style: SubtitleStyle opcional (preset). Se fornecido, sobrescreve fonte, tamanho,
      cores, borda, sombra, alinhamento e margens no ASS.
    """
    if margin_v is None:
        margin_v = config.SUBTITLE_MARGIN_V

    # Aplica estilo se fornecido
    font = style.font_name if style else config.SUBTITLE_FONT_NAME
    size = style.font_size if style else config.SUBTITLE_FONT_SIZE
    outline = style.outline if style else 8
    shadow = style.shadow if style else 0
    alignment = style.alignment if style else 2
    margin_l = style.margin_l if style else 50
    margin_r = style.margin_r if style else 50
    margin_v = style.margin_v if style else int(margin_v)

    events = []

    speaker_slots = _assign_speaker_slots(words_in_clip)
    # Mapeia cada palavra (por identidade do objeto) pro seu slot de locutor,
    # pra consultar rapidamente dentro dos grupos já formados.
    slot_by_word_id = {id(w): slot for w, slot in zip(words_in_clip, speaker_slots)}

    for group in _group_words(words_in_clip):
        if not group:
            continue

        for idx, w in enumerate(group):
            w_start = w["start"] - clip_start_offset
            # Em vez de usar só a duração da própria palavra (o que deixa um "buraco"
            # de silêncio entre uma palavra e outra, fazendo a legenda sumir e
            # reaparecer com o mesmo texto — o efeito de "repetição"), estende o fim
            # dessa linha até o início da PRÓXIMA palavra do grupo. Isso garante que
            # a legenda fique continuamente visível, sem piscar.
            if idx + 1 < len(group):
                w_end = group[idx + 1]["start"] - clip_start_offset
            else:
                w_end = w["end"] - clip_start_offset

            if w_start < 0:
                w_start = 0
            if w_end <= w_start:
                # timestamp inválido/duplicado (pode acontecer com o Whisper) — ignora
                continue

            parts = []
            for j, gw in enumerate(group):
                text = gw["word"].upper()
                emoji = _emoji_for_word(gw["word"])
                if emoji:
                    text = f"{text} {emoji}"

                scheme = SPEAKER_COLOR_SCHEMES[slot_by_word_id.get(id(gw), 0) % len(SPEAKER_COLOR_SCHEMES)]
                if j == idx:
                    parts.append(f"{{\\c{scheme['highlight']}&}}{text}{{\\c{scheme['base']}&}}")
                else:
                    parts.append(f"{{\\c{scheme['base']}&}}{text}")
            line_text = " ".join(parts)

            events.append(
                f"Dialogue: 0,{_fmt_time(w_start)},{_fmt_time(w_end)},Default,,0,0,0,,{line_text}"
            )

    header = ASS_HEADER.format(
        width=config.OUTPUT_WIDTH,
        height=config.OUTPUT_HEIGHT,
        font=font,
        size=size,
        outline=outline,
        shadow=shadow,
        alignment=alignment,
        margin_l=margin_l,
        margin_r=margin_r,
        margin_v=int(margin_v),
    )
    return header + "\n".join(events) + "\n"


def save_ass_file(words_in_clip: list[dict], clip_start_offset: float, output_path: str, margin_v: int | None = None, style_name: str | None = None):
    """
    Salva arquivo .ass com estilo opcional.
    style_name: chave de um preset em app/styles.PRESETS (ex: "reels", "podcast", "neon").
    Se None, usa o estilo padrão do config.
    """
    style = get_style(style_name) if style_name else None
    effective_margin_v = style.margin_v if style else (margin_v or config.SUBTITLE_MARGIN_V)
    content = generate_ass(words_in_clip, clip_start_offset, margin_v=effective_margin_v, style=style)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)
    return output_path
