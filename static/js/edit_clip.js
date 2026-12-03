/**
 * edit_clip.js - Toda a lógica da página de edição
 */

// ==========================================
// INICIALIZAÇÃO
// ==========================================
const INIT = window.__INIT__ || {};

const jobId = INIT.jobId || '';
const clipIdx = INIT.clipIdx || 0;
const totalClips = INIT.totalClips || 1;
const clipStartOriginal = INIT.clipStartOriginal || 0;
const videoStart = INIT.videoStart || 0;
const videoEnd = INIT.videoEnd || 60;

const video = document.getElementById('preview-video');
const overlayEl = document.getElementById('live-preview-overlay');

let dirty = false;
let removedTs = [];
let addedWords = [];
let sfxState = [];

try {
    const sfxField = document.getElementById('sfx-json-field');
    if (sfxField) {
        sfxState = JSON.parse(sfxField.value || '[]');
    }
} catch(e) { sfxState = []; }

// ==========================================
// MARCADOR DE ALTERAÇÕES
// ==========================================
function markDirty() { dirty = true; }

document.querySelectorAll('#edit-form input, #edit-form select').forEach(el => {
    el.addEventListener('input', markDirty);
    el.addEventListener('change', markDirty);
});

window.addEventListener('beforeunload', function(e) {
    if (dirty) {
        e.preventDefault();
        e.returnValue = 'Você tem alterações não salvas.';
    }
});

// ==========================================
// MARCAR TEMPO
// ==========================================
function markTime(fieldId) {
    if (!video) return;
    // O player agora toca uma janela com margem que começa em videoStart
    // (não em 0 absoluto), então precisa somar o offset pra virar tempo absoluto.
    const absoluteTime = videoStart + video.currentTime;
    const input = document.getElementById(fieldId === 'clip_start' ? 'clip-start-input' : 'clip-end-input');
    if (input) {
        input.value = absoluteTime.toFixed(2);
        updateTimeline();
        markDirty();
    }
}

function updateAbsoluteTimeReadout() {
    const el = document.getElementById('absolute-time-readout');
    if (!el || !video) return;

    const absoluteTime = videoStart + video.currentTime;
    const clipStartNow = parseFloat(startInput ? startInput.value : clipStartOriginal);
    const relativeTime = absoluteTime - clipStartNow;

    el.textContent = 'Tempo absoluto: ' + absoluteTime.toFixed(2) + 's'
        + ' \u00a0|\u00a0 Tempo no corte: ' + relativeTime.toFixed(2) + 's'
        + (relativeTime < 0 ? ' (antes do início)' : '');
}

if (video) {
    video.addEventListener('timeupdate', updateAbsoluteTimeReadout);
    video.addEventListener('loadedmetadata', () => {
        video.currentTime = clipStartOriginal - videoStart; // abre já no ponto do corte atual
    });
}

// Preenche o campo "Início (s)" do áudio com o tempo exato onde o vídeo
// está parado agora (clicou/arrastou na waveform pra achar o ponto certo).
function useCurrentTimeForSfx() {
    const offsetInput = document.getElementById('sfx-offset');
    if (!offsetInput || !video || !startInput) return;

    const absoluteTime = videoStart + video.currentTime;
    const clipStartNow = parseFloat(startInput.value);
    const relativeTime = Math.max(0, absoluteTime - clipStartNow);

    offsetInput.value = relativeTime.toFixed(1);
    offsetInput.focus();
}
window.useCurrentTimeForSfx = useCurrentTimeForSfx;

// ==========================================
// TIMELINE SLIDER DUPLO
// ==========================================
let isDragging = null;
const handleStart = document.getElementById('handle-start');
const handleEnd = document.getElementById('handle-end');
const selection = document.getElementById('timeline-selection');
const startInput = document.getElementById('clip-start-input');
const endInput = document.getElementById('clip-end-input');

