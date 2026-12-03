"""
fix_accented_filenames.py

Corrige o bug de tela preta (404) em clipes ja renderizados cujo nome de
arquivo tem acentos/caracteres nao-ASCII (ex: "gluteo" -> estava salvo como
"glúteo.mp4", e a rota /output usa secure_filename() que remove o acento na
hora de servir, gerando 404).

O que este script faz, por job:
  1. Renomeia cada .mp4 dentro de output/<job_id>/ removendo acentos
     (mesma logica de normalizacao usada na correcao do pipeline.py).
  2. Atualiza o campo "file" correspondente em:
       - jobs.json (raiz do projeto)
       - output/<job_id>/report.json (se existir)
  3. Nao mexe em arquivos que ja sao 100% ASCII.

USO:
  1. Copie este arquivo para a raiz do projeto (D:\\shorts_maker\\)
  2. Rode:  python fix_accented_filenames.py
     (por padrao roda em modo DRY RUN - so mostra o que faria, nao altera nada)
  3. Confira a saida. Se estiver tudo certo, rode:
     python fix_accented_filenames.py --apply
"""
import json
import sys
import unicodedata
from pathlib import Path

# ==========================================
# AJUSTE SE SEU PROJETO NAO ESTIVER NA MESMA PASTA DESTE SCRIPT
# ==========================================
BASE_DIR = Path(__file__).parent
OUTPUT_DIR = BASE_DIR / "output"
JOBS_FILE = BASE_DIR / "jobs.json"


def normalize_filename(name: str) -> str:
    """Remove acentos/nao-ASCII do nome do arquivo, preservando a extensao."""
    stem = Path(name).stem
    ext = Path(name).suffix
    normalized_stem = (
        unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    )
    # limpeza extra (caso sobrem espacos duplos etc, mesma logica do pipeline)
    normalized_stem = "".join(
        c for c in normalized_stem if c.isalnum() or c in " -_"
    ).strip().replace(" ", "_")
    return f"{normalized_stem}{ext}"


def main():
    apply_changes = "--apply" in sys.argv

    if not OUTPUT_DIR.exists():
        print(f"❌ Pasta de output não encontrada: {OUTPUT_DIR}")
        print("   Ajuste a variável OUTPUT_DIR no topo do script se necessário.")
        return

    jobs_data = {}
    if JOBS_FILE.exists():
        with open(JOBS_FILE, "r", encoding="utf-8") as f:
            jobs_data = json.load(f)
    else:
        print(f"⚠️ jobs.json não encontrado em {JOBS_FILE} — vou corrigir só os arquivos e os report.json")

    renamed_count = 0
    jobs_json_updates = 0

    for job_dir in sorted(OUTPUT_DIR.iterdir()):
        if not job_dir.is_dir():
            continue
        job_id = job_dir.name

        # mapa old_filename -> new_filename para esse job
        rename_map = {}

        for mp4_file in sorted(job_dir.glob("*.mp4")):
            old_name = mp4_file.name
            new_name = normalize_filename(old_name)

            if new_name == old_name:
                continue  # já é ASCII, não precisa mexer

            new_path = job_dir / new_name

            if new_path.exists():
                print(f"⚠️ [{job_id}] '{new_name}' já existe, pulando '{old_name}' (renomeie manualmente se precisar)")
                continue

            print(f"{'✅ [APLICADO]' if apply_changes else '🔍 [DRY RUN]'} [{job_id}] '{old_name}' -> '{new_name}'")
            if apply_changes:
                mp4_file.rename(new_path)
            renamed_count += 1
            rename_map[old_name] = new_name

        if not rename_map:
            continue

        # ==========================================
        # ATUALIZA report.json DO JOB
        # ==========================================
        report_path = job_dir / "report.json"
        if report_path.exists():
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                changed = False
                for clip in report.get("clips", []):
                    old_file = clip.get("file")
                    if old_file in rename_map:
                        clip["file"] = rename_map[old_file]
                        if "path" in clip:
                            clip["path"] = str(Path(clip["path"]).with_name(rename_map[old_file]))
                        changed = True
                if changed and apply_changes:
                    report_path.write_text(
                        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                if changed:
                    print(f"   📝 report.json de {job_id} atualizado")
            except Exception as e:
                print(f"   ⚠️ Erro ao atualizar report.json de {job_id}: {e}")

        # ==========================================
        # ATUALIZA jobs.json (job em memória)
        # ==========================================
        job_entry = jobs_data.get(job_id)
        if job_entry:
            result = job_entry.get("result") or {}
            clips = result.get("clips") or []
            changed = False
            for clip in clips:
                old_file = clip.get("file")
                if old_file in rename_map:
                    clip["file"] = rename_map[old_file]
                    if "path" in clip:
                        clip["path"] = str(Path(clip["path"]).with_name(rename_map[old_file]))
                    changed = True
            if changed:
                jobs_json_updates += 1

    if apply_changes and jobs_json_updates:
        with open(JOBS_FILE, "w", encoding="utf-8") as f:
            json.dump(jobs_data, f, ensure_ascii=False, indent=2)
        print(f"📝 jobs.json atualizado ({jobs_json_updates} job(s))")

    print()
    print("=" * 60)
    if apply_changes:
        print(f"✅ Concluído. {renamed_count} arquivo(s) renomeado(s), {jobs_json_updates} job(s) atualizado(s) no jobs.json.")
    else:
        print(f"🔍 DRY RUN: {renamed_count} arquivo(s) SERIAM renomeados, {jobs_json_updates} job(s) SERIAM atualizados.")
        print("   Rode novamente com --apply para aplicar de verdade.")
    print("=" * 60)


if __name__ == "__main__":
    main()
