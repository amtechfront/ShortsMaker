/**
 * main.js - Código compartilhado entre index.html e job.html
 */

// ==========================================
// MODAL PERSONALIZADO
// ==========================================
let modalCallback = null;

function openModal(message, callback) {
    const overlay = document.getElementById('modal-confirm');
    if (!overlay) return;
    const msgEl = document.getElementById('modal-message');
    if (msgEl) msgEl.innerHTML = message;
    overlay.classList.add('show');
    modalCallback = callback;
}

function closeModal() {
    const overlay = document.getElementById('modal-confirm');
    if (overlay) overlay.classList.remove('show');
    modalCallback = null;
}

function confirmAction() {
    if (typeof modalCallback === 'function') modalCallback();
    closeModal();
}

// ==========================================
// INDEX: BOTÃO "LIMPAR TUDO"
// ==========================================
document.addEventListener('DOMContentLoaded', function() {
    const clearForm = document.getElementById('clear-all-form');
    if (clearForm) {
        clearForm.onsubmit = function(e) {
            e.preventDefault();
            openModal(
                'Isso vai apagar <strong>TODOS</strong> os jobs e arquivos. Essa ação não pode ser desfeita.',
                function() {
                    const input = document.createElement('input');
                    input.type = 'hidden';
                    input.name = 'confirm';
                    input.value = 'yes';
                    clearForm.appendChild(input);
                    clearForm.submit();
                }
            );
        };
    }

    // INDEX: BOTÃO DE DELETAR JOB INDIVIDUAL (usa confirm nativo, mas pode ser melhorado)
    document.querySelectorAll('.delete-job-form').forEach(function(form) {
        form.onsubmit = function(e) {
            if (!confirm('Apagar este job? Isso remove os arquivos também.')) {
                e.preventDefault();
            }
        };
    });
});

// ==========================================
// JOB: STATUS E LOGS
// ==========================================
(function() {
    const jobData = window.__JOB__ || {};
    const jobId = jobData.jobId || '';
    const finished = jobData.finished || false;
    let startTime = Date.now();
    let logCount = 0;

    function formatTime(seconds) {
        const m = Math.floor(seconds / 60);
        const s = Math.floor(seconds % 60);
        return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }

    function getLogLevel(message) {
        if (message.includes('✅') || message.includes('concluído')) return 'success';
        if (message.includes('❌') || message.includes('Erro') || message.includes('error')) return 'error';
        if (message.includes('⚠️') || message.includes('atenção')) return 'warning';
        if (message.includes('%') || message.includes('progresso')) return 'progress';
        return 'info';
    }

    function updateLog(logs) {
        const logContainer = document.getElementById('log');
        if (!logContainer) return;
        
        if (logCount === 0) logContainer.innerHTML = '';
        const newLogs = logs.slice(logCount);
        newLogs.forEach((line) => {
            const entry = document.createElement('div');
            entry.className = 'log-entry';
            const time = new Date().toLocaleTimeString();
            const level = getLogLevel(line);
            entry.innerHTML = `
                <span class="time">[${time}]</span>
                <span class="level ${level}">${level.toUpperCase()}</span>
                ${line}
            `;
            logContainer.appendChild(entry);
        });
        logCount = logs.length;
        const badge = document.getElementById('log-count-badge');
        if (badge) badge.textContent = `${logCount} entradas`;
        const countEl = document.getElementById('log-count');
        if (countEl) countEl.textContent = `📝 ${logCount} logs`;
        logContainer.scrollTop = logContainer.scrollHeight;
    }

    async function updateStatus() {
        try {
            const res = await fetch(`/job/${jobId}/data`);
            const data = await res.json();
            
            const progress = data.progress || 0;
            const fill = document.getElementById('progress-fill');
            const percentEl = document.getElementById('progress-percent');
            if (fill) fill.style.width = progress + '%';
            if (percentEl) percentEl.textContent = Math.round(progress) + '%';
            
            const message = data.log && data.log.length > 0 ? data.log[data.log.length - 1] : 'Aguardando...';
            const textEl = document.getElementById('progress-text');
            if (textEl) textEl.textContent = message;
            
            if (data.log && data.log.length > 0) updateLog(data.log);
            
            const badge = document.getElementById('status-badge');
            if (badge) {
                badge.textContent = data.status;
                badge.className = `status ${data.status}`;
            }
            
            const elapsed = Math.floor((Date.now() - startTime) / 1000);
            const timeEl = document.getElementById('time-elapsed');
            if (timeEl) timeEl.textContent = `⏱️ Tempo: ${formatTime(elapsed)}`;
            
            if (data.status === 'done' || data.status === 'error') {
                clearInterval(interval);
                if (data.status === 'done') {
                    setTimeout(() => location.reload(), 2000);
                }
            }
        } catch (error) {
            console.error('Erro ao buscar status:', error);
        }
    }

    // Inicia o polling se o job não terminou
    if (!finished && jobId) {
        updateStatus();
        const interval = setInterval(updateStatus, 2000);
        // Guarda o interval globalmente pra poder limpar depois
        window.__STATUS_INTERVAL__ = interval;
    } else if (jobData.logs) {
        updateLog(jobData.logs);
        const elapsed = Math.floor((Date.now() - startTime) / 1000);
        const timeEl = document.getElementById('time-elapsed');
        if (timeEl) timeEl.textContent = `⏱️ Tempo: ${formatTime(elapsed)}`;
    }

    // JOB: BOTÃO DE DELETAR JOB (com modal)
    const deleteBtn = document.getElementById('delete-job-btn');
    if (deleteBtn) {
        deleteBtn.addEventListener('click', function() {
            const form = document.getElementById('delete-job-form');
            if (!form) return;
            let msg = 'Apagar o job #' + jobId + '? Isso remove os arquivos também.';
            if (form.dataset.status === 'processing') {
                msg += '<br><br>⚠️ Esse job ainda está processando — apagar agora pode causar erro.';
            }
            openModal(msg, function() {
                form.submit();
            });
        });
    }
})();