function updateTimeline() {
    if (!startInput || !endInput || !handleStart || !handleEnd || !selection) return;
    
    const totalDuration = videoEnd - videoStart;
    if (totalDuration <= 0) return;
    
    const startPct = ((parseFloat(startInput.value) - videoStart) / totalDuration) * 100;
    const endPct = ((parseFloat(endInput.value) - videoStart) / totalDuration) * 100;

    const minPct = Math.max(0, Math.min(startPct, endPct));
    const maxPct = Math.min(100, Math.max(startPct, endPct));

    handleStart.style.left = minPct + '%';
    handleEnd.style.left = maxPct + '%';
    selection.style.left = minPct + '%';
    selection.style.width = (maxPct - minPct) + '%';

    updateWaveformHandles();
}

if (handleStart) {
    handleStart.addEventListener('mousedown', (e) => {
        e.preventDefault();
        isDragging = 'start';
    });
}

if (handleEnd) {
    handleEnd.addEventListener('mousedown', (e) => {
        e.preventDefault();
        isDragging = 'end';
    });
}

document.addEventListener('mousemove', (e) => {
    if (!isDragging) return;
    const track = document.querySelector('.timeline-track');
    if (!track) return;
    
    const rect = track.getBoundingClientRect();
    const pct = Math.max(0, Math.min(100, ((e.clientX - rect.left) / rect.width) * 100));
    const totalDuration = videoEnd - videoStart;
    const seconds = (pct / 100) * totalDuration + videoStart;

    if (isDragging === 'start') {
        if (seconds < parseFloat(endInput.value) - 0.5) {
            startInput.value = seconds.toFixed(2);
        }
    } else {
        if (seconds > parseFloat(startInput.value) + 0.5) {
            endInput.value = seconds.toFixed(2);
        }
    }
    updateTimeline();
    updateAbsoluteTimeReadout();
    markDirty();
});

document.addEventListener('mouseup', () => { isDragging = null; });

if (startInput) startInput.addEventListener('input', updateTimeline);
if (endInput) endInput.addEventListener('input', updateTimeline);

// ==========================================
// WAVEFORM: alças de início/fim espelhadas + clicar/arrastar pra
// pular o vídeo pro ponto tocado (scrub), em vez de só poder mexer
// nas alças finas de cima da timeline.
// ==========================================
const waveformHandleStart = document.getElementById('waveform-handle-start');
const waveformHandleEnd = document.getElementById('waveform-handle-end');
const waveformWrap = document.getElementById('waveform-wrap');
const waveformPlayhead = document.getElementById('waveform-playhead');
const sfxTrackEl = document.getElementById('sfx-track');

function updateWaveformHandles() {
    if (!waveformHandleStart || !waveformHandleEnd || !startInput || !endInput) return;
    const totalDuration = videoEnd - videoStart;
    if (totalDuration <= 0) return;

    const startPct = ((parseFloat(startInput.value) - videoStart) / totalDuration) * 100;
    const endPct = ((parseFloat(endInput.value) - videoStart) / totalDuration) * 100;

    waveformHandleStart.style.left = Math.max(0, Math.min(100, startPct)) + '%';
    waveformHandleEnd.style.left = Math.max(0, Math.min(100, endPct)) + '%';
}

function updateWaveformPlayhead() {
    if (!waveformPlayhead || !video) return;
    const totalDuration = videoEnd - videoStart;
    if (totalDuration <= 0) return;

    const pct = (video.currentTime / totalDuration) * 100;
    waveformPlayhead.style.left = Math.max(0, Math.min(100, pct)) + '%';
}

if (waveformHandleStart) {
    waveformHandleStart.addEventListener('mousedown', (e) => {
        e.preventDefault();
        e.stopPropagation();
        isDragging = 'start';
        waveformHandleStart.classList.add('dragging');
    });
}
if (waveformHandleEnd) {
    waveformHandleEnd.addEventListener('mousedown', (e) => {
        e.preventDefault();
        e.stopPropagation();
        isDragging = 'end';
        waveformHandleEnd.classList.add('dragging');
    });
}

