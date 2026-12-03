import subprocess
import os
from app import config


def _video_codec_args(speed: str = "medium") -> list[str]:
    """
    Monta os argumentos de codec de vídeo pro FFmpeg, conforme config.VIDEO_ENCODER.

    speed: "fast" (preview rápido, qualidade menor) ou "medium" (render final).

    - libx264 (CPU): usa -preset + -crf (controle de qualidade constante).
    - h264_nvenc (GPU NVIDIA): usa -preset p1..p7 + -cq (equivalente ao crf pra
      NVENC). Precisa de um FFmpeg com suporte a NVENC (verifique com
      `ffmpeg -encoders | findstr nvenc` no Windows).
    """
    if config.VIDEO_ENCODER == "h264_nvenc":
        # p1 (mais rápido/pior qualidade) .. p7 (mais lento/melhor qualidade)
        preset = "p2" if speed == "fast" else "p4"
        cq = "30" if speed == "fast" else "23"
        return [
            "-c:v", "h264_nvenc",
            "-preset", preset,
            "-cq", cq,
            "-rc", "vbr",
        ]
    else:
        preset = "veryfast" if speed == "fast" else "medium"
        crf = "28" if speed == "fast" else "23"
        return [
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", crf,
        ]


def make_padded_preview(source_video: str, pad_start: float, pad_end: float, output_path: str):
    """
    Corta uma janela do vídeo fonte (com margem antes/depois do corte escolhido
    pela IA) pro player de edição, pra não obrigar o usuário a navegar o vídeo
    inteiro só pra ajustar alguns segundos do corte.

    IMPORTANTE: recodifica (não usa -c copy). Com -c copy o FFmpeg só consegue
    cortar exatamente EM cima de um keyframe -- na prática o arquivo gerado
    quase sempre começa alguns segundos antes/depois do pad_start pedido. Como
    o editor calcula "tempo absoluto = pad_start + tempo do player" pra
    sincronizar a legenda ao vivo, esse desvio silencioso desalinhava tudo.
    Recodificando com preset rápido (sem filtros pesados, é só um corte cru),
    o FFmpeg descarta os frames antes do instante exato pedido, garantindo que
    o primeiro frame do arquivo gerado seja mesmo pad_start.
    """
    duration = pad_end - pad_start
    cmd = [
        "ffmpeg",
        "-ss", str(pad_start),
        "-i", source_video,
        "-t", str(duration),
        *_video_codec_args(speed="fast"),
        "-c:a", "aac",
        "-avoid_negative_ts", "make_zero",
        "-y",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def _escape_path_for_ffmpeg_filter(path: str) -> str:
    """
    Escapa um caminho de arquivo do Windows pra ser usado como argumento
    de um filtro do FFmpeg (ex: subtitles=<path>). Os caracteres ':' e '\\'
    têm significado especial dentro dos argumentos de um filtro, então
    precisam ser escapados; senão o parser corta o caminho no meio
    (ex: "D:\\pasta\\arquivo.ass" vira "pastaarquivo.ass").
    """
    escaped = path.replace("\\", "/")
    escaped = escaped.replace(":", "\\:")
    return escaped


def cut_and_reformat(
    source_video: str,
    start: float,
    end: float,
    output_path: str,
    ass_subtitle_path: str = None,
    sfx_list: list[dict] | None = None,
    zoom_start: float = 1.12,
    zoom_duration: float = 1.0,
    crop_mode: str = "fill",
    crop_pan: float = 0.0,
):
    """
    Corta um trecho do vídeo e reformata para 9:16 (vertical) usando FFmpeg.

    crop_mode:
      - "fill" (padrão): amplia o vídeo até cobrir a tela 9:16 inteira e corta o
        excesso das bordas. Sem barra preta, mas em cenas largas (ex: 3 pessoas
        lado a lado) pode cortar quem está nas pontas, mantendo só o centro.
      - "fit_blur": encolhe o vídeo até caber INTEIRO na tela (mostra todo mundo
        que estava no quadro original), preenchendo o espaço sobrando em cima/
        embaixo com um fundo desfocado do próprio vídeo (em vez de barra preta).
        Ideal pra cenas com várias pessoas onde o corte "fill" fica estranho.

    crop_pan: só usado no modo "fill". Desloca horizontalmente qual parte do
      vídeo fica visível, de -1.0 (bem pra esquerda) a 1.0 (bem pra direita),
      0.0 = centralizado (padrão). Útil quando o corte automático centralizado
      corta a pessoa errada.

    sfx_list: lista opcional de efeitos sonoros pra mixar no áudio do clipe.
      Cada item: {"path": "/caminho/arquivo.mp3", "offset": 2.5, "volume": 1.0}
      - path: caminho absoluto do arquivo de áudio
      - offset: segundos a partir do INÍCIO DO CLIPE (já cortado) onde o som deve tocar
      - volume: multiplicador de volume (1.0 = original, 0.5 = mais baixo, 2.0 = mais alto)

    zoom_start: fator de zoom no instante 0 do clipe (1.0 = sem zoom, 1.12 = 12% mais
      perto). O vídeo começa nesse zoom e relaxa até o tamanho normal (1.0) ao longo
      de zoom_duration segundos. Use zoom_start=1.0 (ou zoom_duration=0) pra desativar
      o efeito completamente.
    zoom_duration: quantos segundos o zoom leva pra relaxar até o tamanho normal.

    IMPORTANTE sobre -ss: fica ANTES do -i (seek de entrada). Colocar depois do -i
    faz o FFmpeg tratar como seek de saída, que preserva os timestamps absolutos
    originais do vídeo inteiro — e como a legenda .ass é gerada com timestamps
    relativos ao início do clipe (começando em 0), isso faz a legenda nunca bater
    com o vídeo e simplesmente não aparecer (sem erro nenhum no FFmpeg). Com -ss
    antes do -i + -avoid_negative_ts make_zero, o corte reseta pra 0 corretamente.

    Pipeline de vídeo:
      1. composição base (fill ou fit_blur, ver acima)
      2. hflip -> espelha a imagem horizontalmente
      3. eq -> pequeno ajuste de contraste/brilho/saturação, pra diferenciar
         visualmente do vídeo original (evitar detecção de conteúdo reaproveitado)
      4. zoom de abertura -> começa levemente ampliado (zoom-in) e assenta no
         zoom normal no 1º segundo, pra prender a atenção logo de cara
      5. subtitles -> queima a legenda por cima (aplicado por último, depois do
         espelhamento, senão o texto sairia invertido)

    Pipeline de áudio (se houver sfx_list):
      áudio original do clipe + cada SFX atrasado pro seu offset e mixado junto,
      resultando numa única faixa de áudio final.
    """
    duration = end - start
    sfx_list = [s for s in (sfx_list or []) if s.get("path") and os.path.exists(s["path"])]
    W, H = config.OUTPUT_WIDTH, config.OUTPUT_HEIGHT

    # ==========================================
    # COMPOSIÇÃO BASE (fill ou fit_blur)
    # ==========================================
    if crop_mode == "fit_blur":
        # Fundo: preenche a tela toda (mesma lógica do modo fill) e borra bastante.
        # Primeiro plano: encolhe o vídeo original até caber inteiro, sem cortar nada.
        # Sobrepõe o primeiro plano centralizado em cima do fundo borrado.
        #
        # OTIMIZAÇÃO: gblur com sigma alto num frame 1080x1920 inteiro é MUITO pesado
        # (pode fazer o FFmpeg estourar o timeout de 5min sozinho). Em vez disso,
        # encolhe o fundo pra 1/4 do tamanho ANTES de borrar (poucos pixels = blur
        # rápido) e escala de volta pro tamanho final depois. O resultado visual é
        # praticamente idêntico (é um fundo desfocado, detalhe fino não importa),
        # mas roda muito mais rápido.
        bg_w, bg_h = W // 4, H // 4
        base_filter = (
            f"[0:v]split=2[bg_src][fg_src];"
            f"[bg_src]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,crop={bg_w}:{bg_h},"
            f"gblur=sigma=12,scale={W}:{H}[bgblur];"
            f"[fg_src]scale={W}:{H}:force_original_aspect_ratio=decrease[fgscaled];"
            f"[bgblur][fgscaled]overlay=(W-w)/2:(H-h)/2[precomp]"
        )
    else:
        # Modo "fill": amplia até cobrir a tela e corta o excesso. crop_pan desloca
        # horizontalmente qual parte fica visível (0 = centro, como antes).
        pan = max(-1.0, min(crop_pan, 1.0))
        pan_x_expr = f"max(0,min((iw-ow)/2+({pan})*(iw-ow)/2,iw-ow))"
        base_filter = (
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase[scaled];"
            f"[scaled]crop={W}:{H}:x='{pan_x_expr}':y='(ih-oh)/2'[precomp]"
        )

    # ==========================================
    # CADEIA COMUM (aplicada depois da composição base)
    # ==========================================
    ZOOM_START = max(zoom_start, 1.0)
    ZOOM_DURATION_SECONDS = max(zoom_duration, 0.01)  # evita divisão por zero
    zoom_delta = round(ZOOM_START - 1.0, 4)
    zoom_expr = f"if(lt(t,{ZOOM_DURATION_SECONDS}),{ZOOM_START}-{zoom_delta}*t/{ZOOM_DURATION_SECONDS},1)"

    tail_parts = [
        "hflip",
        "eq=contrast=1.05:brightness=0.02:saturation=1.08",
        f"crop=w='iw/({zoom_expr})':h='ih/({zoom_expr})':x='(iw-ow)/2':y='(ih-oh)/2'",
        f"scale={W}:{H}",
    ]

    if ass_subtitle_path and os.path.exists(ass_subtitle_path):
        safe_ass_path = _escape_path_for_ffmpeg_filter(ass_subtitle_path)
        tail_parts.append(
            f"subtitles='{safe_ass_path}':force_style='FontName={config.SUBTITLE_FONT_NAME},FontSize={config.SUBTITLE_FONT_SIZE}'"
        )

    tail_chain = ",".join(tail_parts)
    video_filter = f"{base_filter};[precomp]{tail_chain}[vout]"

    # ==========================================
    # MONTA INPUTS (vídeo fonte + cada SFX como input extra)
    # ==========================================
    cmd = ["ffmpeg", "-ss", str(start), "-i", source_video]
    for sfx in sfx_list:
        cmd += ["-i", sfx["path"]]

    # ==========================================
    # FILTER_COMPLEX: vídeo (label [vout]) + áudio mixado (label [aout] se tiver SFX)
    # ==========================================
    filter_complex_parts = [video_filter]

    if sfx_list:
        mix_labels = ["[base_a]"]
        filter_complex_parts.append("[0:a]anull[base_a]")
        for i, sfx in enumerate(sfx_list, start=1):
            offset_ms = max(int(round(sfx.get("offset", 0) * 1000)), 0)
            volume = sfx.get("volume", 1.0)
            label = f"[sfx{i}]"
            filter_complex_parts.append(
                f"[{i}:a]adelay={offset_ms}|{offset_ms},volume={volume}{label}"
            )
            mix_labels.append(label)
        filter_complex_parts.append(
            "".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0[aout]"
        )
        audio_map = ["-map", "[aout]"]
    else:
        audio_map = ["-map", "0:a"]

    filter_complex = ";".join(filter_complex_parts)

    cmd += [
        "-t", str(duration),
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        *audio_map,
        *_video_codec_args(speed="medium"),
        "-c:a", "aac",
        "-b:a", "128k",
        "-r", str(config.OUTPUT_FPS),
        "-avoid_negative_ts", "make_zero",
        "-y",
        output_path
    ]

    try:
        print(f"🎬 Renderizando: {output_path} (crop_mode={crop_mode})")
        if sfx_list:
            print(f"🔊 Com {len(sfx_list)} efeito(s) sonoro(s) mixado(s)")
        print(f"📝 Comando: {' '.join(cmd)}")

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=900  # 15 minutos de timeout (fit_blur com blur pesado pode demorar)
        )

        if result.returncode != 0 and config.VIDEO_ENCODER == "h264_nvenc":
            # NVENC pode falhar por driver desatualizado, build do FFmpeg sem
            # suporte real, ou GPU ocupada -- em vez de travar o job inteiro,
            # tenta de novo em CPU (mais lento, mas confiável) antes de desistir.
            print(f"⚠️ h264_nvenc falhou, tentando de novo em CPU (libx264)...")
            print(f"STDERR (nvenc): {result.stderr}")
            cmd_cpu = [
                ("-c:v" if a == "-c:v" else a) for a in cmd
            ]
            # Reconstrói o trecho de codec trocando nvenc por libx264
            try:
                idx = cmd_cpu.index("-c:v")
                # remove os args de codec antigos (-c:v val -preset val -cq val -rc val)
                # até o próximo "-c:a", e insere os argumentos de CPU no lugar
                end_idx = cmd_cpu.index("-c:a")
                cmd_cpu = cmd_cpu[:idx] + ["-c:v", "libx264", "-preset", "medium", "-crf", "23"] + cmd_cpu[end_idx:]
            except ValueError:
                cmd_cpu = cmd
            result = subprocess.run(cmd_cpu, capture_output=True, text=True, timeout=900)

        if result.returncode != 0:
            print(f"❌ Erro no FFmpeg:")
            print(f"STDERR: {result.stderr}")
            raise RuntimeError(f"FFmpeg falhou: {result.stderr}")

        print(f"✅ Renderizado com sucesso: {output_path}")

    except subprocess.TimeoutExpired:
        raise RuntimeError(f"FFmpeg excedeu o tempo limite de 15 minutos para {output_path}")
    except FileNotFoundError:
        raise RuntimeError("FFmpeg não encontrado. Certifique-se de que está instalado e no PATH.")
    except Exception as e:
        raise RuntimeError(f"Erro ao renderizar: {str(e)}")
