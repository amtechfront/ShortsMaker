"""
Presets de estilo de legenda e vídeo para o Shorts Maker.

Inspirado em funcionalidades de geradores de vídeo curtos com IA.
Cada preset define fonte, tamanho, cor, posição, borda, sombra e comportamento
da legenda queimada (ASS) pelo FFmpeg.
"""
from dataclasses import dataclass
from typing import Dict


@dataclass
class SubtitleStyle:
    """Estilo de legenda queimada no vídeo."""
    name: str
    font_name: str
    font_size: int
    primary_color: str   # cor principal (A&BGR no ASS)
    secondary_color: str
    outline_color: str
    back_color: str
    bold: bool
    italic: bool
    alignment: int  # 2 = centro embaixo (padrão legenda), 8 = embaixo esquerda, etc
    margin_v: int     # margem vertical da base
    margin_l: int
    margin_r: int
    outline: int      # espessura da borda
    shadow: int       # espessura da sombra
    spacing: int      # espaçamento entre letras

    def to_ass_style(self) -> str:
        """Gera a linha Style do formato ASS para o FFmpeg."""
        # ASS cores são &HBBGGRR&
        return (
            f"Style: Default,{self.font_name},{self.font_size},"
            f"{self.primary_color},{self.secondary_color},{self.outline_color},"
            f"{self.back_color},{-1 if self.bold else 0},{-1 if self.italic else 0},"
            f"0,0,{self.outline},{self.shadow},{self.spacing},0,"
            f"{self.alignment},{self.margin_l},{self.margin_r},{self.margin_v},1,1"
        )


# ============================================================================
# PRESETS DISPONÍVEIS
# ============================================================================

PRESETS: Dict[str, SubtitleStyle] = {
    "padrao": SubtitleStyle(
        name="Padrão",
        font_name="Arial Black",
        font_size=88,
        primary_color="&H00FFFFFF&",   # branco
        secondary_color="&H000000FF&",
        outline_color="&H00000000&",   # preto
        back_color="&H80000000&",
        bold=True,
        italic=False,
        alignment=2,                   # centro embaixo
        margin_v=320,
        margin_l=30,
        margin_r=30,
        outline=3,
        shadow=2,
        spacing=0,
    ),
    "reels": SubtitleStyle(
        name="Reels / TikTok",
        font_name="Impact",
        font_size=72,
        primary_color="&H0000FFFF&",   # amarelo/ciano
        secondary_color="&H000000FF&",
        outline_color="&H00000000&",
        back_color="&H80000000&",
        bold=True,
        italic=False,
        alignment=2,
        margin_v=250,
        margin_l=20,
        margin_r=20,
        outline=4,
        shadow=3,
        spacing=0,
    ),
    "podcast": SubtitleStyle(
        name="Podcast / Entrevista",
        font_name="Arial",
        font_size=64,
        primary_color="&H00FFFFFF&",
        secondary_color="&H000000FF&",
        outline_color="&H00000000&",
        back_color="&H40000000&",
        bold=False,
        italic=False,
        alignment=2,
        margin_v=350,
        margin_l=40,
        margin_r=40,
        outline=2,
        shadow=1,
        spacing=0,
    ),
    "neon": SubtitleStyle(
        name="Neon / Games",
        font_name="Arial Black",
        font_size=80,
        primary_color="&H0000FFFF&",   # ciano
        secondary_color="&H00FF00FF&",
        outline_color="&H00000080&",
        back_color="&H60000000&",
        bold=True,
        italic=False,
        alignment=2,
        margin_v=300,
        margin_l=25,
        margin_r=25,
        outline=5,
        shadow=4,
        spacing=1,
    ),
    "minimal": SubtitleStyle(
        name="Minimal / Limpo",
        font_name="Arial",
        font_size=56,
        primary_color="&H00CCCCCC&",   # cinza claro
        secondary_color="&H000000FF&",
        outline_color="&H00000000&",
        back_color="&H00000000&",
        bold=False,
        italic=False,
        alignment=2,
        margin_v=400,
        margin_l=50,
        margin_r=50,
        outline=1,
        shadow=0,
        spacing=0,
    ),
    "destaque": SubtitleStyle(
        name="Destaque / Emoji",
        font_name="Arial Black",
        font_size=96,
        primary_color="&H0000FFFF&",   # amarelo
        secondary_color="&H000000FF&",
        outline_color="&H00000000&",
        back_color="&H40000080&",
        bold=True,
        italic=False,
        alignment=2,
        margin_v=280,
        margin_l=20,
        margin_r=20,
        outline=6,
        shadow=4,
        spacing=0,
    ),
}


def get_style(name: str) -> SubtitleStyle:
    """Devolve o estilo pelo nome, fallback pra padrão."""
    return PRESETS.get(name, PRESETS["padrao"])


def list_styles() -> list[dict]:
    """Lista todos os estilos disponíveis (pra usar no frontend)."""
    return [
        {
            "key": key,
            "name": style.name,
            "font_size": style.font_size,
            "font_name": style.font_name,
        }
        for key, style in PRESETS.items()
    ]