// Clicar (ou arrastar) numa área "vazia" da waveform pula o vídeo pro
// ponto clicado -- igual clicar numa linha do tempo de editor de vídeo.
let isSeekingWaveform = false;

function secondsFromWaveformClientX(clientX) {
    const track = document.querySelector('.timeline-track');
    if (!track) return null;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return null;
    const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    const totalDuration = videoEnd - videoStart;
    return (pct / 100) * totalDuration; // segundos relativos ao início do <video> carregado
}

function seekWaveformTo(clientX) {
    if (!video) return;
    const seconds = secondsFromWaveformClientX(clientX);
    if (seconds === null) return;
    const maxTime = video.duration || (videoEnd - videoStart);
    video.currentTime = Math.max(0, Math.min(maxTime, seconds));
    updateWaveformPlayhead();
    updateAbsoluteTimeReadout();
}

function onWaveformMouseDown(e) {
    // Já tratado pelos handlers específicos acima -- evita disparar o seek junto.
    if (e.target === waveformHandleStart || e.target === waveformHandleEnd) return;
    // Deixa o drag de reposicionar um áudio/sfx já colocado na trilha funcionar
    // sem interferência (attachSfxDrag cuida desse elemento).
    if (e.target.classList && e.target.classList.contains('cc-audio-marker')) return;

    isSeekingWaveform = true;
    seekWaveformTo(e.clientX);
}

if (sfxTrackEl) sfxTrackEl.addEventListener('mousedown', onWaveformMouseDown);
if (waveformWrap) waveformWrap.addEventListener('mousedown', onWaveformMouseDown);

document.addEventListener('mousemove', (e) => {
    if (isSeekingWaveform) seekWaveformTo(e.clientX);
});
document.addEventListener('mouseup', () => {
    isSeekingWaveform = false;
    if (waveformHandleStart) waveformHandleStart.classList.remove('dragging');
    if (waveformHandleEnd) waveformHandleEnd.classList.remove('dragging');
});

if (video) {
    video.addEventListener('timeupdate', updateWaveformPlayhead);
    video.addEventListener('loadedmetadata', updateWaveformPlayhead);
}
updateWaveformHandles();

// Inicializa
updateTimeline();

// ==========================================
// ZOOM
// ==========================================
function syncZoomField() {
    const percentInput = document.getElementById('zoom-start-percent');
    const zoomInput = document.getElementById('zoom-start-input');
    if (!percentInput || !zoomInput) return;
    
    const percent = parseFloat(percentInput.value) || 0;
    const factor = 1 + (Math.max(percent, 0) / 100);
    zoomInput.value = factor.toFixed(4);
    markDirty();
}

// ==========================================
// ENQUADRAMENTO
// ==========================================
function toggleCropPanVisibility() {
    const modeSelect = document.getElementById('crop-mode-select');
    const container = document.getElementById('crop-pan-container');
    if (!modeSelect || !container) return;
    
    container.classList.toggle('visible', modeSelect.value !== 'fit_blur');
    markDirty();
}

// ==========================================
// POSIÇÃO DA LEGENDA
// ==========================================
const OUTPUT_HEIGHT_PX = 1920;

function updateSubtitleMarginPreview() {
    const input = document.getElementById('subtitle-margin-input');
    const valueDisplay = document.getElementById('subtitle-margin-value');
    if (!input || !valueDisplay) return;
    
    const marginV = parseInt(input.value, 10) || 320;
    valueDisplay.textContent = marginV + 'px';
    
    if (overlayEl) {
        const bottomPercent = (marginV / OUTPUT_HEIGHT_PX) * 100;
        overlayEl.style.bottom = bottomPercent + '%';
    }
    markDirty();
}

// ==========================================
// PALAVRAS
// ==========================================
function removeExistingWord(btn) {
    const row = btn.closest('.word-row');
    if (!row) return;

    // Antes de remover, guarda a próxima linha (ou a anterior, se essa era a última)
    // pra jogar o foco lá depois -- assim dá pra corrigir várias palavras erradas
    // em sequência sem precisar clicar em cada campo manualmente.
    const nextRow = row.nextElementSibling || row.previousElementSibling;

    const ts = row.dataset.ts;
    if (ts) removedTs.push(ts);
    row.remove();
    markDirty();

    if (nextRow) {
        const nextInput = nextRow.querySelector('input[type=text]');
        if (nextInput) {
            nextInput.focus();
            nextInput.select();
            nextRow.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
    }
}

function renderAddedWords() {
    const container = document.getElementById('added-words-list');
    if (!container) return;
    
    if (addedWords.length === 0) {
        container.innerHTML = '';
        return;
    }
    
    container.innerHTML = '<p style="font-size:0.7rem; color:#666; margin:6px 0 4px;">Palavras adicionadas:</p>' +
        addedWords.map((w, i) => `
            <div class="word-row">
                <span class="ts">${w.start.toFixed(2)}s</span>
                <input type="text" value="${w.word.replace(/"/g,'&quot;')}" oninput="addedWords[${i}].word=this.value; markDirty();">
                <button type="button" class="btn-remove-word" onclick="removeAddedWord(${i})">✕</button>
            </div>
        `).join('');
}

function addWord() {
    const textInput = document.getElementById('new-word-text');
    const startInputEl = document.getElementById('new-word-start');
    const endInputEl = document.getElementById('new-word-end');
    
    if (!textInput || !startInputEl || !endInputEl) return;
    
    const word = textInput.value.trim();
    const start = parseFloat(startInputEl.value);
    const end = parseFloat(endInputEl.value);

    if (!word || isNaN(start) || isNaN(end) || end <= start) {
        alert('Preencha a palavra e um início/fim válidos.');
        return;
    }

    addedWords.push({ word, start: clipStartOriginal + start, end: clipStartOriginal + end });
    textInput.value = '';
    startInputEl.value = '';
    endInputEl.value = '';
    renderAddedWords();
    markDirty();
}

function removeAddedWord(index) {
    addedWords.splice(index, 1);
    renderAddedWords();
    markDirty();
}

// ==========================================
// SFX
// ==========================================
function renderSfxList() {
    const sfxListEl = document.getElementById('sfx-list');
    if (sfxListEl) {
        if (sfxState.length === 0) {
            sfxListEl.innerHTML = '<p style="color:#555; font-size:0.85rem; padding:4px 0;">Nenhum áudio adicionado.</p>';
        } else {
            sfxListEl.innerHTML = sfxState.map((s, i) => `
                <div class="sfx-row">
                    <span class="sfx-name">🔊 ${s.file}</span>
                    <span class="sfx-time" id="sfx-time-label-${i}">${s.offset.toFixed(1)}s</span>
                    <span class="sfx-volume-control" style="display:flex; align-items:center; gap:6px;">
                        <input type="range" min="0" max="3" step="0.1" value="${s.volume}"
                               oninput="updateSfxVolume(${i}, this.value)" style="width:80px;">
                        <span id="sfx-volume-label-${i}" style="min-width:2.2em; display:inline-block;">${s.volume.toFixed(1)}</span>
                    </span>
                    <button type="button" class="btn-test-sfx" onclick="testSfx(${i})">▶️ Testar</button>
                    <button type="button" class="btn-remove-sfx" onclick="removeSfx(${i})">🗑️</button>
                </div>
            `).join('');
        }
    }

    const sfxField = document.getElementById('sfx-json-field');
    if (sfxField) sfxField.value = JSON.stringify(sfxState);

    renderSfxTrack();
}

// ==========================================
// TRILHA DE ÁUDIO ARRASTÁVEL (alinhada com a timeline do corte)
// ==========================================
function getClipDurationSeconds() {
    const startInput = document.getElementById('clip-start-input');
    const endInput = document.getElementById('clip-end-input');
    if (!startInput || !endInput) return 0;
    const d = parseFloat(endInput.value) - parseFloat(startInput.value);
    return d > 0 ? d : 0;
}

function renderSfxTrack() {
    const track = document.getElementById('sfx-track');
    if (!track) return;

    const duration = getClipDurationSeconds();
    track.innerHTML = '';

    sfxState.forEach((s, i) => {
        const marker = document.createElement('div');
        marker.className = 'cc-audio-marker';
        marker.dataset.index = i;
        marker.title = `${s.file} @ ${s.offset.toFixed(1)}s (arraste pra reposicionar)`;
        marker.textContent = '🔊';

        const pct = duration > 0 ? Math.min(Math.max(s.offset / duration, 0), 1) * 100 : 0;
        marker.style.left = `calc(${pct}% )`;

        attachSfxDrag(marker, track, i);
        track.appendChild(marker);
    });
}

function attachSfxDrag(marker, track, index) {
    let dragging = false;

    function pointerX(e) {
        return (e.touches && e.touches[0]) ? e.touches[0].clientX : e.clientX;
    }

    function onMove(e) {
        if (!dragging) return;
        const rect = track.getBoundingClientRect();
        const markerWidth = marker.offsetWidth;
        let x = pointerX(e) - rect.left - (markerWidth / 2);
        x = Math.max(0, Math.min(x, rect.width - markerWidth));

        const usableWidth = Math.max(rect.width - markerWidth, 1);
        const pct = x / usableWidth;
        const duration = getClipDurationSeconds();
        const newOffset = Math.round(pct * duration * 10) / 10; // arredonda pra 0.1s

        marker.style.left = `${x}px`;

        const sfx = sfxState[index];
        if (sfx) {
            sfx.offset = Math.max(0, newOffset);
            const label = document.getElementById(`sfx-time-label-${index}`);
            if (label) label.textContent = sfx.offset.toFixed(1) + 's';
            marker.title = `${sfx.file} @ ${sfx.offset.toFixed(1)}s (arraste pra reposicionar)`;
        }
    }

    function onEnd() {
        if (!dragging) return;
        dragging = false;
        marker.classList.remove('dragging');
        const sfxField = document.getElementById('sfx-json-field');
        if (sfxField) sfxField.value = JSON.stringify(sfxState);
        markDirty();
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onEnd);
        document.removeEventListener('touchmove', onMove);
        document.removeEventListener('touchend', onEnd);
    }

    function onStart(e) {
        dragging = true;
        marker.classList.add('dragging');
        e.preventDefault();
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onEnd);
        document.addEventListener('touchmove', onMove, { passive: false });
        document.addEventListener('touchend', onEnd);
    }

    marker.addEventListener('mousedown', onStart);
    marker.addEventListener('touchstart', onStart, { passive: false });
}

function updateSfxVolume(index, value) {
    const sfx = sfxState[index];
    if (!sfx) return;
    sfx.volume = parseFloat(value) || 0;
    const label = document.getElementById(`sfx-volume-label-${index}`);
    if (label) label.textContent = sfx.volume.toFixed(1);
    const sfxField = document.getElementById('sfx-json-field');
    if (sfxField) sfxField.value = JSON.stringify(sfxState);
    markDirty();
}

function addSfx() {
    const select = document.getElementById('sfx-select');
    const offsetInput = document.getElementById('sfx-offset');
    const volumeInput = document.getElementById('sfx-volume');
    
    if (!select || !offsetInput || !volumeInput) return;
    
    const offset = parseFloat(offsetInput.value) || 0;

    const warningEl = document.getElementById('sfx-warning');
    if (warningEl) {
        const overlap = sfxState.some(s => Math.abs(s.offset - offset) < 0.3);
        if (overlap) {
            warningEl.classList.add('show');
            setTimeout(() => warningEl.classList.remove('show'), 4000);
        }
    }

    sfxState.push({ file: select.value, offset, volume: parseFloat(volumeInput.value) || 1.0 });
    renderSfxList();
    markDirty();
}

function removeSfx(index) {
    sfxState.splice(index, 1);
    renderSfxList();
    markDirty();
}

function testSfx(index) {
    const sfx = sfxState[index];
    if (!sfx || !video) return;
    
    video.pause();
    video.currentTime = Math.max(sfx.offset - 0.3, 0);
    
    const onTime = function() {
        if (video.currentTime >= sfx.offset) {
            const testAudio = new Audio('/sfx/file/' + encodeURIComponent(sfx.file));
            // HTML Audio só permite volume de 0 a 1.0; se o volume configurado for
            // maior que isso (o FFmpeg permite até 3.0, ganho real), o teste toca no
            // máximo que o navegador permite -- o render final aplica o ganho de verdade.
            testAudio.volume = Math.min(Math.max(sfx.volume, 0), 1.0);
            testAudio.play().catch(() => {});
            video.removeEventListener('timeupdate', onTime);
        }
    };
    video.addEventListener('timeupdate', onTime);
    video.play().catch(() => {});
}

// ==========================================
// PRÉ-VISUALIZAÇÃO AO VIVO
// ==========================================
// Mesma lógica de agrupamento do subtitles.py (WORDS_PER_GROUP / SPEAKER_PAUSE_THRESHOLD)
// pra a prévia bater exatamente com o vídeo final renderizado.
const WORDS_PER_GROUP = 4;
const SPEAKER_PAUSE_THRESHOLD = 0.6;
const SPEAKER_COLOR_SCHEMES = [
    { base: '#ffffff', highlight: '#ffd700' }, // locutor A: branco / dourado
    { base: '#66ffff', highlight: '#ff66ff' }, // locutor B: ciano / rosa
];

function collectCurrentWords() {
    // O player agora toca o vídeo fonte completo, então os tempos ficam em
    // valor ABSOLUTO (sem subtrair clipStartOriginal), pra bater com video.currentTime.
    const words = [];
    document.querySelectorAll('#words-table .word-row').forEach(row => {
        const input = row.querySelector('input[type=text]');
        if (!input) return;
        words.push({
            word: input.value,
            start: parseFloat(row.dataset.start),
            end: parseFloat(row.dataset.end),
        });
    });
    addedWords.forEach(w => {
        words.push({ word: w.word, start: w.start, end: w.end });
    });
    words.sort((a, b) => a.start - b.start);
    return words;
}

function groupWords(words) {
    const groups = [];
    let current = [];
    for (const w of words) {
        if (current.length) {
            const gap = w.start - current[current.length - 1].end;
            if (gap >= SPEAKER_PAUSE_THRESHOLD || current.length >= WORDS_PER_GROUP) {
                groups.push(current);
                current = [];
            }
        }
        current.push(w);
    }
    if (current.length) groups.push(current);
    return groups;
}

function assignSpeakerSlots(words) {
    const slots = [];
    let currentSlot = 0;
    let prevEnd = null;
    for (const w of words) {
        if (prevEnd !== null && (w.start - prevEnd) >= SPEAKER_PAUSE_THRESHOLD) {
            currentSlot = 1 - currentSlot;
        }
        slots.push(currentSlot);
        prevEnd = w.end;
    }
    return slots;
}

function updateLivePreview() {
    if (!video || !overlayEl) return;

    const t = videoStart + video.currentTime;
    const words = collectCurrentWords();
    if (words.length === 0) {
        overlayEl.innerHTML = '';
        return;
    }

    const groups = groupWords(words);
    const slots = assignSpeakerSlots(words);
    const slotByRef = new Map();
    words.forEach((w, i) => slotByRef.set(w, slots[i]));

    let html = '';
    outer:
    for (const group of groups) {
        for (let idx = 0; idx < group.length; idx++) {
            const w = group[idx];
            const wEnd = idx + 1 < group.length ? group[idx + 1].start : w.end;
            if (t >= w.start && t < wEnd) {
                html = group.map((gw, j) => {
                    const isActive = j === idx;
                    const scheme = SPEAKER_COLOR_SCHEMES[slotByRef.get(gw) % SPEAKER_COLOR_SCHEMES.length];
                    const color = isActive ? scheme.highlight : scheme.base;
                    return `<span style="color:${color}; text-shadow:0 0 12px rgba(0,0,0,0.95);">${(gw.word || '').toUpperCase()}</span>`;
                }).join(' ');
                break outer;
            }
        }
    }
    overlayEl.innerHTML = html;
}

if (video) {
    video.addEventListener('timeupdate', updateLivePreview);
}

// ==========================================
// DESTACAR PALAVRA NA TIMELINE
// ==========================================
function highlightCurrentWord() {
    if (!video) return;
    const currentTime = video.currentTime;
    document.querySelectorAll('.word-chip').forEach(chip => {
        const start = parseFloat(chip.dataset.start);
        const end = parseFloat(chip.dataset.end);
        chip.classList.toggle('active', currentTime >= start && currentTime < end);
    });
}

if (video) {
    video.addEventListener('timeupdate', highlightCurrentWord);
}

// ==========================================
// GERAR PRÉVIA DA LEGENDA
// ==========================================
async function previewSubtitle() {
    const btn = document.querySelector('.mark-btns .btn-mark:last-child');
    if (!btn) return;
    
    const originalText = btn.textContent;
    btn.textContent = '⏳ Gerando...';
    btn.disabled = true;

    const formData = new FormData(document.getElementById('edit-form'));
    formData.append('action', 'preview_subtitle');

    try {
        const response = await fetch(`/job/${jobId}/clip/${clipIdx}/preview`, {
            method: 'POST',
            body: formData
        });
        const data = await response.json();
        if (data.success && video) {
            video.src = data.preview_url + '?t=' + Date.now();
            video.load();
            btn.textContent = '✅ Prévia atualizada!';
            setTimeout(() => {
                btn.textContent = originalText;
                btn.disabled = false;
            }, 3000);
        }
    } catch (error) {
        btn.textContent = '❌ Erro';
        setTimeout(() => {
            btn.textContent = originalText;
            btn.disabled = false;
        }, 3000);
    }
}

// ==========================================
// SUBMIT DO FORMULÁRIO
// ==========================================
function submitForm(action) {
    const actionField = document.getElementById('action-field');
    const sfxField = document.getElementById('sfx-json-field');
    const removedField = document.getElementById('removed-json-field');
    const addedField = document.getElementById('added-words-json-field');
    const form = document.getElementById('edit-form');
    const overlay = document.getElementById('saving-overlay');
    const btnSave = document.getElementById('btn-save');
    const btnPreview = document.querySelector('.btn-preview');
    const btnCancel = document.getElementById('btn-cancel');
    
    if (!form || !overlay) return;

    if (actionField) actionField.value = action;
    if (sfxField) sfxField.value = JSON.stringify(sfxState);
    if (removedField) removedField.value = JSON.stringify(removedTs);
    if (addedField) addedField.value = JSON.stringify(addedWords);

    dirty = false;

    overlay.classList.add('show');
    if (btnSave) btnSave.disabled = true;
    if (btnPreview) btnPreview.disabled = true;
    if (btnCancel) {
        btnCancel.style.opacity = '0.5';
        btnCancel.style.pointerEvents = 'none';
    }

    const titleEl = document.getElementById('saving-title');
    const hintEl = document.getElementById('saving-hint');
    const elapsedEl = document.getElementById('saving-elapsed');

    if (action === 'preview') {
        if (titleEl) titleEl.innerHTML = '<strong>Salvando alterações...</strong>';
        if (hintEl) hintEl.textContent = 'Rápido — só salva os dados, sem renderizar.';
    } else {
        if (titleEl) titleEl.innerHTML = '<strong>Renderizando o clipe...</strong>';
        if (hintEl) hintEl.innerHTML = 'Isso pode levar alguns minutos.<br>Não feche nem recarregue esta aba.';
        
        let seconds = 0;
        setInterval(() => {
            seconds++;
            const m = String(Math.floor(seconds / 60)).padStart(2, '0');
            const s = String(seconds % 60).padStart(2, '0');
            if (elapsedEl) elapsedEl.textContent = `${m}:${s}`;
        }, 1000);
    }

    form.submit();
}

// ==========================================
// TÍTULO E DESCRIÇÃO PRA PUBLICAÇÃO (IA)
// ==========================================
// Margens sugeridas pra legenda não ficar embaixo da UI de cada plataforma:
// YouTube Shorts tem o botão de inscrever/like mais alto na lateral direita e
// descrição/@ mais perto da base; TikTok costuma ter legenda/@ um pouco mais
// pra cima e ícones de interação mais soltos na lateral -- valores aproximados,
// dá pra ajustar fino no slider depois.
const PLATFORM_SUBTITLE_MARGIN = { youtube: 320, tiktok: 260 };

function onPlatformChange() {
    const select = document.getElementById('platform-select');
    const marginInput = document.getElementById('subtitle-margin-input');
    const marginValueEl = document.getElementById('subtitle-margin-value');
    if (!select || !marginInput) return;

    const suggested = PLATFORM_SUBTITLE_MARGIN[select.value];
    if (suggested !== undefined) {
        marginInput.value = suggested;
        if (marginValueEl) marginValueEl.textContent = suggested + 'px';
        if (typeof updateSubtitleMarginPreview === 'function') updateSubtitleMarginPreview();
    }
    markDirty();
}

async function generateCaption() {
    const btn = document.getElementById('btn-generate-caption');
    const titleInput = document.getElementById('social-title-input');
    const descInput = document.getElementById('social-description-input');
    const platformSelect = document.getElementById('platform-select');
    if (!btn || !titleInput || !descInput) return;

    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '⏳ Gerando...';

    try {
        const formData = new FormData();
        formData.append('platform', platformSelect ? platformSelect.value : 'youtube');

        document.querySelectorAll('.creator-checkbox:checked').forEach(cb => {
            formData.append('creators', cb.value);
        });

        const res = await fetch(`/job/${jobId}/clip/${clipIdx}/generate_caption`, {
            method: 'POST',
            body: formData,
        });
        const data = await res.json();

        if (!res.ok) {
            throw new Error(data.error || 'Erro desconhecido');
        }

        titleInput.value = data.title;
        descInput.value = data.description;
        markDirty();
        btn.textContent = '✅ Gerado!';
    } catch (error) {
        btn.textContent = '❌ Erro';
        alert('Não foi possível gerar título/descrição: ' + error.message);
    } finally {
        setTimeout(() => {
            btn.textContent = originalText;
            btn.disabled = false;
        }, 2500);
    }
}

// ==========================================
// INICIALIZAÇÃO
// ==========================================
renderSfxList();
renderAddedWords();
updateSubtitleMarginPreview();
updateTimeline();

const _clipStartInputEl = document.getElementById('clip-start-input');
const _clipEndInputEl = document.getElementById('clip-end-input');
if (_clipStartInputEl) _clipStartInputEl.addEventListener('input', renderSfxTrack);
if (_clipEndInputEl) _clipEndInputEl.addEventListener('input', renderSfxTrack);

console.log('✅ Edit Clip carregado!');
console.log(`📌 Job: ${jobId}, Clipe: ${clipIdx+1}/${totalClips}`);
console.log(`⏱️ Corte: ${clipStartOriginal}s - ${videoEnd}s`);